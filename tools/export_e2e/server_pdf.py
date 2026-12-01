"""Server-made exports (PDF, Markdown, HTML) through Platform's export routes, as the signed-in
owner (no browser). They are what the suite judges the print page by: the print route opens only
with the read pass Platform makes for its renderer (ENG-3029).

EpochPlatform docs/contracts/exports.md (ENG-3029): POST starts an export (202, `queued`), GET
reads its state, DELETE cancels a queued one. The Terminal reads the state every 2 s for at most
2 minutes, and so does the suite. A ready export carries a presigned `download_url`; it is fetched
without the bearer and never recorded: observations keep the URL's place as `REDACTED`, and an
HTTP error is recorded by its type only, because httpx puts the URL in its messages.

Each function returns a JSON-serializable observation; `checks` judges it.
"""

from __future__ import annotations

import base64
import html
import io
import re
import time
import zipfile
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path

import httpx

from .browser import withhold_urls  # noqa: F401 — the runner withholds URLs with it.
from .pdf import pdf_file_facts

EXPORTS_PATH = "/api/v1/platform/exports"
POLL_INTERVAL_S = 2.0
POLL_TIMEOUT_S = 120.0
MAX_BYTES = 50 * 1024 * 1024
FINAL = ("ready", "failed", "cancelled")
REDACTED = "[signed URL withheld]"

Request = Callable[..., httpx.Response]


@dataclass(frozen=True)
class Answer:
    """One answer from an export route: its status, JSON body and Platform's envelope message."""

    status: int
    body: Mapping[str, object] | None = None
    message: str | None = None
    retry_after: str | None = None
    error: str | None = None

    @classmethod
    def of(cls, response: httpx.Response) -> Answer:
        try:
            body = response.json() if response.content else None
        except ValueError:
            body = None
        if not isinstance(body, Mapping):
            body = None
        message = body.get("message") if body is not None and response.status_code >= 400 else None
        return cls(
            response.status_code,
            body if response.status_code < 400 else None,
            message if isinstance(message, str) else None,
            response.headers.get("retry-after"),
        )

    def record(self) -> dict[str, object]:
        value: dict[str, object] = {"status": self.status}
        for key in ("message", "retry_after", "error"):
            if getattr(self, key):
                value[key] = getattr(self, key)
        return value


def public(body: Mapping[str, object] | None) -> dict[str, object] | None:
    """An export as evidence may keep it: the signed download address withheld."""
    if body is None:
        return None
    value = dict(body)
    if value.get("download_url"):
        value["download_url"] = REDACTED
    return value


class Exports:
    """Platform's export routes, through the Backend client's signed-in request (its bearer)."""

    def __init__(self, request: Request):
        self._request = request

    def _call(self, method: str, path: str, **kwargs: object) -> Answer:
        try:
            return Answer.of(self._request(method, path, **kwargs))
        except httpx.HTTPError as error:  # Its message can carry the URL: keep the type only.
            return Answer(0, error=type(error).__name__)

    def create(self, run_id: str, paper: str = "a4", fmt: str = "pdf", theme: str = "light") -> Answer:
        return self._call(
            "POST", EXPORTS_PATH, json={"execution_id": run_id, "format": fmt, "paper": paper, "theme": theme}
        )

    def get(self, export_id: str) -> Answer:
        return self._call("GET", f"{EXPORTS_PATH}/{export_id}")

    def cancel(self, export_id: str) -> Answer:
        return self._call("DELETE", f"{EXPORTS_PATH}/{export_id}")


def poll(
    get: Callable[[str], Answer],
    started: Mapping[str, object],
    *,
    began: float,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
    interval: float = POLL_INTERVAL_S,
    timeout: float = POLL_TIMEOUT_S,
) -> tuple[Mapping[str, object], dict[str, object]]:
    """Reads a queued export every `interval` s until it is final, gone (404) or `timeout` s have
    passed since `began` (the POST). Other errors are read again, as the Terminal does.

    Answers the last export read (signed URL included; the caller withholds it) and the record:
    each state with when it was first seen, the polls, the errors and how the wait ended.
    """
    export_id = str(started.get("export_id"))
    current = started
    transitions = [{"state": current.get("state"), "at_s": round(clock() - began, 1)}]
    errors: list[dict[str, object]] = []
    polls = 0
    outcome = "final"
    while current.get("state") not in FINAL:
        left = timeout - (clock() - began)
        if left <= 0:
            outcome = "timeout"
            break
        sleep(min(interval, left))
        answer = get(export_id)
        polls += 1
        at = round(clock() - began, 1)
        if answer.status == 200 and answer.body is not None and answer.body.get("state"):
            if answer.body.get("state") != current.get("state"):
                transitions.append({"state": answer.body.get("state"), "at_s": at})
            current = answer.body
            continue
        errors.append({**answer.record(), "at_s": at})
        if answer.status == 404:
            outcome = "gone"
            break
    record = {
        "transitions": transitions,
        "polls": polls,
        "errors": errors,
        "outcome": outcome,
        "elapsed_s": round(clock() - began, 1),
    }
    return current, record


