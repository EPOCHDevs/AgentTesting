"""The export suite's pure parts: catalog, run profiles, Arrow row counts, state, reading Platform's
files and the checks."""

from __future__ import annotations

import copy
import json
import struct
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest

from tools.export_e2e import backend as backend_module
from tools.export_e2e import checks, report
from tools.export_e2e.catalog import (
    CATALOG,
    Fixture,
    Format,
    Profile,
    arrow_row_count,
    check_creatable,
    choose,
    load_catalog,
    matches,
    profile,
    result_categories,
    visible_columns,
)

RUN = "11111111-1111-4111-8111-111111111111"
STUDY = "22222222-2222-4222-8222-222222222222"
FORMATS = (
    Format("pdf", "PDF", True),
    Format("markdown", "Markdown", False, ("ENG-3031",)),
    Format("space", "Save to Space", False),
)


# --- catalog ----------------------------------------------------------------------


def test_the_campaign_catalog_loads_and_creates_nothing_that_calls_a_model() -> None:
    catalog = load_catalog()
    ids = [f.id for f in catalog.fixtures]
    assert len(ids) == len(set(ids))
    scripts = [f for f in catalog.fixtures if f.script]
    assert {f.id for f in scripts} == {"chart-gallery", "authored-literal"}
    for fixture in scripts:
        check_creatable(fixture.script.source())  # type: ignore[union-attr]
        assert fixture.script.assets == ()  # type: ignore[union-attr]  # Source-free.
    # Shapes that would spend AI usage to create are reuse-only and say why.
    for name in ("backtest", "monte-carlo", "tuning", "usage-limit-skipped"):
        fixture = catalog.get(name)
        assert fixture.script is None and fixture.create_cost
    assert "AreaRange" in catalog.chart_kinds and "HeatMap:Geographic" in catalog.chart_kinds
    assert [f.menu_label for f in catalog.formats] == ["PDF", "Markdown", "HTML", "Save to Space"]


def test_a_script_that_calls_a_model_is_refused() -> None:
    with pytest.raises(ValueError, match="llm_call"):
        check_creatable('notes = llm_call (facts={}, instructions="x")')
    check_creatable("# A comment may mention llm_call without calling it.\ngauge()(values=1.0)")


def write_catalog(tmp_path: Path, fixtures: list[dict]) -> Path:
    path = tmp_path / "catalog.json"
    path.write_text(
        json.dumps({"formats": [{"id": "pdf", "menu_label": "PDF", "implemented": True}], "chart_kinds": [], "fixtures": fixtures})
    )
    return path


def test_catalog_rejects_unknown_rules_scripts_outside_the_campaign_and_model_calls(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="unknown match keys"):
        load_catalog(write_catalog(tmp_path, [{"id": "a", "shape": "x", "match": {"colour": "red"}}]))
    outside = tmp_path.parent / "outside.epochscript"
    outside.write_text("gauge()(values=1.0)")
    spec = {"name": "n", "description": "d", "period": {"start": "2025-01-02", "end": "2025-01-03"}}
    with pytest.raises(ValueError, match="not in the campaign"):
        load_catalog(write_catalog(tmp_path, [{"id": "a", "shape": "x", "script": {**spec, "path": "../outside.epochscript"}}]))
    (tmp_path / "paid.epochscript").write_text("x = llm_call(facts={})")
    with pytest.raises(ValueError, match="llm_call"):
        load_catalog(write_catalog(tmp_path, [{"id": "a", "shape": "x", "script": {**spec, "path": "paid.epochscript"}}]))
    with pytest.raises(ValueError, match="unique"):
        load_catalog(write_catalog(tmp_path, [{"id": "a", "shape": "x", "match": {}}] * 2))


def test_a_script_fixture_identity_changes_with_its_source(tmp_path: Path) -> None:
    (tmp_path / "s.epochscript").write_text("gauge()(values=1.0)")
    spec = {"name": "n", "description": "d", "path": "s.epochscript", "period": {"start": "2025-01-02", "end": "2025-01-03"}}
    catalog = load_catalog(write_catalog(tmp_path, [{"id": "a", "shape": "x", "script": spec}]))
    first = catalog.get("a").script.spec_hash()  # type: ignore[union-attr]
    (tmp_path / "s.epochscript").write_text("gauge()(values=2.0)")
    assert catalog.get("a").script.spec_hash() != first  # type: ignore[union-attr]


# --- Arrow row counts -------------------------------------------------------------------


def _message(header_type: int, rows: int, body: int) -> bytes:
    """A flatbuffer Message {version, header_type, header: RecordBatch {length}, bodyLength}."""
    buffer = bytearray(64)
    struct.pack_into("<I", buffer, 0, 16)  # Root table at 16.
    struct.pack_into("<6H", buffer, 4, 12, 20, 6, 4, 16, 8)  # Message vtable.
    struct.pack_into("<i", buffer, 16, 16 - 4)
    struct.pack_into("<B", buffer, 20, header_type)
    struct.pack_into("<h", buffer, 22, 4)  # MetadataVersion V5
    struct.pack_into("<q", buffer, 24, body)
    struct.pack_into("<I", buffer, 32, 48 - 32)  # header -> RecordBatch table at 48.
    struct.pack_into("<3H", buffer, 36, 6, 16, 8)  # RecordBatch vtable.
    struct.pack_into("<i", buffer, 48, 48 - 36)
    struct.pack_into("<q", buffer, 56, rows)
    return bytes(buffer)


def _stream(batches: list[int]) -> bytes:
    out = bytearray()
    for header_type, rows in [(1, 0), *[(3, n) for n in batches]]:
        meta = _message(header_type, rows, 16 if header_type == 3 else 0)
        out += struct.pack("<Ii", 0xFFFFFFFF, len(meta)) + meta
        out += bytes(16 if header_type == 3 else 0)
    return bytes(out + struct.pack("<Ii", 0xFFFFFFFF, 0))


def test_arrow_row_count_sums_record_batches_in_streams_and_files() -> None:
    stream = _stream([3, 5])
    assert arrow_row_count(stream) == 8
    file = b"ARROW1\x00\x00" + stream + b"footer-bytes" + struct.pack("<i", 12) + b"ARROW1"
    assert arrow_row_count(file) == 8
    assert arrow_row_count(_stream([])) == 0


# --- profiles and matching -------------------------------------------------------------------


def schema(**content: object) -> dict:
    return {
        "charts": [
            {"category": "Prices", "id": "c1", "title": "Close", "chart_def": {"kind": "Lines"}},
            {"category": "Grid", "id": "h1", "title": "Map", "chart_def": {"kind": "HeatMap", "layout": "Geographic"}},
            {"category": "Grid", "id": "h2", "title": "Matrix", "chart_def": {"kind": "HeatMap"}},
        ],
        "tables": [
            {"category": "Prices", "index": 0, "title": "Cards", "flavor": "Cards", "columns": [], "cards": [{}, {}]},
            {
                "category": "Prices",
                "index": 1,
                "title": "Rows",
                "flavor": "Detailed",
                "data_id": "t1",
                "columns": [
                    {"id": "a"},
                    {"id": "b", "suffix_column_id": "c"},
                    {"id": "c"},
                    {"id": "d", "content_role": "Guide"},
                    {"id": "e", "initially_hidden": True},
                ],
            },
        ],
        "content": content,
    }


EXECUTION = {
    "id": RUN,
    "definition_id": STUDY,
    "status": "completed",
    "execution_type": "research",
    "period": {"start": "2024-01-02", "end": "2024-03-28"},
    "created_at": 1700000000000,
}


def test_profile_reads_kinds_layouts_visible_columns_rows_and_written_up_content() -> None:
    content = {
        "categories": [],
        "sections": [{"executive_summary": {"briefing": {"items": [{"text": "x"}]}}}],
        "markdown": [{"markdown": "", "briefing": {"items": [{"text": "A note"}]}}, {"markdown": " ", "hidden": True}],
        "graphs": [],
    }
    whole = schema(**content) | {"ai_text": {"status": "skipped", "reason": "usage_limit"}}
    run = profile(
        EXECUTION,
        {"ALL": {"charts_count": 3, "tables_count": 2, "cards_count": 2}},
        {"ALL": whole},
        {("ALL", "t1"): 424},
        name="Study",
    )
    assert run.chart_kinds == ["HeatMap:Geographic", "HeatMap:Matrix", "Lines"]
    assert run.authored and run.briefings == 2 and run.notes == 1
    assert run.ai_text_skipped and run.cards == 2
    assert run.max_table_rows == 424 and run.max_table_columns == 2  # a, and b with c as its suffix.
    assert run.exhibit_categories == ["Grid", "Prices"]
    assert Profile.from_json(json.loads(json.dumps(run.to_json()))).to_json() == run.to_json()


def test_result_categories_prefer_specific_categories_over_all() -> None:
    assert result_categories({"ALL": {"charts_count": 1}, "Risk": {"tables_count": 1}, "Empty": {"charts_count": 0}}) == ["Risk"]
    assert result_categories({"ALL": {"content_count": 2}}) == ["ALL"]
    assert result_categories({}) == []
    assert visible_columns({"columns": [{"id": "a"}, {"id": "b", "content_role": "Diagnostic"}]}) == 1


def run_profile(run_id: str, **fields: object) -> Profile:
    base = {"run_id": run_id, "study_id": STUDY, "execution_type": "research", "status": "completed", "created_at": 1, "period": None}
    return Profile(**(base | fields))  # type: ignore[arg-type]


