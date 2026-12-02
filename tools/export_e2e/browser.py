"""Drives the Terminal in headless Chrome: the study page's Export menu and its dashboard as
drawn, and Export → PDF as a reader clicks it. The print route opens only with an export's read
pass (ENG-3029), which Platform makes for its own renderer, so the suite reads what that renderer
prints (`server_pdf`, `pdf`) and compares it with the dashboard measured here.

Sign-in: the browser gets the cached login's ID and access tokens in localStorage
under the keys aws-amplify v6 reads (`CognitoIdentityServiceProvider.<client>.…`),
through Playwright's `storage_state`, before the app loads. The refresh token is
never given to the browser, so it can neither rotate nor revoke the cached login;
each fixture starts a new context with tokens valid for longer than the Terminal's
15-minute refresh margin plus the fixture's run.

Everything the page shows is measured into one JSON-serializable observation;
`checks.evaluate` judges it, so a recorded observation can be re-checked offline.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import jwt
from playwright.sync_api import Browser, BrowserContext, Download, Page, Response, sync_playwright
from playwright.sync_api import TimeoutError as PlaywrightTimeout

from tools import local_auth
from tools.agent_testing import Stack

from .pdf import pdf_file_facts

# The Terminal refreshes its ID token 15 minutes before expiry; without a refresh
# token that would sign the browser out, so every context starts with at least this.
MIN_TOKEN_SECONDS = 35 * 60
# What the study page says for a completed run without result categories.
NO_DASHBOARD_NOTICE = "This run didn’t publish a dashboard."
# Starting an assistant run is a POST to a thread's runs (or a stateless run).
AI_RUN = re.compile(r"/runs(/stream|/wait|/batch|/crons)?/?$")

# Export → PDF made on the server (EpochClientPortal pdfExport): the route it starts, how long it
# can take (the Terminal gives up after 2 minutes) and the toasts it shows, which can come and go
# before a check could look, so a watcher records each the moment it's added.
EXPORTS_PATH = "/api/v1/platform/exports"
SERVER_EXPORT_WAIT_MS = 130_000
FALLBACK_WAIT_MS = 15_000
TOAST_WATCH = """() => {
  const wanted = ["Preparing your PDF…", "Your PDF is ready.", "The export couldn’t be made. Try again.",
                  "exports this hour", "Open the print layout to save your PDF"];
  const seen = (window.__epochExportToasts = []);
  const start = performance.now();
  new MutationObserver((records) => {
    for (const record of records) for (const node of record.addedNodes) {
      const text = node.textContent || "";
      for (const want of wanted)
        if (text.includes(want) && !seen.some((s) => s.text === want))
          seen.push({ text: want, at_ms: Math.round(performance.now() - start) });
    }
  }).observe(document.body, { childList: true, subtree: true });
}"""
URL = re.compile(r"https?://\S+")

# The page function; its leading comment lines are dropped so Playwright sees a function.
DOM_SCRIPT = "\n".join(
    line
    for line in Path(__file__).with_name("dom.js").read_text().splitlines()
    if not line.startswith("//")
)


def storage_state(stack: Stack, ui_url: str | None = None) -> dict[str, object]:
    """localStorage for the Terminal's origin (or a local override), as Amplify stores a signed-in session."""
    if not stack.user_pool_client_id:
        raise ValueError(f"The {stack.environment} profile names no user_pool_client_id.")
    tokens = local_auth.cached_tokens(
        stack.login_path(),
        login_command=f"python -m tools.agent_testing --env {stack.environment} login",
        min_validity=MIN_TOKEN_SECONDS,
    )
    claims = jwt.decode(tokens["access_token"], options={"verify_signature": False})
    if claims.get("client_id") != stack.user_pool_client_id:
        raise ValueError("The cached login was issued to another app client than the Terminal's.")
    user = claims["username"]
    prefix = f"CognitoIdentityServiceProvider.{stack.user_pool_client_id}"
    items = {
        f"{prefix}.LastAuthUser": user,
        f"{prefix}.{user}.accessToken": tokens["access_token"],
        f"{prefix}.{user}.idToken": tokens["id_token"],
        f"{prefix}.{user}.clockDrift": "0",
    }
    target = urlsplit(ui_url or stack.ui_url)
    origin = f"{target.scheme}://{target.netloc}"
    return {
        "cookies": [],
        "origins": [
            {"origin": origin, "localStorage": [{"name": k, "value": v} for k, v in items.items()]}
        ],
    }