def download(
    url: str, limit: int = MAX_BYTES, transport: httpx.BaseTransport | None = None
) -> tuple[dict[str, object], bytes | None]:
    """The file at a presigned address, from a fresh client with no Authorization header.

    Stops reading past `limit`. Answers what the checks need and the bytes (None when unread).
    """
    started = time.monotonic()
    info: dict[str, object] = {}
    data = bytearray()
    try:
        with httpx.Client(timeout=httpx.Timeout(30, read=120), follow_redirects=False, transport=transport) as client:
            with client.stream("GET", url) as response:
                info["status"] = response.status_code
                info["content_type"] = response.headers.get("content-type")
                info["content_disposition"] = response.headers.get("content-disposition")
                if response.status_code == 200:
                    for chunk in response.iter_bytes():
                        data += chunk
                        if len(data) > limit:
                            info["over_limit"] = True
                            break
    except httpx.HTTPError as error:
        info["error"] = type(error).__name__
    info["bytes"] = len(data)
    info["elapsed_s"] = round(time.monotonic() - started, 1)
    return info, (bytes(data) if info.get("status") == 200 and not info.get("error") else None)


KEY_LINE = re.compile(r"^\*\*Key:\*\* ", re.MULTILINE)
NOTE_LINE = re.compile(r"^> \*\*Note:\*\* (.*)$", re.MULTILINE)


def _plain(markdown: str) -> str:
    """A Markdown line's text: backslash escapes and character references undone."""
    return " ".join(html.unescape(re.sub(r"\\(.)", r"\1", markdown)).split())


def markdown_facts(data: bytes) -> dict[str, object]:
    """What a Markdown export (.zip) holds: report.md's title, cover lines, section headings, each
    titled block (charts and tables, with a table's row count), notes, chart keys, briefing
    markers, image references and links; and its chart files."""
    facts: dict[str, object] = {"bytes": len(data), "zip": data[:2] == b"PK"}
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            names = archive.namelist()
            report = archive.read("report.md").decode() if "report.md" in names else ""
    except (zipfile.BadZipFile, KeyError, UnicodeDecodeError) as error:
        facts["error"] = type(error).__name__
        return facts
    lines = report.splitlines()
    blocks: list[dict[str, object]] = []
    table: list[str] = []

    def close_table() -> None:
        if table and blocks:
            blocks[-1]["table_rows"] = max(0, len(table) - 2)  # Less the header and its rule.
        table.clear()

    for line in lines:
        if line.startswith("|"):
            table.append(line)
            continue
        close_table()
        if line.startswith("#### "):
            blocks.append({"title": _plain(line[5:])})
        elif re.match(r"^!\[[^\]]*\]\(charts/", line) and blocks:
            blocks[-1]["image"] = True
    close_table()
    facts.update(
        names=names,
        charts=[name for name in names if name.startswith("charts/") and name.endswith(".png")],
        title=next((_plain(line[2:]) for line in lines if line.startswith("# ")), None),
        cover=[_plain(line) for line in lines if re.match(r"^\*\*(Question|Period|Assets|Run date):\*\* ", line)],
        sections=[_plain(line[3:]) for line in lines if line.startswith("## ")],
        headings=[_plain(line[4:]) for line in lines if line.startswith("### ")],
        blocks=blocks,
        notes=[_plain(note) for note in NOTE_LINE.findall(report)],
        table_lines=sum(1 for line in lines if line.startswith("|")),
        key_lines=len(KEY_LINE.findall(report)),
        checked_items=sum(1 for line in lines if re.match(r"^[-*] \[x\] ", line)),
        dash_lines=sum(1 for line in lines if line.startswith("– ")),
        images=re.findall(r"!\[[^\]]*\]\(([^)]+)\)", report),
        links=re.findall(r"\]\((https?://[^)\s]+)\)", report),
        unsafe="javascript:" in report.lower(),
        text=report,
    )
    return facts