def test_matching_explains_misses_and_choose_prefers_then_falls_back_to_taken_runs() -> None:
    wide = run_profile("wide", tables=[{"category": "A", "columns": 25, "rows": 3}], created_at=1)
    narrow = run_profile("narrow", tables=[{"category": "A", "columns": 7, "rows": 3}], created_at=2)
    failed = run_profile("failed", status="failed", tables=[{"category": "A", "columns": 30, "rows": 3}])
    fixture = Fixture("wide-table", "x", match={"min_table_columns": 7}, prefer="max_table_columns")
    assert matches({"min_table_columns": 8}, narrow) == ["widest table has 7 columns"]
    assert "status is failed" in matches({}, failed)
    assert choose(fixture, [narrow, wide, failed]).run_id == "wide"  # type: ignore[union-attr]
    assert choose(fixture, [narrow, wide], exclude={"wide"}).run_id == "narrow"  # type: ignore[union-attr]
    assert matches({"has_results": False}, run_profile("empty")) == []
    assert matches({"execution_type": ["monte_carlo", "montecarlo"]}, narrow) == ["execution type is research"]


# --- state and idempotent creation ------------------------------------------------------------------


def test_state_belongs_to_one_environment_and_account(tmp_path: Path) -> None:
    path = tmp_path / "state-dev.json"
    state = backend_module.State(path, "dev", "owner-a")
    state.fixtures["a"] = {"origin": "reused", "run_id": RUN}
    state.save()
    assert oct(path.stat().st_mode & 0o777) == "0o600"
    assert backend_module.State(path, "dev", "owner-a").fixtures["a"]["run_id"] == RUN
    with pytest.raises(ValueError, match="another environment or account"):
        backend_module.State(path, "dev", "owner-b")
    with pytest.raises(ValueError, match="another environment or account"):
        backend_module.State(path, "qa", "owner-a")


class FakeBackend:
    def __init__(self, fail_start: bool = False):
        self.calls: list[str] = []
        self.runs: dict[str, dict] = {}
        self.fail_start = fail_start

    def validate(self, source, start, end, assets, study_type="research"):  # noqa: ANN001, ANN201
        self.calls.append("validate")
        return {"status": "ok"}

    def create_definition(self, name, description, source, assets):  # noqa: ANN001, ANN201
        self.calls.append("definition")
        return STUDY

    def execution(self, run_id):  # noqa: ANN001, ANN201
        return self.runs.get(run_id)

    def start_execution(self, definition_id, execution_id, start, end):  # noqa: ANN001, ANN201
        self.calls.append(f"start {execution_id}")
        if self.fail_start:
            raise ConnectionError("dropped")
        self.runs[execution_id] = {"id": execution_id, "status": "completed", "execution_type": "research", "definition_id": definition_id}

    def wait(self, run_id, timeout=900):  # noqa: ANN001, ANN201
        return self.runs[run_id]


def test_creating_a_fixture_twice_or_after_an_interruption_never_duplicates(tmp_path: Path) -> None:
    (tmp_path / "s.epochscript").write_text("gauge()(values=1.0)")
    spec = {"name": "n", "description": "d", "path": "s.epochscript", "period": {"start": "2025-01-02", "end": "2025-01-03"}}
    fixture = load_catalog(write_catalog(tmp_path, [{"id": "a", "shape": "x", "script": spec}])).get("a")
    state = backend_module.State(tmp_path / "state.json", "dev", "owner")
    interrupted = FakeBackend(fail_start=True)
    with pytest.raises(ConnectionError):
        backend_module.create_fixture(interrupted, state, fixture, log=lambda _: None)  # type: ignore[arg-type]
    pending = json.loads((tmp_path / "state.json").read_text())["fixtures"]["a"]
    assert pending["definition_id"] == STUDY and pending["run_id"]  # Recorded before the request.
    resumed = FakeBackend()
    run_id = backend_module.create_fixture(resumed, state, fixture, log=lambda _: None)  # type: ignore[arg-type]
    assert run_id == pending["run_id"]
    assert resumed.calls == [f"start {run_id}"]  # Same definition, same client-chosen run id.
    again = backend_module.create_fixture(resumed, state, fixture, log=lambda _: None)  # type: ignore[arg-type]
    assert again == run_id and resumed.calls == [f"start {run_id}"]


# --- checks on a recorded observation ------------------------------------------------------------------
#
# Since ENG-3029 the print page opens only with Platform's read pass, so an observation is the study
# page's dashboard as drawn and the files Platform made of it; the checks compare the two, and the
# files with Backend's record of the run (the profile).

from tools.export_e2e import server_pdf  # noqa: E402

EXPORT_ID = "0190a1b2-c3d4-7e5f-8a6b-1c2d3e4f5a6b"
SIGNED = "https://exports.example.test/exports/owner/x/export.pdf?X-Amz-Signature=secret"
PDF_BYTES = b"%PDF-1.7 /Type /Pages /Count 2 /Type /Page /Type /Page %%EOF"
FILE_NAME = "Election returns – 16 Nov 2026.pdf"
CREATED = int(datetime(2026, 11, 16, 5, 43, 47, tzinfo=UTC).timestamp() * 1000)
REUTERS = "https://www.reuters.com/markets/x"


def exported(state: str, **fields: object) -> dict:
    return {"export_id": EXPORT_ID, "execution_id": RUN, "format": "pdf", "paper": "a4", "state": state, **fields}


READY = exported("ready", file_name=FILE_NAME, download_url=SIGNED, download_expires_at="2026-11-19T09:05:00Z")


def exhibits() -> list[dict]:
    """The study page's charts and tables, as dom.js measures them: a chart, a chart split into two
    panels, a group of metric cards, a long table and a wide one."""
    return [
        {"title": "Close", "section": "Overview", "panels": [], "canvases": 1, "tables": [], "cards": 0, "text": "Close"},
        {"title": "Returns", "section": "Overview", "panels": [{"title": "US", "canvases": 1}, {"title": "EU", "canvases": 1}], "canvases": 0, "tables": [], "cards": 0, "text": "Returns"},
        {"title": "Headline", "section": "Overview", "panels": [], "canvases": 0, "tables": [], "cards": 3, "text": "Headline"},
        {"title": "All rows", "section": "Rows", "panels": [], "canvases": 0, "tables": [{"body_rows": 250}], "cards": 0, "text": "All rows"},
        {"title": "Wide", "section": "Rows", "panels": [], "canvases": 0, "tables": [{"body_rows": 6}], "cards": 0, "text": "Wide"},
    ]


def dashboard() -> dict:
    """The study page's dashboard, as dom.js measures it."""
    return {
        "found": True,
        "headings": ["Overview", "Rows", "Suggested studies"],
        "exhibits": exhibits(),
        "metric_groups": [],
        "links": [["reuters.com", REUTERS]],
        "controls": ["Show methods and checks", "Download PNG"],
        "pending": 0,
    }


WIDE_PARTS = checks.printed_column_parts(24)
LIMIT_LINE = "Showing 200 of 250 rows. The Markdown export has every row."
# What pdftotext reads from Platform's PDF: the cover, then the dashboard, headings in capitals.
PDF_TEXT = (
    "Exported from Epoch on 1 Dec 2026\nElection returns\nHow did returns differ?\n"
    "Period: 2 Jan 2024 – 28 Mar 2024 · Run: 16 Nov 2026, 05:43\n\x0c"
    "OVERVIEW\nCLOSE\nRETURNS\nUS\nEU\nHEADLINE\n3.1%\n\x0cROWS\nAll\nrows\nA B\n0 0,000\n"
    f"{LIMIT_LINE}\nWide\n" + "\n".join(f"{label}\nC1 C2" for label in WIDE_PARTS) + "\n3 of 3\n"
)
CHART_IMAGE = {"page": 2, "type": "image", "width": 1294, "height": 660, "size": [1294, 660], "distinct_colors": 120, "non_background": 0.3}


def pdf_read(text: str | None = PDF_TEXT, corner: tuple[int, int, int] = (255, 255, 255), media_box: list[float] | None = None) -> dict:
    """A downloaded server PDF as `pdf.pdf_file_facts` reads it."""
    return {
        "status": 200,
        "content_type": "application/pdf",
        "content_disposition": 'attachment; filename="x.pdf"',
        "bytes": 90000,
        "path": "server-export-a4.pdf",
        "pdf_header": True,
        "pages": 3,
        "media_box": media_box or [0, 0, 595.92, 842.88],
        "uris": [REUTERS],
        "text": text,
        "page1_corner": {"corner_rgb": list(corner), "mean_brightness": 200.0, "size": [166, 235]},
        # Three charts (one, and a split chart's two panels) and a country flag.
        "images": [dict(CHART_IMAGE, num=n) for n in (0, 2, 4)] + [{"page": 2, "num": 6, "type": "image", "width": 40, "height": 40}],
        "margins": {"words": 120, "outside": 0, "examples": []},
    }


def server_made(download: dict | None = None, theme: str = "light") -> dict:
    """The API's server PDF, as `server_pdf.export_run` records it."""
    return {
        "paper": "a4",
        "format": "pdf",
        "theme": theme,
        "post": {"status": 202, "at_s": 0.1},
        "export_id": EXPORT_ID,
        "transitions": [{"state": "queued", "at_s": 0.0}, {"state": "ready", "at_s": 4.0}],
        "polls": 2,
        "errors": [],
        "outcome": "final",
        "elapsed_s": 4.0,
        "export": {**READY, "download_url": server_pdf.REDACTED},
        "download": download or pdf_read(),
    }


def observation() -> dict:
    return {
        "run_id": RUN,
        "study_id": STUDY,
        "ai_runs": [],
        "menu": {
            "found": True,
            "label": checks.MENU_LABEL,
            "note": checks.MENU_NOTE,
            "items": [{"label": "PDF", "description": checks.PDF_DESCRIPTION, "href": f"/print/studies/{STUDY}?run={RUN}", "target": "_blank", "rel": "noopener noreferrer"}],
        },
        "formats": {"pdf": {"offered": True}, "markdown": {"offered": False}, "space": {"offered": False}},
        "dashboard": dashboard(),
        "study_page": {"console": [], "failed_requests": []},
        "server_pdf": server_made(),
    }