class Recorder:
    """Console errors, failed requests and assistant run starts for one page."""

    def __init__(self, page: Page, stack: Stack, ai_runs: list[dict[str, str]]):
        self.console: list[str] = []
        self.failed: list[dict[str, object]] = []
        ai_host = urlsplit(stack.ai_url).netloc
        page.on(
            "console",
            lambda message: self.console.append(message.text[:500])
            if message.type == "error"
            else None,
        )
        page.on("pageerror", lambda error: self.console.append(f"pageerror: {str(error)[:500]}"))

        def failed(request) -> None:  # noqa: ANN001
            self.failed.append(
                {"method": request.method, "url": request.url.split("?")[0], "error": request.failure}
            )

        def response(resp) -> None:  # noqa: ANN001
            if resp.status >= 400:
                self.failed.append(
                    {"method": resp.request.method, "url": resp.url.split("?")[0], "status": resp.status}
                )

        def request(req) -> None:  # noqa: ANN001
            parts = urlsplit(req.url)
            if parts.netloc == ai_host and req.method == "POST" and AI_RUN.search(parts.path):
                ai_runs.append({"method": req.method, "url": req.url.split("?")[0]})

        page.on("requestfailed", failed)
        page.on("response", response)
        page.on("request", request)


class Terminal:
    def __init__(self, stack: Stack, headed: bool = False, ui_url: str | None = None):
        self.stack = stack
        # The Terminal to drive; Backend reads and the sign-in stay the stack's.
        self.ui_url = (ui_url or stack.ui_url).rstrip("/")
        self._playwright = sync_playwright().start()
        # The installed Google Chrome; the suite never downloads a browser.
        self.browser: Browser = self._playwright.chromium.launch(channel="chrome", headless=not headed)

    def close(self) -> None:
        self.browser.close()
        self._playwright.stop()

    def version(self) -> str:
        return self.browser.version

    def context(self) -> BrowserContext:
        return self.browser.new_context(
            storage_state=storage_state(self.stack, self.ui_url),  # type: ignore[arg-type]
            viewport={"width": 1440, "height": 900},
            timezone_id="UTC",
            locale="en-US",
        )

    def observe(
        self, run_id: str, study_id: str, out: Path, formats: list[Mapping[str, object]]
    ) -> dict[str, object]:
        """Opens the study page: its Export menu, then its dashboard as drawn, every exhibit
        mounted. That dashboard is what Platform's files are compared with."""
        out.mkdir(parents=True, exist_ok=True)
        observation: dict[str, object] = {"run_id": run_id, "study_id": study_id, "ai_runs": []}
        ai_runs: list[dict[str, str]] = observation["ai_runs"]  # type: ignore[assignment]
        context = self.context()
        try:
            study = context.new_page()
            study_log = Recorder(study, self.stack, ai_runs)
            observation["menu"] = self._menu(study, run_id, study_id, out)
            if observation["menu"].get("found"):  # type: ignore[union-attr]
                observation["dashboard"] = self._dashboard(study, out)
            observation["study_page"] = {"console": study_log.console, "failed_requests": study_log.failed}
        finally:
            context.close()
        observation["formats"] = {
            str(f["id"]): {"offered": any(
                item.get("label") == f["menu_label"] for item in observation["menu"].get("items", [])  # type: ignore[union-attr]
            )}
            for f in formats
        }
        return observation

    def image_stats(self, urls: list[str]) -> list[dict[str, object]]:
        """Each image (a data URL) decoded in the browser and sampled: a blank PNG has one colour."""
        if not urls:
            return []
        page = self.browser.new_page()
        try:
            return page.evaluate(DOM_SCRIPT, {"mode": "imageStats", "urls": urls})
        finally:
            page.close()

    def export_pdf(self, run_id: str, study_id: str, out: Path) -> dict[str, object]:
        """Export → PDF on the study page, as a reader clicks it (`checks.check_pdf_server_ui`).

        A Terminal with server PDFs shows "Preparing your PDF…", starts the export in the reader's
        theme and paper and downloads the file when it's ready; where the server refuses, it says
        "The export couldn’t be made. Try again." (builds before EpochClientPortal 2557114 opened
        the print layout in a new tab instead, so a new tab is still recorded). An earlier build's
        PDF item is the print layout's link. The download's signed address is never recorded.
        """
        observed: dict[str, object] = {"run_id": run_id, "study_id": study_id, "ai_runs": []}
        context = self.context()
        try:
            page = context.new_page()
            Recorder(page, self.stack, observed["ai_runs"])  # type: ignore[arg-type]
            popups: list[Page] = []
            downloads: list[Download] = []
            # Playwright tags each listener, so they're functions, not a list's bound append.
            page.on("popup", lambda popup: popups.append(popup))
            page.on("download", lambda download: downloads.append(download))
            page.goto(f"{self.ui_url}/studies/{study_id}?run={run_id}", wait_until="domcontentloaded", timeout=90_000)
            try:
                page.wait_for_load_state("networkidle", timeout=20_000)
            except PlaywrightTimeout:
                pass
            trigger = page.locator('button[aria-haspopup="menu"]', has_text="Export")
            try:
                trigger.wait_for(state="visible", timeout=120_000)
            except PlaywrightTimeout:
                observed["error"] = "The study page showed no Export menu within 120s"
                return observed
            page.evaluate(TOAST_WATCH)
            trigger.click()
            menu = page.get_by_role("menu")
            menu.wait_for(state="visible", timeout=15_000)
            item = menu.get_by_role("menuitem").filter(has_text="PDF").first
            observed["build"] = "print-link" if item.get_attribute("href") else "server"
            started = time.monotonic()
            if observed["build"] == "print-link":
                with page.expect_popup(timeout=30_000) as opened:
                    item.click()
                observed["popup"] = _print_tab(opened.value)
            else:
                with page.expect_response(_starts_export, timeout=30_000) as created:
                    item.click()
                response = created.value
                observed["post_status"] = response.status
                body = response.request.post_data_json or {}
                observed["paper"], observed["theme"] = body.get("paper"), body.get("theme")
                if response.status >= 400:
                    observed["post_message"] = _message(response)
                if response.status == 202:
                    download = _first(downloads, page.expect_download, SERVER_EXPORT_WAIT_MS)
                    observed["waited_s"] = round(time.monotonic() - started, 1)
                    if download is not None:
                        observed["download"] = _keep(download, out / "server-ui.pdf", observed["waited_s"])
                else:
                    popup = _first(popups, page.expect_popup, FALLBACK_WAIT_MS)
                    if popup is not None:
                        observed["popup"] = _print_tab(popup)
            page.wait_for_timeout(500)
            observed["toasts"] = page.evaluate("window.__epochExportToasts || []")
        except PlaywrightTimeout as error:
            observed["error"] = withhold_urls(f"Timed out: {str(error).splitlines()[0][:300]}")
        finally:
            context.close()
        return observed

    def _menu(self, page: Page, run_id: str, study_id: str, out: Path) -> dict[str, object]:
        url = f"{self.ui_url}/studies/{study_id}?run={run_id}"
        page.goto(url, wait_until="domcontentloaded", timeout=90_000)
        try:  # Let the dashboard draw, so the menu screenshot shows the study.
            page.wait_for_load_state("networkidle", timeout=20_000)
        except PlaywrightTimeout:
            pass
        if urlsplit(page.url).path.startswith("/login"):
            page.screenshot(path=str(out / "study.png"))
            return {
                "found": False,
                "error": f"{self.ui_url} showed its sign-in page: it did not accept the seeded "
                f"{self.stack.environment} login (is it built for user pool client {self.stack.user_pool_client_id}?).",
            }
        # The working menu is a Radix trigger; the "isn't available yet" placeholder isn't. A run
        # that published no dashboard says so, and may keep the placeholder (or, in a showcase,
        # no Export at all): wait for whichever comes first.
        trigger = page.locator('button[aria-haspopup="menu"]', has_text="Export")
        no_dashboard = page.get_by_text(NO_DASHBOARD_NOTICE)
        try:
            trigger.or_(no_dashboard).first.wait_for(state="visible", timeout=120_000)
        except PlaywrightTimeout:
            page.screenshot(path=str(out / "study.png"))
            return {"found": False, "kind": "absent", "error": "The study page showed no Export menu within 120s."}
        if not trigger.is_visible():
            page.wait_for_timeout(2_000)  # The header settles with the page's notice.
        if not trigger.is_visible():
            placeholder = page.locator("button:not([aria-haspopup])", has_text="Export")
            kind = "placeholder" if placeholder.count() else "absent"
            page.screenshot(path=str(out / "study.png"))
            return {"found": False, "kind": kind, "url": url, "no_dashboard_notice": True, "items": []}
        trigger.click()
        menu = page.get_by_role("menu")
        menu.wait_for(state="visible", timeout=15_000)
        details = menu.evaluate(
            """menu => ({
              label: [...menu.children].find(e => !e.matches('[role=menuitem], [role=separator], p'))?.textContent ?? null,
              items: [...menu.querySelectorAll('[role=menuitem]')].map(item => {
                // Visible lines, without the screen-reader-only "(opens in a new tab)".
                const hidden = [...item.querySelectorAll('.sr-only')].map(s => s.textContent.trim());
                const texts = item.innerText.split('\\n').map(t => t.trim()).filter(t => t && !hidden.includes(t));
                return {label: texts[0] ?? null, description: texts[1] ?? null,
                        href: item.getAttribute('href'), target: item.getAttribute('target'),
                        rel: item.getAttribute('rel'), screen_reader: item.querySelector('.sr-only')?.textContent ?? null};
              }),
              note: [...menu.querySelectorAll('p')].map(p => p.textContent).join(' ') || null,
            })"""
        )
        page.screenshot(path=str(out / "menu.png"))
        page.keyboard.press("Escape")
        pdf = next((i for i in details["items"] if i["label"] == "PDF"), None)
        return {"found": True, "kind": "menu", "url": url, **details, "print_href": pdf["href"] if pdf else None}

    def _dashboard(self, page: Page, out: Path) -> dict[str, object]:
        """The study page's dashboard as a reader sees it, every exhibit mounted.

        Exhibits mount as they near view, so the workspace is scrolled through first; an exhibit
        that hasn't mounted still shows its title. The page measures the same way as the print page.
        """
        page.evaluate(
            """async () => {
              const pane = document.querySelector("main") || document.scrollingElement
              for (let at = 0; at <= pane.scrollHeight; at += Math.max(400, pane.clientHeight * 0.8)) {
                pane.scrollTo(0, at)
                await new Promise((resolve) => setTimeout(resolve, 250))
              }
              pane.scrollTo(0, 0)
            }"""
        )
        try:
            page.wait_for_load_state("networkidle", timeout=20_000)
        except PlaywrightTimeout:
            pass
        page.wait_for_timeout(1_000)
        page.screenshot(path=str(out / "study-dashboard.png"))
        return page.evaluate(DOM_SCRIPT, "dashboard")