@dataclass
class _Page(HTMLParser):
    """Reads an HTML export: titles, sections, titled cards with their table rows and images,
    notices, links, and anything that would run or load on opening it."""

    theme: str | None = None
    title: str | None = None
    sections: list[str] = field(default_factory=list)
    headings: list[str] = field(default_factory=list)
    blocks: list[dict[str, object]] = field(default_factory=list)
    notices: list[str] = field(default_factory=list)
    images: list[str] = field(default_factory=list)
    external_src: int = 0
    scripts: int = 0
    event_attributes: int = 0
    rows: int = 0
    links: list[str] = field(default_factory=list)
    unsafe_links: list[str] = field(default_factory=list)
    briefing_markers: list[str] = field(default_factory=list)
    text_parts: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._capture: str | None = None
        self._buffer: list[str] = []
        self._in_body = False
        self._in_style = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        if any(name.lower().startswith("on") for name, _ in attrs):
            self.event_attributes += 1
        if tag == "html":
            self.theme = values.get("data-theme")
        elif tag == "script":
            self.scripts += 1
        elif tag == "style":
            self._in_style = True
        elif tag == "tbody":
            self._in_body = True
        elif tag == "tr" and self._in_body:
            self.rows += 1
            if self.blocks:
                self.blocks[-1]["table_rows"] = int(self.blocks[-1].get("table_rows") or 0) + 1  # type: ignore[call-overload]
        elif tag == "img":
            source = values.get("src") or ""
            if source.startswith("data:image/png;base64,"):
                self.images.append(source)
                if self.blocks:
                    self.blocks[-1]["image"] = True
        elif tag == "a":
            href = values.get("href") or ""
            if re.match(r"^https?://", href):
                self.links.append(href)
            if not re.match(r"^https?://", href) or "noopener" not in (values.get("rel") or ""):
                self.unsafe_links.append(f"<a href={href[:60]!r} rel={values.get('rel')!r}>")
        elif tag == "ul" and "briefing" in (values.get("class") or ""):
            marker = re.search(r"marker-(\w+)", values.get("class") or "")
            self.briefing_markers.append(marker[1] if marker else "dot")
        elif tag in ("h1", "h2", "h3", "h4") or (tag == "p" and "notice" in (values.get("class") or "").split()):
            self._capture, self._buffer = tag if tag != "p" else "notice", []
        for name in ("src", "href"):
            if re.match(r"^(?:https?:)?//", values.get(name) or "") and tag != "a":
                self.external_src += 1

    def handle_endtag(self, tag: str) -> None:
        if tag == "tbody":
            self._in_body = False
        if tag == "style":
            self._in_style = False
        if self._capture and (tag == self._capture or (self._capture == "notice" and tag == "p")):
            value = " ".join("".join(self._buffer).split())
            if self._capture == "h1":
                self.title = value
            elif self._capture == "h2":
                self.sections.append(value)
            elif self._capture == "h3":
                self.headings.append(value)
            elif self._capture == "h4":
                self.blocks.append({"title": value})
            else:
                self.notices.append(value)
            self._capture = None

    def handle_data(self, data: str) -> None:
        if self._capture:
            self._buffer.append(data)
        if not self._in_style:
            self.text_parts.append(data)


def html_facts(data: bytes) -> dict[str, object]:
    """What an HTML export holds: its theme, title, sections, each titled card (a table's rows, an
    image), notices, links and anything that would run or load on opening it."""
    text = data.decode(errors="replace")
    page = _Page()
    page.feed(text)
    page.close()
    return {
        "bytes": len(data),
        "doctype": text.lower().startswith("<!doctype html>"),
        "theme": page.theme,
        "title": page.title,
        "sections": page.sections,
        "headings": page.headings,
        "blocks": page.blocks,
        "notes": page.notices,
        "images": len(page.images),
        "external_src": page.external_src,
        "scripts": page.scripts,
        "event_attributes": page.event_attributes,
        "rows": page.rows,
        "links": page.links,
        "unsafe_links": page.unsafe_links,
        "briefing_markers": page.briefing_markers,
        "text": " ".join(" ".join(page.text_parts).split()),
    }


def chart_images(fmt: str, path: Path) -> list[str]:
    """A kept Markdown or HTML export's chart images, as PNG data URLs in the file's order."""
    if fmt == "markdown":
        with zipfile.ZipFile(path) as archive:
            names = sorted(n for n in archive.namelist() if n.startswith("charts/") and n.endswith(".png"))
            return [f"data:image/png;base64,{base64.b64encode(archive.read(n)).decode()}" for n in names]
    if fmt == "html":
        return re.findall(r'src="(data:image/png;base64,[A-Za-z0-9+/=]+)"', path.read_text(errors="replace"))
    return []