FIXTURE = Fixture("long-table", "Table with more than 200 rows", match={"min_table_rows": 201})
PROFILE = run_profile(
    RUN,
    name="Election returns",
    period={"start": "2024-01-02", "end": "2024-03-28"},
    created_at=CREATED,
    categories=["ALL"],
    charts=[
        {"category": "Overview", "id": "c1", "kind": "Lines", "title": "Close"},
        {"category": "Overview", "id": "c2", "kind": "Bar", "title": "Returns"},
    ],
    tables=[
        {"category": "Overview", "title": "Headline", "flavor": "Cards", "columns": 0, "rows": None},
        {"category": "Rows", "title": "All rows", "flavor": "Detailed", "columns": 2, "rows": 250},
        {"category": "Rows", "title": "Wide", "flavor": "Detailed", "columns": 24, "rows": 6},
    ],
)


def statuses(obs: dict, fixture: Fixture = FIXTURE, run: Profile | None = PROFILE) -> dict[str, str]:
    return {r.check: r.status for r in checks.evaluate(obs, fixture, FORMATS, run)}


def failing(obs: dict, run: Profile | None = PROFILE, fixture: Fixture = FIXTURE) -> dict[str, str]:
    return {r.check: r.detail for r in checks.evaluate(obs, fixture, FORMATS, run) if r.status == "fail"}


def with_text(text: str | None) -> dict:
    obs = observation()
    obs["server_pdf"]["download"]["text"] = text
    return obs


def test_a_faithful_export_passes_every_check() -> None:
    results = checks.evaluate(observation(), FIXTURE, FORMATS, PROFILE)
    assert {r.check: r.status for r in results if r.status != "pass"} == {
        "format-markdown": "skip",
        "format-space": "skip",
        "no-internal-reasons": "skip",  # Backend recorded no AI text failure.
    }
    detail = {r.check: r.detail for r in results}
    assert detail["pdf-matches-dashboard"] == "5 charts and tables under 2 section headings, in the study page's order (3 pages)"
    assert detail["charts-drawn"] == "3 chart images printed for the study page's 3 charts, none blank"
    assert detail["row-limit"].startswith("1 tables over 200 rows print the limit line; 1 wide tables print in column parts")
    assert detail["cover"] == "Page 1: Election returns · Exported from Epoch on · Period: 2 Jan 2024 – 28 Mar 2024 · Run: 16 Nov 2026, 05:43"
    assert detail["export-themes"] == "light (API, a4): page 1's margin rgb(255, 255, 255)"
    assert checks.outcome(results) == "pass"


def test_the_menu_flags_new_formats_and_a_wrong_print_link() -> None:
    obs = observation()
    obs["menu"]["items"].append({"label": "Word"})
    obs["menu"]["items"][0]["href"] = f"/print/studies/other?run={RUN}"
    detail = failing(obs)["export-menu"]
    assert "unrecognised items ['Word']" in detail and "expected '/print/studies/" in detail
    offered = observation()
    offered["formats"]["markdown"] = {"offered": True}
    assert failing(offered)["format-markdown"] == "Markdown is offered, but the suite has no check for it yet"


def test_the_pdf_must_print_the_dashboard_in_the_study_pages_order() -> None:
    assert checks.dashboard_outline(dashboard()) == ["Overview", "Close", "Returns", "US", "EU", "Headline", "Rows", "All rows", "Wide"]
    lost = failing(with_text(PDF_TEXT.replace("RETURNS\nUS\nEU\n", "")))["pdf-matches-dashboard"]
    assert lost.startswith("3 of 9 headings and titles aren't printed in the study page's order: 'Returns', 'US', 'EU'")
    moved = PDF_TEXT.replace("OVERVIEW\nCLOSE\n", "").replace("ROWS\n", "ROWS\nOVERVIEW\nCLOSE\n")
    assert "aren't printed in the study page's order" in failing(with_text(moved))["pdf-matches-dashboard"]
    unmeasured = observation()
    unmeasured["dashboard"] = {"found": False}
    assert statuses(unmeasured)["pdf-matches-dashboard"] == "skip"
    without_poppler = next(r for r in checks.evaluate(with_text(None), FIXTURE, FORMATS, PROFILE) if r.check == "pdf-matches-dashboard")
    assert without_poppler.status == "skip" and "pdftotext" in without_poppler.detail


def test_the_cover_names_the_study_its_period_and_its_run() -> None:
    detail = failing(with_text(PDF_TEXT.replace("Period: 2 Jan 2024 – 28 Mar 2024 · ", "")))["cover"]
    assert detail == "Page 1 lacks 'Period: 2 Jan 2024 – 28 Mar 2024'"
    # The cover is page 1: the title on a later page doesn't count.
    late = PDF_TEXT.replace("Election returns\n", "").replace("ROWS\n", "ROWS\nElection returns\n")
    assert "Page 1 lacks 'Election returns'" in failing(with_text(late))["cover"]
    assert statuses(observation(), run=None)["cover"] == "skip"


def test_every_chart_the_study_page_draws_prints_as_an_image_and_none_is_blank() -> None:
    fewer = observation()
    fewer["server_pdf"]["download"]["images"] = fewer["server_pdf"]["download"]["images"][1:]
    assert failing(fewer)["charts-drawn"] == "2 chart images printed, the study page draws 3 charts"
    blank = observation()
    blank["server_pdf"]["download"]["images"][1] |= {"distinct_colors": 1, "non_background": 0.0}
    assert failing(blank)["charts-drawn"] == "1 printed charts are blank, on pages [2]"
    no_poppler = observation()
    no_poppler["server_pdf"]["download"]["images"] = None
    assert statuses(no_poppler)["charts-drawn"] == "skip"


def test_a_split_charts_panels_count_before_their_canvases_are_drawn() -> None:
    # The study page mounts a panel's canvas only as it nears view: a panel measured before then
    # is still a chart the files must have.
    undrawn = observation()
    for panel in undrawn["dashboard"]["exhibits"][1]["panels"]:
        panel["canvases"] = 0
    assert checks.drawn_charts(undrawn["dashboard"]) == 3
    undrawn["server_pdf"]["download"]["images"] = undrawn["server_pdf"]["download"]["images"][1:]
    assert failing(undrawn)["charts-drawn"] == "2 chart images printed, the study page draws 3 charts"


def test_text_past_the_side_margins_fails() -> None:
    obs = observation()
    obs["server_pdf"]["download"]["margins"] = {"words": 120, "outside": 2, "examples": [{"page": 3, "word": "1,234,567", "past_pt": 18.5}]}
    assert failing(obs)["pdf-within-margins"] == "2 words print past the side margins: '1,234,567' p3 +18.5pt"


def test_column_parts_follow_the_terminals_split() -> None:
    assert checks.printed_column_parts(8) == []
    assert checks.printed_column_parts(10) == ["Columns 1–6 of 10", "Columns 7–10 of 10"]
    assert WIDE_PARTS == ["Columns 1–7 of 24", "Columns 8–13 of 24", "Columns 14–19 of 24", "Columns 20–24 of 24"]


def test_long_and_wide_tables_print_the_limit_line_and_every_column_part() -> None:
    assert "'All rows' has 250 rows but no line" in failing(with_text(PDF_TEXT.replace(LIMIT_LINE, "")))["row-limit"]
    stray = failing(with_text(PDF_TEXT + "Showing 200 of 999 rows. The Markdown export has every row."))["row-limit"]
    assert "limit lines for [999] rows, but no printed table has that many" in stray
    gap = failing(with_text(PDF_TEXT.replace("Columns 14–19 of 24", "Columns 15–19 of 24")))["row-limit"]
    assert "column parts" in gap and "for 24 columns" in gap
    whole = PDF_TEXT
    for label in WIDE_PARTS:
        whole = whole.replace(label, "")
    assert "'Wide' has 24 columns on the study page but prints no column parts" in failing(with_text(whole))["row-limit"]
    short = copy.deepcopy(PROFILE)
    short.tables = [t | {"rows": 6} for t in short.tables if t.get("rows") is not None]
    assert "limit lines for [250] rows" in failing(observation(), run=short)["row-limit"]


def test_column_parts_follow_the_columns_the_study_page_draws() -> None:
    # Backend counts 9 visible columns; the study page draws 10, and so does the PDF, in two parts.
    obs = with_text(PDF_TEXT + "Ten\nColumns 1–6 of 10\nColumns 7–10 of 10\n")
    obs["dashboard"]["exhibits"].append({"title": "Ten", "section": "Rows", "panels": [], "canvases": 0, "tables": [{"header_cells": 10, "body_rows": 4}], "cards": 0})
    run = copy.deepcopy(PROFILE)
    run.tables.append({"category": "Rows", "title": "Ten", "flavor": "Detailed", "columns": 9, "rows": 4})
    assert statuses(obs, run=run)["row-limit"] == "pass"
    obs["server_pdf"]["download"]["text"] = PDF_TEXT + "Ten\n"
    assert "'Ten' has 10 columns on the study page but prints no column parts" in failing(obs, run=run)["row-limit"]


def test_ai_text_notices_are_printed_as_backend_recorded_them() -> None:
    skipped = copy.deepcopy(PROFILE)
    skipped.ai_text_skipped = True
    assert failing(observation(), run=skipped)["ai-text-notices"] == "Backend skipped AI text for the usage limit, but the PDF has no notice"
    printed = with_text(PDF_TEXT.replace("\x0cOVERVIEW", f"{checks.USAGE_LIMIT_NOTICE}\n\x0cOVERVIEW"))
    assert statuses(printed, run=skipped)["ai-text-notices"] == "pass"
    assert "a usage-limit notice Backend did not record" in failing(printed)["ai-text-notices"]
    unrecorded = with_text(PDF_TEXT + checks.AI_TEXT_UNAVAILABLE_NOTICE)
    assert "but Backend's AI text didn't fail" in failing(unrecorded)["ai-text-notices"]