def withhold_urls(text: str) -> str:
    """Error text as evidence may keep it: an address can be a signed one."""
    return URL.sub("[URL withheld]", text)


def _starts_export(response: Response) -> bool:
    return response.request.method == "POST" and urlsplit(response.url).path == EXPORTS_PATH


def _message(response: Response) -> str | None:
    """Platform's envelope message of a refusal."""
    try:
        body = response.json()
    except Exception:  # noqa: BLE001 — a load balancer's page, or no body.
        return None
    message = body.get("message") if isinstance(body, dict) else None
    return message if isinstance(message, str) else None


def _first(collected: list, expect: Callable[..., object], timeout: float):  # noqa: ANN202
    """The first event already collected by a listener, else the next one, within `timeout` ms.

    The listener sees events that came before the wait began, as a fallback tab does: it opens
    as soon as the refusal reaches the page.
    """
    if collected:
        return collected[0]
    try:
        with expect(timeout=timeout) as info:  # type: ignore[operator]
            pass
        return info.value
    except PlaywrightTimeout:
        return collected[0] if collected else None


def _keep(download: Download, path: Path, at_s: float) -> dict[str, object]:
    """A downloaded file kept as evidence: its name, size and whether it is a PDF; not its address."""
    failure = download.failure()
    if failure:
        return {"suggested_filename": download.suggested_filename, "failure": withhold_urls(failure), "at_s": at_s}
    download.save_as(path)
    return {
        "suggested_filename": download.suggested_filename,
        "path": path.name,
        "at_s": at_s,
        **pdf_file_facts(path, path.with_name(f"{path.stem}-page-1.png")),
    }


def _print_tab(popup: Page) -> dict[str, object]:
    """Where a new tab went: its path and run, then it is closed."""
    try:
        popup.wait_for_load_state("domcontentloaded", timeout=30_000)
    except PlaywrightTimeout:
        pass
    parts = urlsplit(popup.url)
    found = {"path": parts.path, "run": (parse_qs(parts.query).get("run") or [None])[0]}
    popup.close()
    return found