FILE_FACTS = {"markdown": markdown_facts, "html": html_facts}
FILE_NAMES = {"markdown": "server-export.zip", "html": "server-export.html"}


def export_file_name(fmt: str, paper: str, theme: str) -> str:
    """Where a kept export is written in the fixture's evidence folder."""
    if fmt in FILE_NAMES:
        return FILE_NAMES[fmt] if theme == "light" else FILE_NAMES[fmt].replace(".", f"-{theme}.")
    return f"server-export-{paper}.pdf" if theme == "light" else f"server-export-{paper}-{theme}.pdf"


def export_run(
    exports: Exports,
    run_id: str,
    out: Path,
    *,
    paper: str = "a4",
    fmt: str = "pdf",
    theme: str = "light",
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
    fetch: Callable[[str], tuple[dict[str, object], bytes | None]] = download,
    pdf_facts: Callable[[Path, Path | None], dict[str, object]] = pdf_file_facts,
) -> dict[str, object]:
    """One server export of a run (a PDF unless `fmt` says Markdown or HTML), in `theme`: POST,
    poll, then download, read and keep the file as evidence."""
    began = clock()
    answer = exports.create(run_id, paper, fmt, theme)
    observed: dict[str, object] = {
        "paper": paper,
        "format": fmt,
        "theme": theme,
        "post": {**answer.record(), "at_s": round(clock() - began, 1)},
    }
    if answer.status != 202 or answer.body is None:
        return observed
    observed["export_id"] = answer.body.get("export_id")
    final, record = poll(exports.get, answer.body, began=began, clock=clock, sleep=sleep)
    observed.update(record)
    observed["export"] = public(final)
    if record["outcome"] == "timeout":
        # As the Terminal does: past its deadline it tells the server it needn't finish.
        observed["cancelled_after_timeout"] = exports.cancel(str(answer.body.get("export_id"))).record()
    url = final.get("download_url")
    if final.get("state") == "ready" and isinstance(url, str) and url:
        info, data = fetch(url)
        if data is not None and not info.get("over_limit"):
            path = out / export_file_name(fmt, paper, theme)
            path.write_bytes(data)
            info["path"] = path.name
            if fmt in FILE_FACTS:
                info.update(FILE_FACTS[fmt](data))
            else:
                info.update(pdf_facts(path, path.with_name(f"{path.stem}-page-1.png")))
        observed["download"] = info
    return observed


def cancel_probe(exports: Exports, run_id: str, paper: str = "a4") -> dict[str, object]:
    """Starts an export and cancels it at once: no GET comes between, so it is still queued
    when DELETE arrives (Platform finalises a record only on a read). Then reads its state."""
    answer = exports.create(run_id, paper)
    observed: dict[str, object] = {"post": answer.record()}
    if answer.status != 202 or answer.body is None:
        return observed
    export_id = str(answer.body.get("export_id"))
    observed["export_id"] = export_id
    observed["state_before"] = answer.body.get("state")
    observed["delete"] = exports.cancel(export_id).record()
    after = exports.get(export_id)
    observed["after"] = {**after.record(), "state": (after.body or {}).get("state")}
    return observed


def other_owner_probe(other: Exports | None, export_id: str | None) -> dict[str, object]:
    """Another owner's read of this owner's export: Platform answers 404, as for an unknown ID.
    The suite signs in as one owner, so without a second identity nothing is tried."""
    if other is None:
        return {"second_identity": False}
    if not export_id:
        return {"second_identity": True, "export_id": None}
    return {"second_identity": True, "export_id": export_id, "get": other.get(export_id).record()}


def cost_statement(posts: Sequence[Mapping[str, object]]) -> str:
    """The Cost section's sentence on server PDFs: how many the suite asked for and what they cost."""
    if not posts:
        return ""
    answers = Counter(str(p.get("status") or "no answer") for p in posts)
    made = answers.get("202", 0)
    summary = ", ".join(f"{count}× {status}" for status, count in sorted(answers.items()))
    return (
        f" Server PDF: the suite asked Platform for {len(posts)} exports ({summary}); {made} were made. "
        "A server export prints a run's saved dashboard in a headless browser on Platform: it makes no "
        "model call and creates no run."
    )