def test_screen_controls_in_the_pdf_fail() -> None:
    detail = failing(with_text(PDF_TEXT + "Show more\nStrategy Benchmark +3 more"))["pdf-no-screen-controls"]
    assert detail == "The PDF prints screen controls: ['Show more', '+3 more']"


def test_the_fixture_shape_is_read_from_what_prints() -> None:
    assert next(r.detail for r in checks.evaluate(observation(), FIXTURE, FORMATS, PROFILE) if r.check == "fixture-shape") == (
        "longest printed table 250 rows; chart kinds Bar, Lines"
    )
    assert "no printed table has 201+ rows (longest 6)" in failing(with_text(PDF_TEXT.replace("All\nrows", "")))["fixture-shape"]
    pies = Fixture("research-cards-lines-bars", "x", match={"chart_kinds": ["Lines", "Pie"], "min_categories": 3})
    detail = failing(observation(), fixture=pies)["fixture-shape"]
    assert "no printed Pie chart" in detail and "2 sections printed for 2 categories" in detail


def test_assistant_runs_fail() -> None:
    obs = observation()
    obs["ai_runs"] = [{"method": "POST", "url": "https://agent/threads/t/runs/stream"}]
    assert "Started assistant runs" in failing(obs)["no-assistant-runs"]


def test_chart_kind_coverage_and_report() -> None:
    coverage = checks.chart_coverage(["Lines", "AreaRange"], {"long-table": (PROFILE, observation(), "pass")})
    assert coverage == {"Lines": [{"fixture": "long-table", "charts": "pass"}], "AreaRange": [], "Bar": [{"fixture": "long-table", "charts": "pass"}]}
    results = [r.to_json() for r in checks.evaluate(observation(), FIXTURE, FORMATS, PROFILE)]
    text = report.render(
        {
            "attempt": "a",
            "environment": "dev",
            "ui_url": "https://app",
            "backend_url": "https://api",
            "started_at": "t",
            "fixtures": [
                {"id": "long-table", "shape": "x", "run_id": RUN, "origin": "reused", "outcome": "pass", "results": results},
                {"id": "tuning", "shape": "Tuning", "outcome": "uncovered", "reason": "No run; costs AI."},
            ],
            "chart_kinds": coverage,
            "formats": {"PDF": "offered and checked"},
        }
    )
    assert "| AreaRange | not covered | — |" in text and "**tuning** (Tuning): No run; costs AI." in text
    assert "| Kind | Printed by | Charts drawn |" in text


def test_the_catalog_path_is_the_campaign() -> None:
    assert CATALOG.parts[-3:] == ("campaigns", "export-e2e", "catalog.json")


NO_DASHBOARD = Fixture("no-dashboard", "x", match={"has_results": False})


# --- a local Terminal against the environment's Backend --------------------------------------------

from tools.agent_testing import Stack  # noqa: E402
from tools.export_e2e import browser, target  # noqa: E402

DEV_STACK = Stack(
    ai_url="https://agent.example.test",
    backend_url="https://api.example.test",
    ui_url="https://app.example.test",
    environment="dev",
    user_pool_id="us-west-1_Pool",
    user_pool_client_id="client123",
)


@pytest.mark.parametrize(
    ("given", "origin"),
    [
        ("http://localhost:3002", "http://localhost:3002"),
        ("http://localhost:3002/", "http://localhost:3002"),
        ("https://127.0.0.1:8443", "https://127.0.0.1:8443"),
        ("http://[::1]:5173", "http://[::1]:5173"),
        ("http://terminal.localhost:3000", "http://terminal.localhost:3000"),
    ],
)
def test_a_local_terminal_origin_is_accepted(given: str, origin: str) -> None:
    assert target.override_origin(given, "dev") == origin


@pytest.mark.parametrize(
    "given",
    ["https://app.dev.epoch.trade.evil.test", "http://192.168.1.4:3000", "http://localhost:3002/studies", "http://user:pw@localhost:3002", "ftp://localhost", "http://localhost:3002?x=1"],
)
def test_other_origins_never_receive_the_sign_in(given: str) -> None:
    with pytest.raises(ValueError):
        target.override_origin(given, "dev")


def test_an_overridden_terminal_is_recorded_in_the_attempt_identity() -> None:
    assert target.identity(DEV_STACK) == DEV_STACK.identity()
    services = target.identity(DEV_STACK, "http://localhost:3002")
    assert services["ui_url"] == "http://localhost:3002"
    assert services["backend_url"] == "https://api.example.test"
    assert services["ui_url_override"] == {"replaces": "https://app.example.test", "backend_and_sign_in_from": "dev"}


def test_sign_in_is_seeded_on_the_overridden_origin_without_the_refresh_token(monkeypatch: pytest.MonkeyPatch) -> None:
    import jwt

    key = "an-unused-test-signing-key-of-32-bytes!"
    access = jwt.encode({"username": "user-1", "client_id": "client123", "exp": 9999999999}, key, algorithm="HS256")
    tokens = {"access_token": access, "id_token": "id.token.value", "refresh_token": "refresh-secret"}
    seen = {}

    def cached(path, login_command, min_validity):  # noqa: ANN001, ANN202
        seen["min_validity"] = min_validity
        return tokens

    monkeypatch.setattr(browser.local_auth, "cached_tokens", cached)
    state = browser.storage_state(DEV_STACK, "http://localhost:3002")
    (origin,) = state["origins"]  # type: ignore[misc]
    assert origin["origin"] == "http://localhost:3002"
    items = {i["name"]: i["value"] for i in origin["localStorage"]}
    prefix = "CognitoIdentityServiceProvider.client123"
    assert items[f"{prefix}.LastAuthUser"] == "user-1"
    assert items[f"{prefix}.user-1.idToken"] == "id.token.value"
    assert items[f"{prefix}.user-1.accessToken"] == access
    assert "refresh-secret" not in json.dumps(state)
    assert seen["min_validity"] >= 30 * 60
    assert browser.storage_state(DEV_STACK)["origins"][0]["origin"] == "https://app.example.test"  # type: ignore[index]
    text = report.render(
        {"attempt": "a", "environment": "dev", "ui_url": "http://localhost:3002", "ui_url_override_of": "https://app.example.test", "backend_url": "https://api", "started_at": "t", "fixtures": []}
    )
    assert "Terminal override:** http://localhost:3002 replaces https://app.example.test" in text


# --- Monte Carlo and tuning: created only with approval, once ------------------------------------------


def test_derived_fixtures_need_their_parent_and_are_never_plain_scripts() -> None:
    catalog = load_catalog()
    monte_carlo, tuning = catalog.get("monte-carlo"), catalog.get("tuning")
    assert monte_carlo.derive.kind == "monte_carlo" and monte_carlo.derive.parent == "backtest"  # type: ignore[union-attr]
    assert tuning.derive.kind == "parameter_search" and tuning.derive.parent == "backtest"  # type: ignore[union-attr]
    assert tuning.derive.search["budget"]["max_trials"] == 2  # type: ignore[index, union-attr]
    assert "tune_space(" in tuning.derive.script.source()  # type: ignore[union-attr]


def test_usage_delta_reports_meter_and_kind_movement() -> None:
    before = {"meters": [{"meter": "study_ai", "used": 55.0}], "breakdown": [{"kind": "monte_carlo", "used": 0}]}
    after = {"meters": [{"meter": "study_ai", "used": 57.5}], "breakdown": [{"kind": "monte_carlo", "used": 2.5}]}
    assert backend_module.usage_delta(before, after) == {"kind:monte_carlo": 2.5, "meter:study_ai": 2.5}


class PaidBackend(FakeBackend):
    def __init__(self, status: str = "completed"):
        super().__init__()
        self.status = status
        self.usage_reads = 0

    def usage(self):  # noqa: ANN201
        self.usage_reads += 1
        return {"read_at": str(self.usage_reads), "meters": [{"meter": "study_ai", "used": 55.0 + self.usage_reads}], "breakdown": []}

    def snapshot(self, run_id):  # noqa: ANN001, ANN201
        return {"study": {"data": {"assets": ["SEC_abc-Stocks"]}}}

    def start_monte_carlo(self, parent_id, execution_id, options):  # noqa: ANN001, ANN201
        self.calls.append(f"monte carlo {parent_id} {execution_id}")
        self.runs[execution_id] = {"id": execution_id, "status": self.status, "execution_type": "montecarlo", "definition_id": STUDY}

    def parameter_search(self, definition_id, body):  # noqa: ANN001, ANN201
        if body.get("dry_run"):
            self.calls.append("dry run")
            return {"trial_count": 2, "est_duration_secs": 90}
        self.calls.append(f"search {body['execution_id']}")
        self.runs[body["execution_id"]] = {"id": body["execution_id"], "status": self.status, "execution_type": "parameter_search", "definition_id": definition_id}
        return {"id": body["execution_id"], "trial_count": 2}

    def create_definition(self, name, description, source, assets):  # noqa: ANN001, ANN201
        self.calls.append(f"definition {assets}")
        return STUDY


def test_a_paid_run_is_made_once_with_meters_read_around_it(tmp_path: Path) -> None:
    catalog = load_catalog()
    state = backend_module.State(tmp_path / "state.json", "dev", "owner")
    paid = PaidBackend()
    run_id = backend_module.create_paid_fixture(paid, state, catalog.get("monte-carlo"), RUN, log=lambda _: None, settle=0)  # type: ignore[arg-type]
    assert paid.calls == [f"monte carlo {RUN} {run_id}"]
    entry = state.fixtures["monte-carlo"]
    assert entry["paid"] and entry["parent_run_id"] == RUN
    assert entry["usage_delta"]["meter:study_ai"] == 2.0  # Read before the request and a minute after it settled.
    assert backend_module.create_paid_fixture(paid, state, catalog.get("monte-carlo"), RUN, log=lambda _: None, settle=0) == run_id  # type: ignore[arg-type]
    assert paid.calls == [f"monte carlo {RUN} {run_id}"]
    search = backend_module.create_paid_fixture(paid, state, catalog.get("tuning"), RUN, log=lambda _: None, settle=0)  # type: ignore[arg-type]
    assert paid.calls[1:] == ["validate", "definition ['SEC_abc-Stocks']", "dry run", f"search {search}"]


def test_a_failed_paid_run_is_reported_not_retried(tmp_path: Path) -> None:
    catalog = load_catalog()
    state = backend_module.State(tmp_path / "state.json", "dev", "owner")
    failing_backend = PaidBackend(status="failed")
    with pytest.raises(RuntimeError, match="failed"):
        backend_module.create_paid_fixture(failing_backend, state, catalog.get("monte-carlo"), RUN, log=lambda _: None, settle=0)  # type: ignore[arg-type]
    with pytest.raises(RuntimeError, match="failed"):
        backend_module.create_paid_fixture(failing_backend, state, catalog.get("monte-carlo"), RUN, log=lambda _: None, settle=0)  # type: ignore[arg-type]
    assert len([c for c in failing_backend.calls if c.startswith("monte carlo")]) == 1


# --- failed AI text: one "unavailable" notice, no internal reasons ----------------------------------

MONTE_CARLO = Fixture(
    "monte-carlo",
    "x",
    expect={
        "absent_text": ["retired post-run output contract"],
        "notices": {"unavailable": 1},
        "sections_with_tables": ["Rows"],
    },
)
REASON = "This run was admitted under the retired post-run output contract. Its saved results remain readable."


def failed_text_run() -> Profile:
    run = copy.deepcopy(PROFILE)
    run.ai_text_unavailable = True
    run.ai_text_errors = [REASON]
    return run


UNAVAILABLE_TEXT = PDF_TEXT.replace("\x0cOVERVIEW", f"{checks.AI_TEXT_UNAVAILABLE_NOTICE}\n\x0cOVERVIEW")


def test_failed_ai_text_prints_one_unavailable_notice_and_no_internal_reason() -> None:
    results = {r.check: r for r in checks.evaluate(with_text(UNAVAILABLE_TEXT), MONTE_CARLO, FORMATS, failed_text_run())}
    assert {name: r.status for name, r in results.items() if r.status != "pass"} == {"format-markdown": "skip", "format-space": "skip"}
    assert results["no-internal-reasons"].detail == "None of 3 Backend reasons appear in the PDF"
    assert results["fixture-expectations"].detail == "1 unavailable notice(s); 'Rows': 2 tables on the study page, 2 printed under it"


def test_a_leaked_backend_reason_or_a_missing_or_doubled_notice_fails() -> None:
    leaked = failing(with_text(UNAVAILABLE_TEXT + REASON), failed_text_run(), MONTE_CARLO)
    assert "the PDF contains 'This run was admitted under the retired" in leaked["no-internal-reasons"]
    missing = failing(observation(), failed_text_run(), MONTE_CARLO)
    assert "expected one “AI summary not available for this run.”, the PDF has 0" in missing["ai-text-notices"]
    assert "0 'unavailable' notices printed, expected 1" in missing["fixture-expectations"]
    doubled = failing(with_text(UNAVAILABLE_TEXT + checks.AI_TEXT_UNAVAILABLE_NOTICE), failed_text_run(), MONTE_CARLO)
    assert "the PDF has 2" in doubled["ai-text-notices"]


def test_an_expected_section_without_its_tables_fails() -> None:
    text = UNAVAILABLE_TEXT.replace("All\nrows", "").replace("\nWide\n", "\n")
    detail = failing(with_text(text), failed_text_run(), MONTE_CARLO)["fixture-expectations"]
    assert "section 'Rows' prints none of its 2 tables" in detail


def test_the_monte_carlo_fixture_carries_its_expectations() -> None:
    expect = load_catalog().get("monte-carlo").expect
    assert expect["notices"] == {"unavailable": 1}
    assert "retired post-run output contract" in expect["absent_text"]
    assert expect["sections_with_tables"] == ["Method and statistical checks"]
    profile_json = json.loads(json.dumps(failed_text_run().to_json()))
    assert Profile.from_json(profile_json).ai_text_errors == [REASON]


# --- server-made exports (Platform's export routes) ---------------------------------------------------


class Clock:
    """Monotonic time that only moves when the poll sleeps."""

    def __init__(self) -> None:
        self.now = 100.0
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


class FakeExports:
    """Platform's routes with scripted answers; records every call in order."""

    def __init__(self, post: server_pdf.Answer, reads: list[server_pdf.Answer] | None = None, delete: int = 204):
        self.post, self.reads, self.delete_status = post, list(reads or []), delete
        self.calls: list[str] = []

    def create(self, run_id: str, paper: str = "a4", fmt: str = "pdf", theme: str = "light") -> server_pdf.Answer:
        self.calls.append(f"POST {paper}" if fmt == "pdf" and theme == "light" else f"POST {fmt} {theme}")
        return self.post

    def get(self, export_id: str) -> server_pdf.Answer:
        self.calls.append("GET")
        return self.reads.pop(0) if len(self.reads) > 1 else self.reads[0]

    def cancel(self, export_id: str) -> server_pdf.Answer:
        self.calls.append("DELETE")
        return server_pdf.Answer(self.delete_status)


def ok(body: dict) -> server_pdf.Answer:
    return server_pdf.Answer(200, body)


ACCEPTED = server_pdf.Answer(202, exported("queued"))
NOT_DEPLOYED = server_pdf.Answer(404, message="Not found")


def test_the_poll_reads_every_two_seconds_and_records_each_state_with_its_time() -> None:
    clock = Clock()
    reads = [ok(exported("queued")), server_pdf.Answer(500, message="The export's result could not be read"), ok(READY)]
    final, record = server_pdf.poll(FakeExports(ACCEPTED, reads).get, exported("queued"), began=clock(), clock=clock, sleep=clock.sleep)
    assert final["state"] == "ready" and clock.sleeps == [2.0, 2.0, 2.0]
    assert record["transitions"] == [{"state": "queued", "at_s": 0.0}, {"state": "ready", "at_s": 6.0}]
    assert record["polls"] == 3 and record["outcome"] == "final"
    assert record["errors"] == [{"status": 500, "message": "The export's result could not be read", "at_s": 4.0}]


def test_the_poll_stops_at_two_minutes_or_when_the_export_is_gone() -> None:
    clock = Clock()
    final, record = server_pdf.poll(FakeExports(ACCEPTED, [ok(exported("queued"))]).get, exported("queued"), began=clock(), clock=clock, sleep=clock.sleep)
    assert record["outcome"] == "timeout" and record["polls"] == 60 and record["elapsed_s"] == 120.0
    assert final["state"] == "queued"
    clock = Clock()
    _, gone = server_pdf.poll(FakeExports(ACCEPTED, [server_pdf.Answer(404, message="Export not found")]).get, exported("queued"), began=clock(), clock=clock, sleep=clock.sleep)
    assert gone["outcome"] == "gone" and gone["polls"] == 1


def fetched(data: bytes = PDF_BYTES, **info: object):  # noqa: ANN201
    def fetch(url: str) -> tuple[dict, bytes]:
        assert url == SIGNED
        return {"status": 200, "content_type": "application/pdf", "content_disposition": 'attachment; filename="x.pdf"', "bytes": len(data), **info}, data

    return fetch


def read_as(**facts: object):  # noqa: ANN201
    """`pdf_file_facts` as poppler would answer it, for a kept file."""

    def read(path: Path, picture: Path | None) -> dict:
        data = path.read_bytes()
        return {"pdf_header": data[:5] == b"%PDF-", "pages": 2, "media_box": [0, 0, 595.92, 842.88], "text": PDF_TEXT, **facts}

    return read


def made(tmp_path: Path, exports: FakeExports, fetch=None, facts: dict | None = None, **options: str) -> dict:  # noqa: ANN001
    clock = Clock()
    return server_pdf.export_run(
        exports, RUN, tmp_path, clock=clock, sleep=clock.sleep, fetch=fetch or fetched(), pdf_facts=read_as(**(facts or {})), **options
    )


def server_obs(server: dict, **more: object) -> dict:
    obs = observation()
    obs["server_pdf"] = server
    obs.update(more)
    return obs


def server_results(obs: dict, run: Profile | None = PROFILE) -> dict[str, checks.Result]:
    return {r.check: r for r in checks.evaluate(obs, FIXTURE, FORMATS, run) if r.check.startswith("pdf-server")}


def test_a_ready_server_pdf_is_downloaded_read_and_kept_without_its_signed_address(tmp_path: Path) -> None:
    exports = FakeExports(ACCEPTED, [ok(exported("queued")), ok(READY)])
    server = made(tmp_path, exports)
    assert exports.calls == ["POST a4", "GET", "GET"]
    assert (tmp_path / "server-export-a4.pdf").read_bytes() == PDF_BYTES
    assert server["download"]["pages"] == 2 and server["download"]["pdf_header"] is True
    assert server["download"]["path"] == "server-export-a4.pdf" and server["download"]["text"] == PDF_TEXT
    assert server["export"]["download_url"] == server_pdf.REDACTED
    assert "X-Amz-Signature" not in json.dumps(server) and "secret" not in json.dumps(server)
    result = server_results(server_obs(server))["pdf-server"]
    assert result.status == "pass", result.detail
    assert result.detail.startswith("queued 0.0s → ready 4.0s (2 polls); 2 pages") and repr(FILE_NAME) in result.detail


@pytest.mark.parametrize(
    ("post", "detail"),
    [
        (NOT_DEPLOYED, "server export not deployed (POST 404 'Not found')"),
        (server_pdf.Answer(404), "server export not deployed (POST 404)"),  # A load balancer's page.
        (server_pdf.Answer(503, message="Exports are not available"), "unavailable (POST 503 'Exports are not available')"),
        (server_pdf.Answer(429, message="You've made 20 exports this hour. Try again later.", retry_after="60"), "hourly export limit reached"),
    ],
)
def test_a_service_that_isnt_live_is_a_skip_not_a_failure(tmp_path: Path, post: server_pdf.Answer, detail: str) -> None:
    exports = FakeExports(post)
    obs = server_obs(made(tmp_path, exports))
    obs["server_pdf_cancel"] = server_pdf.cancel_probe(exports, RUN)
    results = {r.check: r for r in checks.evaluate(obs, FIXTURE, FORMATS, PROFILE)}
    assert results["pdf-server"].status == "skip" and results["pdf-server"].detail.startswith(detail)
    assert results["pdf-server-cancel"].status == "skip" and results["pdf-server-cancel"].detail.startswith(detail)
    assert results["pdf-matches-dashboard"].status == "skip" and results["pdf-matches-dashboard"].detail == "No server PDF"
    assert "export-themes" not in results
    assert exports.calls == ["POST a4", "POST a4"]  # Nothing more is asked of a refused export.
    assert checks.outcome(results.values()) == "pass"


def test_platform_not_finding_the_owners_run_or_an_unexpected_answer_fails(tmp_path: Path) -> None:
    assert server_results(server_obs(made(tmp_path, FakeExports(server_pdf.Answer(404, message="Run not found")))))["pdf-server"].status == "fail"
    assert server_results(server_obs(made(tmp_path, FakeExports(server_pdf.Answer(409, message="The run hasn't completed")))))["pdf-server"].status == "fail"
    # A run Platform can't give a read pass (one that predates saved study outputs) has no way to a
    # PDF: a known limitation (ENG-3314), so a skip that names it.
    refused = server_results(server_obs(made(tmp_path, FakeExports(server_pdf.Answer(422, message="This run can't be exported on the server")))))
    assert refused["pdf-server"].status == "skip" and "known limitation, ENG-3314" in refused["pdf-server"].detail


def test_a_slow_failed_or_wrong_server_pdf_fails(tmp_path: Path) -> None:
    exports = FakeExports(ACCEPTED, [ok(exported("queued"))])
    slow = made(tmp_path, exports)
    assert exports.calls[-1] == "DELETE" and slow["cancelled_after_timeout"] == {"status": 204}
    assert "Not final within 120s" in server_results(server_obs(slow))["pdf-server"].detail
    failure = {"reason": "render_failed", "message": "The export couldn’t be made. Try again."}
    failed = made(tmp_path, FakeExports(ACCEPTED, [ok(exported("failed", failure=failure))]))
    assert "Ended failed 'render_failed'" in server_results(server_obs(failed))["pdf-server"].detail
    named = made(tmp_path, FakeExports(ACCEPTED, [ok({**READY, "file_name": "Election returns.pdf"})]))
    assert f"expected {FILE_NAME!r}" in server_results(server_obs(named))["pdf-server"].detail
    html = made(tmp_path, FakeExports(ACCEPTED, [ok(READY)]), fetch=fetched(b"<html>"))
    assert "not a PDF" in server_results(server_obs(html))["pdf-server"].detail
    huge = made(tmp_path, FakeExports(ACCEPTED, [ok(READY)]), fetch=fetched(over_limit=True))
    assert "50 MB or more" in server_results(server_obs(huge))["pdf-server"].detail
    inline = made(tmp_path, FakeExports(ACCEPTED, [ok(READY)]), fetch=fetched(content_disposition="inline"))
    assert "expected an attachment" in server_results(server_obs(inline))["pdf-server"].detail
    letter = made(tmp_path, FakeExports(ACCEPTED, [ok(READY)]), facts={"media_box": [0, 0, 612, 792]})
    assert "its page is [0, 0, 612, 792], not a4" in server_results(server_obs(letter))["pdf-server"].detail


def test_a_run_without_a_dashboard_is_refused_or_fails_cleanly(tmp_path: Path) -> None:
    empty = run_profile(RUN, categories=[])

    def judged(exports: FakeExports) -> checks.Result:
        obs = {"run_id": RUN, "study_id": STUDY, "menu": {"found": False, "kind": "placeholder"}, "server_pdf": made(tmp_path, exports)}
        found = {r.check: r for r in checks.evaluate(obs, NO_DASHBOARD, FORMATS, empty)}
        assert "pdf-matches-dashboard" not in found and "no-internal-reasons" not in found
        return found["pdf-server"]

    assert judged(FakeExports(server_pdf.Answer(422, message="This run can't be exported on the server"))).status == "pass"
    no_dashboard = exported("failed", failure={"reason": "no_dashboard", "message": "x"})
    assert judged(FakeExports(ACCEPTED, [ok(no_dashboard)])).status == "pass"
    printed = judged(FakeExports(ACCEPTED, [ok(READY)]))
    assert printed.status == "fail" and "ended ready" in printed.detail
    assert judged(FakeExports(NOT_DEPLOYED)).status == "skip"


def test_a_queued_export_is_cancelled_with_no_read_before_the_delete() -> None:
    exports = FakeExports(ACCEPTED, [ok(exported("cancelled"))])
    probe = server_pdf.cancel_probe(exports, RUN)
    assert exports.calls == ["POST a4", "DELETE", "GET"]
    obs = observation() | {"server_pdf_cancel": probe}
    assert server_results(obs)["pdf-server-cancel"].status == "pass"
    stuck = server_pdf.cancel_probe(FakeExports(ACCEPTED, [ok(READY)]), RUN)
    assert "expected 'cancelled'" in server_results(observation() | {"server_pdf_cancel": stuck})["pdf-server-cancel"].detail
    refused = server_pdf.cancel_probe(FakeExports(ACCEPTED, [ok(exported("cancelled"))], delete=500), RUN)
    assert "DELETE answered 500" in server_results(observation() | {"server_pdf_cancel": refused})["pdf-server-cancel"].detail


def test_another_owners_read_is_skipped_without_a_second_identity() -> None:
    alone = server_results(observation() | {"server_pdf_other_owner": server_pdf.other_owner_probe(None, EXPORT_ID)})
    assert alone["pdf-server-other-owner"].status == "skip" and "one owner" in alone["pdf-server-other-owner"].detail
    for status, outcome in ((404, "pass"), (200, "fail")):
        other = FakeExports(ACCEPTED, [server_pdf.Answer(status)])
        probe = server_pdf.other_owner_probe(other, EXPORT_ID)  # type: ignore[arg-type]
        assert server_results(observation() | {"server_pdf_other_owner": probe})["pdf-server-other-owner"].status == outcome


PREPARING = [{"text": checks.PREPARING_TOAST, "at_ms": 40}]
REFUSED = [*PREPARING, {"text": checks.EXPORT_FAILED, "at_ms": 300}]
PRINT_TAB = {"path": f"/print/studies/{STUDY}", "run": RUN}
LETTER = [0, 0, 612.0, 792.0]
DOWNLOADED = {"suggested_filename": FILE_NAME, "bytes": 900, "pdf_header": True, "pages": 3, "media_box": LETTER, "at_s": 9.1}


@pytest.mark.parametrize(
    ("ui", "status", "detail"),
    [
        ({"build": "print-link", "popup": PRINT_TAB, "toasts": []}, "skip", "server export not deployed: this Terminal build has no server PDF"),
        ({"build": "print-link", "popup": {"path": "/studies/x", "run": None}, "toasts": []}, "fail", "not the run's print layout"),
        ({"build": "server", "post_status": 404, "post_message": "Not found", "toasts": REFUSED}, "skip", "server export not deployed (POST 404 'Not found'): “Preparing your PDF…”, then “The export couldn’t be made. Try again.”"),
        ({"build": "server", "post_status": 503, "toasts": REFUSED}, "skip", "unavailable (POST 503)"),
        ({"build": "server", "post_status": 429, "toasts": PREPARING}, "skip", "hourly export limit reached"),
        ({"build": "server", "post_status": 422, "post_message": "This run can't be exported on the server", "toasts": REFUSED}, "skip", "(known limitation, ENG-3314) (POST 422 \"This run can't be exported on the server\"): the reader is told"),
        ({"build": "server", "post_status": 400, "toasts": REFUSED}, "fail", "POST 400, expected 202"),
        ({"build": "server", "post_status": 404, "toasts": PREPARING}, "fail", "the reader wasn't told “The export couldn’t be made. Try again.”"),
        ({"build": "server", "post_status": 404, "toasts": []}, "fail", "no “Preparing your PDF…” toast"),
        ({"build": "server", "post_status": 202, "paper": "letter", "theme": "dark", "toasts": PREPARING, "waited_s": 130, "download": DOWNLOADED}, "pass", f"then {FILE_NAME!r} downloaded (900 bytes, 3 letter pages in dark)"),
        ({"build": "server", "post_status": 202, "paper": "a4", "theme": "dark", "toasts": PREPARING, "download": DOWNLOADED}, "fail", "the reader asked for a4, but its page is"),
        ({"build": "server", "post_status": 202, "toasts": PREPARING, "waited_s": 130}, "fail", "no download within 130s"),
        ({"build": "server", "post_status": 202, "toasts": PREPARING, "download": {"suggested_filename": "x.pdf", "pdf_header": False}}, "fail", "is not a PDF"),
        ({"build": "server", "post_status": 202, "toasts": PREPARING, "download": {"suggested_filename": "x.pdf", "failure": "canceled"}}, "fail", "failed: canceled"),
        ({"error": "The study page showed no Export menu within 120s"}, "fail", "no Export menu"),
    ],
)
def test_export_pdf_in_the_terminal_downloads_or_falls_back_to_the_print_tab(ui: dict, status: str, detail: str) -> None:
    obs = observation() | {"server_pdf_ui": {"run_id": RUN, "study_id": STUDY, **ui}}
    result = server_results(obs)["pdf-server-ui"]
    assert result.status == status and detail in result.detail, result.detail


def test_a_server_pdf_menu_item_is_an_action_not_a_print_link() -> None:
    obs = observation()
    obs["menu"]["items"][0] = {"label": "PDF", "description": checks.PDF_DESCRIPTION, "href": None, "target": None, "rel": None}
    menu = next(r for r in checks.evaluate(obs, FIXTURE, FORMATS, PROFILE) if r.check == "export-menu")
    assert menu.status == "pass" and "made on the server" in menu.detail


def test_an_observation_without_server_exports_judges_only_the_study_page() -> None:
    obs = observation()
    del obs["server_pdf"]
    assert {r.check for r in checks.evaluate(obs, FIXTURE, FORMATS, PROFILE)} == {
        "export-menu", "format-pdf", "format-markdown", "format-space", "no-assistant-runs",
    }


def test_the_expected_file_name_is_platforms_cleaned_title_and_utc_run_date() -> None:
    assert checks.file_title(' Q3/Q4: "CPI" <impact>?. ') == "Q3 Q4 CPI impact"
    assert checks.file_title("...") == "Study" and len(checks.file_title("x" * 300)) == 120
    assert checks.file_title("a‮b\u0007c") == "a b c"
    assert checks.expected_file_name(PROFILE) == FILE_NAME


def test_route_errors_keep_platforms_message_and_never_the_address() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            return httpx.Response(404, json={"error": "DataNotFound", "message": "Not found", "timestamp": "t"})
        raise httpx.ConnectError(f"cannot reach {SIGNED}", request=request)

    with httpx.Client(base_url="https://api.example.test", transport=httpx.MockTransport(handler)) as client:
        exports = server_pdf.Exports(client.request)
        assert exports.create(RUN).record() == {"status": 404, "message": "Not found"}
        assert exports.get(EXPORT_ID).record() == {"status": 0, "error": "ConnectError"}
    assert server_pdf.withhold_urls(f"Timeout waiting for {SIGNED}") == "Timeout waiting for [URL withheld]"


def test_the_file_is_downloaded_without_the_bearer_and_never_past_50_mb() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, content=PDF_BYTES, headers={"content-disposition": "attachment"})

    info, data = server_pdf.download(SIGNED, transport=httpx.MockTransport(handler))
    assert data == PDF_BYTES and info["status"] == 200 and "authorization" not in seen[0].headers
    info, data = server_pdf.download(SIGNED, limit=10, transport=httpx.MockTransport(handler))
    assert info["over_limit"] is True


def test_the_report_lists_server_pdf_results_and_the_cost_stays_honest() -> None:
    posts = [{"fixture": "a", "via": "api", "status": 404}, {"fixture": "b", "via": "api", "status": 404}, {"fixture": "a", "via": "api (cancel)", "status": 202}]
    statement = server_pdf.cost_statement(posts)
    assert "asked Platform for 3 exports (1× 202, 2× 404); 1 were made" in statement
    assert "makes no model call and creates no run" in statement and server_pdf.cost_statement([]) == ""
    assert "(1× no answer)" in server_pdf.cost_statement([{"fixture": "a", "via": "api", "status": 0}])
    obs = server_obs({"paper": "a4", "post": {"status": 404, "message": "Not found"}})
    results = [r.to_json() for r in checks.evaluate(obs, FIXTURE, FORMATS, PROFILE)]
    text = report.render(
        {
            "attempt": "a", "environment": "dev", "ui_url": "https://app", "backend_url": "https://api", "started_at": "t",
            "fixtures": [{"id": "long-table", "shape": "x", "run_id": RUN, "origin": "reused", "outcome": "pass", "results": results}],
            "cost": {"statement": "This attempt created no run." + statement},
        }
    )
    assert "| pdf-server | skip |" in text and "| pdf-matches-dashboard | skip |" in text
    assert "| long-table | pdf-server | skip | server export not deployed (POST 404 'Not found') |" in text
    assert "creates no run." in text


def test_each_server_pdf_is_in_the_theme_it_was_asked_for() -> None:
    obs = observation()
    obs["server_pdf_ui"] = {"run_id": RUN, "study_id": STUDY, "build": "server", "post_status": 202, "paper": "letter", "theme": "dark",
                            "toasts": PREPARING, "download": DOWNLOADED | {"page1_corner": {"corner_rgb": [18, 18, 18]}}}
    result = next(r for r in checks.evaluate(obs, FIXTURE, FORMATS, PROFILE) if r.check == "export-themes")
    assert result.status == "pass"
    assert result.detail == "light (API, a4): page 1's margin rgb(255, 255, 255); dark (Terminal, letter): page 1's margin rgb(18, 18, 18)"
    obs["server_pdf_ui"]["download"]["page1_corner"]["corner_rgb"] = [245, 246, 248]
    assert failing(obs)["export-themes"] == "Not in the theme asked for: dark (Terminal, letter): page 1's margin rgb(245, 246, 248)"
    dark_api = observation()
    dark_api["server_pdf"] = server_made(pdf_read(corner=(255, 255, 255)), theme="dark")
    assert "dark (API, a4)" in failing(dark_api)["export-themes"]
    no_poppler = observation()
    no_poppler["server_pdf"]["download"]["page1_corner"] = None
    assert statuses(no_poppler)["export-themes"] == "skip"


# --- ENG-3313: Markdown and HTML made on the server, and reading a PDF -------------------------------

import io  # noqa: E402
import shutil  # noqa: E402
import zipfile  # noqa: E402

from tools.export_e2e import pdf as pdf_module  # noqa: E402


def markdown_zip(table_rows: int = 250, unsafe: bool = False, order: tuple[str, ...] = ("Close", "Returns"), link: bool = True) -> bytes:
    """A Markdown export as Platform writes it (markdown.ts): the cover, then each section with
    its titled blocks, every table row and a PNG per chart."""
    charts = {
        "Close": "#### Close\n\n![Close](charts/01-close.png)\n\n**Key:** Strategy, Benchmark (dashed line)\n\n",
        "Returns": "#### Returns · US\n\n![Returns · US](charts/02-returns-us.png)\n\n#### Returns · EU\n\n![Returns · EU](charts/03-returns-eu.png)\n\n",
    }
    rows = "\n".join(f"| {i} | {i},000 |" for i in range(table_rows))
    wide = "\n".join("| " + " | ".join(f"r{i}c{c}" for c in range(24)) + " |" for i in range(6))
    report = (
        "# Election returns\n\n**Question:** How did returns differ?\n\n**Period:** 2 Jan 2024 – 28 Mar 2024\n\n"
        "*Exported from Epoch on 1 Dec 2026.*\n\n## Overview\n\n"
        + "".join(charts[name] for name in order)
        + "#### Headline\n\n- **A:** 1\n- **B:** 2\n\n#### Sources\n\n"
        + (f"- Prices rose \\_sharply\\_ [\\[reuters.com\\]]({REUTERS})\n\n" if link else "- Prices rose\n\n")
        + ("[bad](javascript:alert)\n\n" if unsafe else "")
        + f"## Rows\n\n#### All rows\n\n| A | B |\n| :- | -: |\n{rows}\n\n"
        + "#### Wide\n\n| " + " | ".join(f"C{c}" for c in range(1, 25)) + " |\n|" + " :- |" * 24 + f"\n{wide}\n"
    )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("report.md", report)
        for name in ("01-close", "02-returns-us", "03-returns-eu"):
            archive.writestr(f"charts/{name}.png", b"\x89PNG")
    return buffer.getvalue()


def html_file(theme: str = "light", rows: int = 250, extra: str = "", charts: int = 3) -> bytes:
    """An HTML export as Platform writes it (html.ts)."""
    image = '<figure><img src="data:image/png;base64,AA" alt="x"></figure>'
    titles = ["Close", "Returns · US", "Returns · EU"]
    cards = "".join(f'<div class="card"><h4>{t}</h4>{image if n < charts else "<p>This chart has no image.</p>"}</div>' for n, t in enumerate(titles))
    body = "".join(f"<tr><td>{i}</td><td>{i},000</td></tr>" for i in range(rows))
    wide = "".join("<tr>" + "<td>x</td>" * 24 + "</tr>" for _ in range(6))
    return (
        f'<!doctype html><html lang="en" data-theme="{theme}"><head><style>body{{color:red}}</style></head><body>'
        '<header class="cover"><p class="exported">Exported from Epoch on 1 Dec 2026.</p><h1>Election returns</h1></header>'
        f'<section class="group"><h2>Overview</h2>{cards}<div class="card"><h4>Headline</h4><dl class="metrics"></dl></div>'
        f'<div class="prose"><ul class="briefing marker-dot"><li>x<br><span class="sources"><a href="{REUTERS}" target="_blank" rel="noopener noreferrer">reuters.com</a></span></li></ul></div></section>'
        f'<section class="group"><h2>Rows</h2><div class="card"><h4>All rows</h4><table><thead><tr><th>A</th><th>B</th></tr></thead><tbody>{body}</tbody></table></div>'
        f'<div class="card"><h4>Wide</h4><table><thead><tr>{"<th>c</th>" * 24}</tr></thead><tbody>{wide}</tbody></table></div>{extra}</section></body></html>'
    ).encode()


IMAGE_STATS = [{"index": i, "decoded": True, "natural_width": 1440, "natural_height": 880, "distinct_colors": 80, "non_background": 0.2} for i in range(3)]


def files_obs(tmp_path: Path, markdown: bytes, html: bytes, theme: str = "light") -> dict:
    obs = observation()
    obs["server_exports"] = {
        "markdown": made(tmp_path, FakeExports(ACCEPTED, [ok(READY)]), fetch=fetched(markdown), fmt="markdown"),
        "html": made(tmp_path, FakeExports(ACCEPTED, [ok(READY)]), fetch=fetched(html), fmt="html", theme=theme),
    }
    for fmt in ("markdown", "html"):
        obs["server_exports"][fmt]["download"]["image_stats"] = copy.deepcopy(IMAGE_STATS)
    return obs


def file_results(obs: dict, run: Profile | None = PROFILE) -> dict[str, checks.Result]:
    names = ("markdown-server", "html-server", "chart-images")
    return {r.check: r for r in checks.evaluate(obs, FIXTURE, FORMATS, run) if r.check in names}


def test_markdown_and_html_made_on_the_server_are_the_dashboard_with_every_row(tmp_path: Path) -> None:
    results = file_results(files_obs(tmp_path, markdown_zip(), html_file()))
    assert {name: r.status for name, r in results.items()} == {"markdown-server": "pass", "html-server": "pass", "chart-images": "pass"}, results
    assert (tmp_path / "server-export.zip").exists() and (tmp_path / "server-export.html").exists()
    assert results["markdown-server"].detail == "2 sections, 256 table rows, 3 chart files, 1 keys, 1 links, in the dashboard's order"
    assert results["html-server"].detail.startswith("light, 2 sections, 256 table rows, 3 images, 1 links (noopener)")
    assert results["chart-images"].detail == "Chart images decoded, not blank and sharp: 3 in the Markdown, 3 in the HTML"


def test_the_markdown_reader_keeps_titles_rows_and_cover_as_written() -> None:
    facts = server_pdf.markdown_facts(markdown_zip())
    assert facts["title"] == "Election returns" and facts["sections"] == ["Overview", "Rows"]
    assert [b["title"] for b in facts["blocks"]] == ["Close", "Returns · US", "Returns · EU", "Headline", "Sources", "All rows", "Wide"]
    assert [b.get("table_rows") for b in facts["blocks"]][-2:] == [250, 6]
    assert facts["cover"][0] == "**Question:** How did returns differ?" and facts["links"] == [REUTERS]
    assert "Prices rose _sharply_" not in facts["text"]  # The file as written; titles are unescaped.


def test_lost_rows_charts_order_or_active_content_fail(tmp_path: Path) -> None:
    obs = files_obs(
        tmp_path,
        markdown_zip(table_rows=200, unsafe=True, order=("Returns", "Close"), link=False),
        html_file(theme="dark", rows=200, charts=2, extra='<script>x</script><img src="https://evil.example/x.png"><a href="http://x.example/">x</a>'),
    )
    results = file_results(obs)
    markdown, html = results["markdown-server"].detail, results["html-server"].detail
    assert "'All rows' has 200 rows, Backend's has 250" in markdown and "javascript: link" in markdown
    assert "charts or tables not in the dashboard's order: ['Returns · US', 'Returns · EU']" in markdown
    assert "1 of the study page's links aren't links, e.g. https://www.reuters.com/markets/x" in markdown
    assert "shown 'dark', asked for 'light'" in html and "'All rows' has 200 rows" in html
    assert "2 chart images, the study page draws 3 charts" in html
    assert "1 scripts" in html and "1 external loads" in html and "without an http(s) address or noopener" in html


def test_file_notices_follow_backends_record(tmp_path: Path) -> None:
    skipped = copy.deepcopy(PROFILE)
    skipped.ai_text_skipped = True
    results = file_results(files_obs(tmp_path, markdown_zip(), html_file()), run=skipped)
    assert "Backend skipped AI text for the usage limit, but the Markdown has no notice" in results["markdown-server"].detail
    assert "but the HTML has no notice" in results["html-server"].detail


def test_blank_soft_or_unsampled_chart_images_fail(tmp_path: Path) -> None:
    obs = files_obs(tmp_path, markdown_zip(), html_file())
    stats = obs["server_exports"]["markdown"]["download"]["image_stats"]
    stats[0] |= {"distinct_colors": 1, "non_background": 0.0}
    stats[1] |= {"natural_width": 720}
    stats[2] = {"index": 2, "decoded": False, "error": "EncodingError"}
    obs["server_exports"]["html"]["download"]["image_stats"] = {"error": "TimeoutError: page closed"}
    detail = file_results(obs)["chart-images"].detail
    assert "Markdown image 1 is blank (1 colours)" in detail and "Markdown image 2 is 720 px wide, under 1200" in detail
    assert "Markdown image 3 did not decode (EncodingError)" in detail
    assert "the HTML images couldn't be sampled: TimeoutError: page closed" in detail


def test_kept_files_give_their_chart_images_as_data_urls(tmp_path: Path) -> None:
    (tmp_path / "m.zip").write_bytes(markdown_zip())
    (tmp_path / "h.html").write_bytes(html_file())
    assert server_pdf.chart_images("markdown", tmp_path / "m.zip") == ["data:image/png;base64,iVBORw=="] * 3
    assert server_pdf.chart_images("html", tmp_path / "h.html") == ["data:image/png;base64,AA"] * 3
    assert server_pdf.export_file_name("html", "a4", "dark") == "server-export-dark.html"
    assert server_pdf.export_file_name("pdf", "letter", "light") == "server-export-letter.pdf"


def test_a_refused_run_skips_its_markdown_and_html_as_the_known_limitation(tmp_path: Path) -> None:
    refused = server_pdf.Answer(422, message="This run can't be exported on the server")
    obs = observation()
    obs["server_exports"] = {fmt: made(tmp_path, FakeExports(refused), fmt=fmt) for fmt in ("markdown", "html")}
    results = file_results(obs)
    assert results["markdown-server"].status == "skip" and "ENG-3314" in results["markdown-server"].detail
    assert results["html-server"].status == "skip" and results["chart-images"].status == "skip"


def test_formats_not_asked_for_are_skipped() -> None:
    results = {r.check: r for r in checks.evaluate({**observation(), "server_exports": {}}, FIXTURE, FORMATS, PROFILE)}
    assert results["markdown-server"].status == "skip" and "--server-formats" in results["markdown-server"].detail
    assert results["chart-images"].status == "skip"


def test_a_pdf_page_is_sampled_at_its_margin_and_an_image_by_its_colours() -> None:
    facts = pdf_module.ppm_facts(b"P6\n2 2\n255\n" + bytes([17, 19, 24] * 4))
    assert facts == {"corner_rgb": [17, 19, 24], "mean_brightness": 20.0, "size": [2, 2]}
    assert pdf_module.ppm_facts(b"not an image") is None
    blank = pdf_module.image_colours(b"P6\n2 2\n255\n" + bytes([0, 0, 0] * 4))
    assert blank == {"size": [2, 2], "distinct_colors": 1, "non_background": 0.0}
    drawn = pdf_module.image_colours(b"P5\n2 2\n255\n" + bytes([0, 0, 128, 255]))
    assert drawn == {"size": [2, 2], "distinct_colors": 3, "non_background": 0.5}
    pdf = b"%PDF-1.4 /Type /Pages /Count 2 /Type /Page /MediaBox [0 0 612 792] /Type/Page /URI (https://x.example/a)"
    assert pdf_module.pdf_pages(pdf) == 2 and pdf_module.pdf_media_box(pdf) == [0.0, 0.0, 612.0, 792.0]
    assert pdf_module.pdf_uris(pdf) == ["https://x.example/a"]


def tiny_pdf(lines: list[tuple[float, float, str]]) -> bytes:
    """A one-page A4 PDF with Helvetica text at the given points."""
    content = "".join(f"BT /F1 12 Tf {x} {y} Td ({text}) Tj ET\n" for x, y, text in lines).encode()
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595.92 842.88] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n" % len(content) + content + b"endstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out, offsets = bytearray(b"%PDF-1.4\n"), []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % number + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    out += b"".join(b"%010d 00000 n \n" % at for at in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, xref)
    return bytes(out)


@pytest.mark.skipif(not (shutil.which("pdftotext") and shutil.which("pdftoppm") and shutil.which("pdfimages")), reason="poppler is not installed")
def test_poppler_reads_a_pdfs_text_paper_colour_and_words_past_its_margins(tmp_path: Path) -> None:
    path = tmp_path / "page.pdf"
    path.write_bytes(tiny_pdf([(60, 780, "Election returns"), (520, 700, "Overflowing")]))
    facts = pdf_module.pdf_file_facts(path, tmp_path / "page-1.png")
    assert facts["pdf_header"] is True and facts["pages"] == 1 and facts["media_box"] == [0.0, 0.0, 595.92, 842.88]
    assert "Election returns" in str(facts["text"]) and facts["images"] == []
    assert facts["page1_corner"]["corner_rgb"] == [255, 255, 255]  # type: ignore[index]
    assert facts["margins"]["outside"] == 1 and facts["margins"]["examples"][0]["word"] == "Overflowing"  # type: ignore[index]
    assert facts["page1"] == "page-1.png" and (tmp_path / "page-1.png").exists()
