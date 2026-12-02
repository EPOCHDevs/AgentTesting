"""Judges one recorded observation of a study's export. Pure: JSON in, results out.

Since ENG-3029 the Terminal's print page opens only with an export's read pass, which Platform
makes for its own renderer, so the suite judges what Platform makes: its PDF (read with poppler),
Markdown and HTML. Each is compared with the study page's dashboard as drawn (ENG-3313: the PDF is
that dashboard, drawn by its own components) and with Backend's record of the run (the profile:
its tables' rows and columns, its charts' kinds, whether its AI text was skipped or failed).
The expected texts are the Terminal's own (EpochClientPortal StudyExportMenu, StudyPrintPage,
PrintCover, exportPresentation.ts and StudyPage/lib/export.ts). Platform's renderer runs in UTC,
so dates are formatted in UTC here too.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime

from .catalog import Fixture, Format, Profile

MENU_LABEL = "Export this result"
MENU_NOTE = "A file is a copy: it can’t be updated. To keep people up to date, share the conversation."
PDF_DESCRIPTION = "The dashboard as pages, ready to print"
PRINT_ROW_LIMIT = 200
# Up to this many columns a table prints whole; a wider one prints in column parts.
PRINT_COLUMN_LIMIT = 8
LIMIT_LINE = re.compile(r"Showing 200 of (\d+) rows\. The Markdown export has every row\.")
COLUMNS_LABEL = re.compile(r"Columns (\d+)–(\d+) of (\d+)")
USAGE_LIMIT_NOTICE = "AI summary not generated: usage limit reached"
AI_TEXT_UNAVAILABLE_NOTICE = "AI summary not available for this run."
# Each notice's text, by its reason. "unavailable" is one notice for the run, under the cover.
NOTICE_TEXT = {"usage_limit": USAGE_LIMIT_NOTICE, "unavailable": AI_TEXT_UNAVAILABLE_NOTICE}
GRAPH_MESSAGE = "Relationship graphs aren’t included in exports yet."
# What only a screen can use: none of it prints (ExportPresentationContext).
SCREEN_ONLY = ("Show more", "Show less", "Retry chart", "Try again")
LEGEND_FOLD = re.compile(r"\+\d+ more\b")
# A chart image is blank when it is (almost) one colour; at least this wide, it is a chart.
MIN_NON_BACKGROUND = 0.002
MIN_DISTINCT_COLOURS = 3
CHART_MIN_WIDTH = 300
# The export draws each chart at 720 px wide at twice its pixels; less would print soft.
MIN_IMAGE_WIDTH = 1200
# Tables whose rows Backend reads from Arrow; Cards and Summary grids print as metrics.
METRIC_FLAVORS = ("Cards", "Summary")
# PDF page sizes in points, as Chrome writes them.
PAPER_POINTS = {"A4": (595.92, 842.88), "Letter": (612.0, 792.0)}
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
# A page reads as light or dark by the brightness (0–255) of page 1's margin: the dashboard's
# light workspace is #f5f6f8, its dark one #111318.
LIGHT_ABOVE, DARK_BELOW = 160, 80

# Server-made exports (EpochPlatform docs/contracts/exports.md; the Terminal's pdfExport).
PREPARING_TOAST = "Preparing your PDF…"
# What the Terminal says for any refused or failed export: since EpochClientPortal 2557114
# (24 November 2026) it no longer prints in the browser instead.
EXPORT_FAILED = "The export couldn’t be made. Try again."
# Platform refuses (422) a run it can't give a read pass, such as one that predates saved study
# outputs, and the Terminal can no longer print it another way. Accepted for now: ENG-3314.
REFUSED_RUN = "Platform can't export this run, for example one from before saved study outputs (known limitation, ENG-3314)"
NOT_DEPLOYED = "server export not deployed"
UNAVAILABLE = "unavailable"
LIMIT_REACHED = "hourly export limit reached"
# Platform's own 404 for a run that doesn't exist or isn't the caller's. Any other 404 to POST is a
# route that isn't there yet (Platform's "Not found", or a load balancer's), as the Terminal reads it.
RUN_NOT_FOUND = "Run not found"
SERVER_MAX_BYTES = 50 * 1024 * 1024
SERVER_TIMEOUT_S = 120
# Platform's exportFileName: the title cleaned for every file system, at most 120 characters.
FILE_NAME_CONTROLS = re.compile("[\u0000-\u001f\u007f-\u009f؜​-‏ -‮⁠-⁯﻿]")

PASS, FAIL, SKIP = "pass", "fail", "skip"


@dataclass
class Result:
    check: str
    status: str
    detail: str
    notes: list[str] = field(default_factory=list)

    def to_json(self) -> dict[str, object]:
        value: dict[str, object] = {"check": self.check, "status": self.status, "detail": self.detail}
        if self.notes:
            value["notes"] = self.notes
        return value


def day(value: date | datetime) -> str:
    """dayjs "D MMM YYYY"."""
    return f"{value.day} {MONTHS[value.month - 1]} {value.year}"


def parse_instant(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(UTC)


def format_period(period: Mapping[str, str] | None) -> str | None:
    """The Terminal's `formatPeriod` of an API period ("2 Jan 2024 – 28 Mar 2024")."""
    if not period or not period.get("start") or not period.get("end"):
        return None
    start, end = (date.fromisoformat(period[k][:10]) for k in ("start", "end"))
    return f"{day(start)} – {day(end)}"


def norm(value: object) -> object:
    """Text as a page shows it: whitespace collapsed and trimmed."""
    return " ".join(value.split()) if isinstance(value, str) else value


def flat(text: object) -> str:
    """Text as compared: compatibility forms folded (a PDF's ligatures), line and page breaks as
    spaces, case ignored (headings print in capitals)."""
    return " ".join(unicodedata.normalize("NFKC", str(text or "")).split()).casefold()


def missing_in_order(text: object, labels: Sequence[object]) -> list[object]:
    """The labels not found in the text one after another."""
    within, at, missing = flat(text), 0, []
    for label in labels:
        key = flat(label)
        where = within.find(key, at)
        if where < 0:
            missing.append(label)
        else:
            at = where + len(key)
    return missing


def missing_from(wanted: Sequence[object], within: Sequence[object]) -> list[object]:
    """The items of `wanted` not found in `within` in the same order, compared as `flat` text."""
    keys = [flat(item) for item in within]
    missing, at = [], 0
    for item in wanted:
        try:
            at = keys.index(flat(item), at) + 1
        except ValueError:
            missing.append(item)
    return missing


def printed_column_parts(count: int) -> list[str]:
    """The labels of a table's column parts (exportPresentation `printedColumnParts`): none up to 8
    columns; past that the fewest parts of up to 8, each repeating the first column, the other
    columns spread evenly (the first parts take one more)."""
    if count <= PRINT_COLUMN_LIMIT:
        return []
    rest = count - 1
    parts = -(-rest // (PRINT_COLUMN_LIMIT - 1))
    labels, start = [], 1
    for part in range(parts):
        size = rest // parts + (1 if part < rest % parts else 0)
        first = 1 if part == 0 else start + 1
        labels.append(f"Columns {first}–{start + size} of {count}")
        start += size
    return labels


def run_date(run: Profile | None) -> datetime | None:
    return datetime.fromtimestamp(run.created_at / 1000, UTC) if run is not None and run.created_at else None


def detailed_tables(run: Profile | None) -> list[Mapping[str, object]]:
    """Backend's tables with rows (not Cards or Summary grids), each with its title."""
    if run is None:
        return []
    return [t for t in run.tables if t.get("rows") is not None and t.get("flavor") not in METRIC_FLAVORS and t.get("title")]


def _section_exhibits(dom: Mapping[str, object]) -> list[Mapping[str, object]]:
    return [e for e in dom.get("exhibits") or [] if isinstance(e, Mapping)]  # type: ignore[union-attr]


def drawn_titles(dom: Mapping[str, object], with_cards: bool = True) -> list[str]:
    """Each drawn exhibit's title in order; a split chart is its panels, "<title> · <panel>", as
    the export data names them (the panel alone when the chart has no title). Without cards, an
    exhibit that is only metric cards is left out: the data keeps those as metrics."""
    titles: list[str] = []
    for exhibit in _section_exhibits(dom):
        panels = [p for p in exhibit.get("panels") or [] if isinstance(p, Mapping)]  # type: ignore[union-attr]
        if not with_cards and exhibit.get("cards") and not (panels or exhibit.get("canvases") or exhibit.get("tables")):
            continue
        title = str(exhibit.get("title") or "")
        if panels:
            titles += [" · ".join(part for part in (title, str(p.get("title") or "")) if part) for p in panels]
        elif title:
            titles.append(title)
    return titles


def drawn_charts(dom: Mapping[str, object]) -> int:
    """How many charts the study page draws: each chart, or each panel of a split one. Every panel
    of a split chart is a chart, drawn yet or not: the page mounts a panel's canvas only as it
    nears view, so a count of canvases can miss some and let a file with fewer charts pass."""
    count = 0
    for exhibit in _section_exhibits(dom):
        panels = [p for p in exhibit.get("panels") or [] if isinstance(p, Mapping)]  # type: ignore[union-attr]
        count += len(panels) if panels else int(bool(exhibit.get("canvases")))
    return count


def dashboard_sections(dom: Mapping[str, object]) -> list[str]:
    """The study page's section headings that hold a chart or table, in order."""
    sections: list[str] = []
    for exhibit in _section_exhibits(dom):
        section = exhibit.get("section")
        if section and (not sections or sections[-1] != section):
            sections.append(str(section))
    return sections


def dashboard_outline(dom: Mapping[str, object]) -> list[str]:
    """What the PDF prints of the dashboard, in order: each section heading that holds a chart or
    table, then its charts' and tables' titles, a split chart's panel titles after its own."""
    labels: list[str] = []
    last = None
    for exhibit in _section_exhibits(dom):
        section = exhibit.get("section")
        if section and section != last:
            labels.append(str(section))
            last = section
        if exhibit.get("title"):
            labels.append(str(exhibit["title"]))
        labels += [str(p["title"]) for p in exhibit.get("panels") or [] if isinstance(p, Mapping) and p.get("title")]  # type: ignore[union-attr]
    return labels


def subsequence(wanted: Sequence[object], within: Sequence[object]) -> list[object]:
    """The items of `wanted` not found in `within` in the same order."""
    missing, at = [], 0
    for item in wanted:
        try:
            at = list(within).index(item, at) + 1
        except ValueError:
            missing.append(item)
    return missing


def server_pdf(obs: Mapping[str, object], key: str = "server_pdf") -> Mapping[str, object] | None:
    """A server PDF the suite downloaded and read: the API's (`server_pdf`) or the Terminal's
    Export → PDF (`server_pdf_ui`)."""
    made = obs.get(key)
    got = made.get("download") if isinstance(made, Mapping) else None
    return got if isinstance(got, Mapping) and got.get("pdf_header") else None


def _pdf_text(obs: Mapping[str, object], name: str) -> tuple[str | None, Result | None]:
    """The API PDF's text, or the result that stops a check."""
    pdf = server_pdf(obs)
    if pdf is None:
        return None, Result(name, SKIP, "No server PDF")
    if not isinstance(pdf.get("text"), str):
        return None, Result(name, SKIP, "No PDF text: pdftotext (poppler) is not installed")
    return str(pdf["text"]), None


def _dashboard(obs: Mapping[str, object]) -> Mapping[str, object] | None:
    board = obs.get("dashboard")
    return board if isinstance(board, Mapping) and board.get("found") else None


def check_pdf_matches_dashboard(obs: Mapping[str, object]) -> Result:
    """The server PDF is the dashboard (ENG-3313): the study page's section headings (those with
    charts or tables), and its charts', tables' and panels' titles, in the study page's order."""
    name = "pdf-matches-dashboard"
    board = _dashboard(obs)
    if board is None:
        return Result(name, SKIP, "The study page's dashboard was not measured")
    text, stop = _pdf_text(obs, name)
    if stop:
        return stop
    labels = dashboard_outline(board)
    if not labels:
        return Result(name, SKIP, "The study page draws no charts or tables")
    missing = missing_in_order(text, labels)
    pages = (server_pdf(obs) or {}).get("pages")
    if missing:
        return Result(
            name,
            FAIL,
            f"{len(missing)} of {len(labels)} headings and titles aren't printed in the study page's order: "
            + ", ".join(repr(m) for m in missing[:5]),
        )
    return Result(
        name,
        PASS,
        f"{len(_section_exhibits(board))} charts and tables under {len(dashboard_sections(board))} section headings, "
        f"in the study page's order ({pages} pages)",
    )


def check_cover(obs: Mapping[str, object], run: Profile | None) -> Result:
    """Page 1 is the print cover (PrintCover): the study's title, when it was exported, and the
    run's period and date."""
    name = "cover"
    text, stop = _pdf_text(obs, name)
    if stop:
        return stop
    if run is None:
        return Result(name, SKIP, "No run profile to compare with")
    page = flat(str(text).split("\f")[0])
    at = run_date(run)
    period = format_period(run.period)
    wanted = [
        run.name or "Untitled study",
        "Exported from Epoch on",
        period and f"Period: {period}",
        at and f"Run: {day(at)}, {at:%H:%M}",
    ]
    missing = [w for w in wanted if w and flat(w) not in page]
    if missing:
        return Result(name, FAIL, "Page 1 lacks " + ", ".join(repr(m) for m in missing))
    return Result(name, PASS, "Page 1: " + " · ".join(str(w) for w in wanted if w))


def check_charts_drawn(obs: Mapping[str, object]) -> Result:
    """The server PDF prints a chart image for every chart the study page draws, none blank."""
    name = "charts-drawn"
    board, pdf = _dashboard(obs), server_pdf(obs)
    if board is None or pdf is None:
        return Result(name, SKIP, "No dashboard measured or no server PDF")
    if not isinstance(pdf.get("images"), list):
        return Result(name, SKIP, "No PDF images: pdfimages (poppler) is not installed")
    expected = drawn_charts(board)
    if not expected:
        return Result(name, SKIP, "The study page draws no charts")
    images = [i for i in pdf["images"] if isinstance(i, Mapping) and int(i.get("width") or 0) >= CHART_MIN_WIDTH]  # type: ignore[union-attr]
    blank = [
        i
        for i in images
        if "distinct_colors" in i
        and ((i.get("non_background") or 0) < MIN_NON_BACKGROUND or (i.get("distinct_colors") or 0) < MIN_DISTINCT_COLOURS)
    ]
    problems = []
    if len(images) < expected:
        problems.append(f"{len(images)} chart images printed, the study page draws {expected} charts")
    if blank:
        problems.append(f"{len(blank)} printed charts are blank, on pages {sorted({b.get('page') for b in blank})}")
    if problems:
        return Result(name, FAIL, "; ".join(problems))
    return Result(name, PASS, f"{len(images)} chart images printed for the study page's {expected} charts, none blank")


def check_margins(obs: Mapping[str, object]) -> Result:
    """Nothing prints past the page's 15 mm side margins: no table or word runs off the page."""
    name = "pdf-within-margins"
    pdf = server_pdf(obs)
    if pdf is None:
        return Result(name, SKIP, "No server PDF")
    margins = pdf.get("margins")
    if not isinstance(margins, Mapping):
        return Result(name, SKIP, "Not measured: pdftotext (poppler) is not installed")
    if margins.get("outside"):
        examples = ", ".join(f"{e.get('word')!r} p{e.get('page')} +{e.get('past_pt')}pt" for e in margins.get("examples") or [])  # type: ignore[union-attr]
        return Result(name, FAIL, f"{margins['outside']} words print past the side margins: {examples}")
    return Result(name, PASS, f"All {margins.get('words')} words print within the page's side margins")


def drawn_columns(dom: Mapping[str, object] | None) -> dict[str, int]:
    """Each table's column count as the study page draws it, by its title. Backend's own count
    (the profile's visible columns) leaves out columns the Terminal shows."""
    counts: dict[str, int] = {}
    for exhibit in _section_exhibits(dom or {}):
        tables = [t for t in exhibit.get("tables") or [] if isinstance(t, Mapping) and t.get("header_cells")]  # type: ignore[union-attr]
        if tables:
            counts.setdefault(flat(exhibit.get("title")), int(tables[0]["header_cells"]))  # type: ignore[call-overload]
    return counts


def check_row_limit(obs: Mapping[str, object], run: Profile | None) -> Result:
    """A table over 200 rows prints its first 200 and the limit line; a table the study page draws
    with over 8 columns prints in column parts labelled "Columns a–b of N" that together show every
    column."""
    name = "row-limit"
    text, stop = _pdf_text(obs, name)
    if stop:
        return stop
    printed = [t for t in detailed_tables(run) if flat(t["title"]) in flat(text)]
    if not printed:
        return Result(name, SKIP, "No table with rows is printed")
    plain = " ".join(str(text).split())
    lines = [int(rows) for rows in LIMIT_LINE.findall(plain)]
    long = [t for t in printed if int(t["rows"]) > PRINT_ROW_LIMIT]  # type: ignore[call-overload]
    problems = []
    for table in long:
        if int(table["rows"]) not in lines:  # type: ignore[call-overload]
            problems.append(f"{table['title']!r} has {table['rows']} rows but no line “Showing 200 of {table['rows']} rows…”")
    stray = sorted(set(lines) - {int(t["rows"]) for t in long})  # type: ignore[call-overload]
    if stray:
        problems.append(f"limit lines for {stray} rows, but no printed table has that many")
    found: dict[int, list[str]] = {}
    for first, last, count in COLUMNS_LABEL.findall(plain):
        found.setdefault(int(count), []).append(f"Columns {first}–{last} of {count}")
    for count, labels in found.items():
        if set(labels) != set(printed_column_parts(count)):
            problems.append(f"column parts {sorted(set(labels))} for {count} columns, expected {printed_column_parts(count)}")
    drawn = drawn_columns(_dashboard(obs))

    def columns(table: Mapping[str, object]) -> int:
        return drawn.get(flat(table["title"])) or int(table.get("columns") or 0)  # type: ignore[call-overload]

    wide = [t for t in printed if columns(t) > PRINT_COLUMN_LIMIT]
    for table in wide:
        if columns(table) not in found:
            problems.append(f"{table['title']!r} has {columns(table)} columns on the study page but prints no column parts")
    if problems:
        return Result(name, FAIL, "; ".join(problems[:6]))
    rows = f"{len(long)} tables over {PRINT_ROW_LIMIT} rows print the limit line" if long else f"No printed table is over {PRINT_ROW_LIMIT} rows"
    parts = f"; {len(wide)} wide tables print in column parts" if wide else ""
    return Result(name, PASS, f"{rows}{parts} ({len(printed)} tables with rows printed)")


def _notice_problems(where: str, notes: Sequence[str] | str, run: Profile) -> list[str]:
    """Why a file's AI text notices don't match what Backend recorded, or nothing: a usage-limit
    notice where Backend skipped text, and one 'unavailable' notice when other AI text failed."""
    text = flat(" ".join(notes) if not isinstance(notes, str) else notes)
    usage = text.count(flat(USAGE_LIMIT_NOTICE))
    unavailable = text.count(flat(AI_TEXT_UNAVAILABLE_NOTICE))
    problems = []
    if run.ai_text_skipped and not usage:
        problems.append(f"Backend skipped AI text for the usage limit, but the {where} has no notice")
    if usage and not run.ai_text_skipped:
        problems.append(f"the {where} has a usage-limit notice Backend did not record")
    if run.ai_text_unavailable and unavailable != 1:
        problems.append(f"Backend's AI text failed: expected one “{AI_TEXT_UNAVAILABLE_NOTICE}”, the {where} has {unavailable}")
    if unavailable and not run.ai_text_unavailable:
        problems.append(f"the {where} says “{AI_TEXT_UNAVAILABLE_NOTICE}”, but Backend's AI text didn't fail")
    return problems


def check_notices(obs: Mapping[str, object], run: Profile | None) -> Result:
    """The PDF's AI text notices are the ones Backend's record calls for, in the Terminal's words."""
    name = "ai-text-notices"
    text, stop = _pdf_text(obs, name)
    if stop:
        return stop
    if run is None:
        return Result(name, SKIP, "No run profile to compare with")
    problems = _notice_problems("PDF", str(text), run)
    if problems:
        return Result(name, FAIL, "; ".join(problems))
    said = [t for t in NOTICE_TEXT.values() if flat(t) in flat(text)]
    if said:
        return Result(name, PASS, "Printed as Backend recorded: " + ", ".join(repr(t) for t in said))
    return Result(name, PASS, "No AI text was skipped or failed; no notice expected or printed")


def check_internal_reasons(obs: Mapping[str, object], fixture: Fixture, run: Profile | None) -> Result:
    """Backend's own reasons for failed AI text (written for engineers) never reach a file."""
    name = "no-internal-reasons"
    # Each sentence of Backend's reasons, so a partial copy is caught too, and the fixture's own.
    sentences = [
        sentence.strip(" .")
        for error in (run.ai_text_errors if run else [])
        for sentence in re.split(r"(?<=[.;:])\s+", " ".join(error.split()))
        if len(sentence.split()) >= 4
    ]
    phrases = [*sentences, *fixture.expect.get("absent_text", [])]  # type: ignore[misc]
    phrases = list(dict.fromkeys(" ".join(str(p).split()) for p in phrases if str(p).strip()))
    if not phrases:
        return Result(name, SKIP, "Backend recorded no AI text failure for this run")
    places = {"PDF": (server_pdf(obs) or {}).get("text")}
    for fmt, label in (("markdown", "Markdown"), ("html", "HTML")):
        got = ((obs.get("server_exports") or {}).get(fmt) or {}).get("download")  # type: ignore[union-attr]
        places[label] = got.get("text") if isinstance(got, Mapping) else None
    places = {where: text for where, text in places.items() if isinstance(text, str)}
    if not places:
        return Result(name, SKIP, "No file's text to look in")
    leaks = [f"the {where} contains {phrase[:60]!r}" for phrase in phrases for where, text in places.items() if flat(phrase) in flat(text)]
    if leaks:
        return Result(name, FAIL, "; ".join(leaks[:6]))
    return Result(name, PASS, f"None of {len(phrases)} Backend reasons appear in the {', '.join(places)}")


def check_screen_controls(obs: Mapping[str, object]) -> Result:
    """Nothing only a screen can use prints: no "Show more", retry or legend fold."""
    name = "pdf-no-screen-controls"
    text, stop = _pdf_text(obs, name)
    if stop:
        return stop
    plain = " ".join(str(text).split())
    found = [phrase for phrase in SCREEN_ONLY if phrase in plain] + LEGEND_FOLD.findall(plain)
    if found:
        return Result(name, FAIL, f"The PDF prints screen controls: {found[:5]}")
    return Result(name, PASS, "No screen-only control prints (" + ", ".join(SCREEN_ONLY) + ", “+N more”)")


def check_shape(obs: Mapping[str, object], fixture: Fixture, run: Profile | None) -> Result:
    """The PDF actually prints the shape the fixture stands for."""
    name = "fixture-shape"
    text, stop = _pdf_text(obs, name)
    if stop:
        return stop
    if run is None:
        return Result(name, SKIP, "No run profile to compare with")
    within = flat(text)
    rule = fixture.match or {}
    tables = [t for t in detailed_tables(run) if flat(t["title"]) in within]
    charts = [c for c in run.charts if c.get("title") and flat(c["title"]) in within]
    problems, facts = [], []
    min_columns = int(rule.get("min_table_columns", 0))  # type: ignore[arg-type]
    if min_columns:
        widest = max((int(t.get("columns") or 0) for t in tables), default=0)  # type: ignore[call-overload]
        facts.append(f"widest printed table {widest} columns")
        if widest < min_columns:
            problems.append(f"no printed table has {min_columns}+ columns (widest {widest})")
    min_rows = int(rule.get("min_table_rows", 0))  # type: ignore[arg-type]
    if min_rows:
        longest = max((int(t["rows"]) for t in tables), default=0)  # type: ignore[call-overload]
        facts.append(f"longest printed table {longest} rows")
        if longest < min_rows:
            problems.append(f"no printed table has {min_rows}+ rows (longest {longest})")
    printed_kinds = sorted({str(c["kind"]) for c in charts})
    if printed_kinds:
        facts.append("chart kinds " + ", ".join(printed_kinds))
    missing = sorted(set(rule.get("chart_kinds", [])) - set(printed_kinds))  # type: ignore[arg-type]
    if missing:
        problems.append(f"no printed {', '.join(missing)} chart")
    minimum = int(rule.get("min_categories", 0))  # type: ignore[arg-type]
    board = _dashboard(obs)
    if minimum and board is not None:
        printed = [s for s in dashboard_sections(board) if flat(s) in within]
        facts.append(f"{len(printed)} sections printed")
        if len(printed) < minimum:
            problems.append(f"{len(printed)} sections printed for {run.category_count} categories")
    if rule.get("ai_text_skipped") and flat(USAGE_LIMIT_NOTICE) not in within:
        problems.append("no usage-limit notice printed")
    if problems:
        return Result(name, FAIL, "; ".join(problems))
    return Result(name, PASS, "; ".join(facts) or fixture.shape)


def check_expectations(obs: Mapping[str, object], fixture: Fixture) -> Result:
    """A fixture's own expectations: notice counts by reason and sections that print tables."""
    name = "fixture-expectations"
    text, stop = _pdf_text(obs, name)
    if stop:
        return stop
    within = flat(text)
    problems, facts = [], []
    for reason, count in (fixture.expect.get("notices") or {}).items():  # type: ignore[union-attr]
        found = within.count(flat(NOTICE_TEXT.get(reason, reason)))
        facts.append(f"{found} {reason} notice(s)")
        if found != count:
            problems.append(f"{found} {reason!r} notices printed, expected {count}")
    board = _dashboard(obs) or {}
    for title in fixture.expect.get("sections_with_tables") or []:  # type: ignore[union-attr]
        tables = [str(e.get("title")) for e in _section_exhibits(board) if flat(e.get("section")) == flat(title) and e.get("tables")]
        printed = [t for t in tables if not missing_in_order(text, [title, t])]
        facts.append(f"{title!r}: {len(tables)} tables on the study page, {len(printed)} printed under it")
        if not printed:
            problems.append(f"section {title!r} prints none of its {len(tables)} tables")
    if problems:
        return Result(name, FAIL, "; ".join(problems))
    return Result(name, PASS, "; ".join(facts))


def check_themes(obs: Mapping[str, object]) -> Result:
    """Each server PDF is in the theme it was asked for, to page 1's margin (ENG-3313): the API's
    in `--server-theme`, the Terminal's Export → PDF in the reader's."""
    name = "export-themes"
    checked, problems = [], []
    for key, via in (("server_pdf", "API"), ("server_pdf_ui", "Terminal")):
        made, pdf = obs.get(key), server_pdf(obs, key)
        if not isinstance(made, Mapping) or pdf is None:
            continue
        theme = made.get("theme") or ("light" if key == "server_pdf" else None)
        corner = pdf.get("page1_corner")
        if theme not in ("light", "dark") or not isinstance(corner, Mapping) or not corner.get("corner_rgb"):
            continue
        rgb = list(corner["corner_rgb"])  # type: ignore[call-overload]
        edge = sum(rgb) / len(rgb)
        label = f"{theme} ({via}, {made.get('paper')}): page 1's margin rgb{tuple(rgb)}"
        checked.append(label)
        if (theme == "dark" and edge >= DARK_BELOW) or (theme == "light" and edge <= LIGHT_ABOVE):
            problems.append(label)
    if problems:
        return Result(name, FAIL, "Not in the theme asked for: " + "; ".join(problems))
    if not checked:
        return Result(name, SKIP, "No server PDF in a known theme, or pdftoppm (poppler) is not installed")
    return Result(name, PASS, "; ".join(checked))


def check_no_dashboard_menu(obs: Mapping[str, object]) -> Result:
    """A run that published no dashboard offers no PDF: the placeholder, or no Export at all."""
    menu = obs.get("menu") or {}
    assert isinstance(menu, Mapping)
    kind = menu.get("kind") or ("menu" if menu.get("found") else "absent")
    if kind == "placeholder":
        return Result("export-menu", PASS, "No dashboard: Export is the “isn’t available yet” placeholder")
    if kind == "absent":
        return Result("export-menu", PASS, "No dashboard: the study page shows no Export")
    offered = ", ".join(str(i.get("label")) for i in menu.get("items") or [])  # type: ignore[union-attr]
    return Result("export-menu", FAIL, f"The run published no dashboard, yet Export offers {offered or 'a menu'}")


def check_menu(obs: Mapping[str, object], formats: Sequence[Format]) -> Result:
    menu = obs.get("menu") or {}
    assert isinstance(menu, Mapping)
    if not menu.get("found"):
        return Result("export-menu", FAIL, str(menu.get("error") or "No Export menu"))
    problems = []
    if menu.get("label") != MENU_LABEL:
        problems.append(f"label {menu.get('label')!r}")
    if menu.get("note") != MENU_NOTE:
        problems.append(f"note {menu.get('note')!r}")
    items = list(menu.get("items") or [])  # type: ignore[arg-type]
    known = {f.menu_label for f in formats}
    unknown = [i.get("label") for i in items if i.get("label") not in known]
    if unknown:
        problems.append(f"unrecognised items {unknown}: add a format check for them")
    pdf = next((i for i in items if i.get("label") == "PDF"), None)
    expected = f"/print/studies/{obs['study_id']}?run={obs['run_id']}"
    if pdf is None:
        problems.append("no PDF item")
    else:
        if pdf.get("description") != PDF_DESCRIPTION:
            problems.append(f"PDF description {pdf.get('description')!r}")
        # A Terminal with server PDFs makes PDF an action, not a link (pdf-server-ui clicks it).
        if pdf.get("href") is not None:
            if pdf.get("href") != expected:
                problems.append(f"PDF opens {pdf.get('href')!r}, expected {expected!r}")
            if pdf.get("target") != "_blank" or "noopener" not in str(pdf.get("rel") or ""):
                problems.append("PDF does not open in a new tab without an opener")
    offered = ", ".join(str(i.get("label")) for i in items)
    if problems:
        return Result("export-menu", FAIL, "; ".join(problems))
    if pdf and pdf.get("href") is None:
        return Result("export-menu", PASS, f"Offers {offered}; note correct; PDF is made on the server (no print link)")
    return Result("export-menu", PASS, f"Offers {offered}; note and print link correct")


def check_formats(obs: Mapping[str, object], formats: Sequence[Format]) -> list[Result]:
    offered = obs.get("formats") or {}
    assert isinstance(offered, Mapping)
    results = []
    for fmt in formats:
        name = f"format-{fmt.id}"
        if not (offered.get(fmt.id) or {}).get("offered"):
            results.append(Result(name, SKIP, f"{fmt.menu_label} is not offered by this build"))
        elif fmt.implemented:
            results.append(Result(name, PASS, f"{fmt.menu_label} offered and checked below"))
        else:
            results.append(
                Result(name, FAIL, f"{fmt.menu_label} is offered, but the suite has no check for it yet")
            )
    return results


def check_no_ai(obs: Mapping[str, object]) -> Result:
    runs = list(obs.get("ai_runs") or [])  # type: ignore[arg-type]
    if runs:
        return Result("no-assistant-runs", FAIL, f"Started assistant runs: {runs[:3]}")
    return Result("no-assistant-runs", PASS, "No assistant run was started")


# --- server-made exports ---------------------------------------------------------------


def file_title(title: str) -> str:
    """Platform's `fileTitle`: no control or bidi characters, path separators or characters
    Windows refuses, no leading or trailing dots and spaces, at most 120 characters."""
    cleaned = FILE_NAME_CONTROLS.sub(" ", unicodedata.normalize("NFC", title))
    cleaned = re.sub(r'[\\/:*?"<>|]', " ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    trimmed = re.sub(r"^[\s.]+|[\s.]+$", "", cleaned[:120])
    return trimmed or "Study"


def server_unavailable(status: object, message: object) -> str | None:
    """Why a refused POST means the server export isn't live (a skip), or None when it is a real answer.

    404 is a route that isn't deployed, unless Platform says the run isn't found; 503 is exports
    not available. The Terminal falls back to printing in the browser on both.
    """
    if status == 404 and message != RUN_NOT_FOUND:
        return NOT_DEPLOYED
    if status == 503:
        return UNAVAILABLE
    return None


def _answer(post: Mapping[str, object]) -> str:
    status, message = post.get("status") or post.get("error"), post.get("message")
    return f"POST {status}" + (f" {message!r}" if message else "")


def _not_live(post: Mapping[str, object]) -> Result | None:
    """The skip for a POST that found no live service or the hourly limit, else None."""
    reason = server_unavailable(post.get("status"), post.get("message"))
    if reason:
        return Result("", SKIP, f"{reason} ({_answer(post)})")
    if post.get("status") == 429:
        return Result("", SKIP, f"{LIMIT_REACHED} ({_answer(post)}, Retry-After {post.get('retry_after')})")
    return None


def _timeline(server: Mapping[str, object]) -> str:
    steps = " → ".join(f"{t.get('state')} {t.get('at_s')}s" for t in server.get("transitions") or [])  # type: ignore[union-attr]
    return f"{steps} ({server.get('polls')} polls)"


def expected_file_name(run: Profile) -> str | None:
    """"<study title> – <run date>.pdf", the run date in UTC, as Platform names the file."""
    at = run_date(run)
    return f"{file_title(run.name or 'Untitled study')} – {day(at)}.pdf" if at else None


def paper_problem(media_box: object, paper: object) -> str | None:
    """Why a PDF's page isn't the paper asked for ("a4" or "letter"), or None."""
    size = PAPER_POINTS.get({"a4": "A4", "letter": "Letter"}.get(str(paper).lower(), ""))
    if size is None:
        return None
    box = media_box if isinstance(media_box, list) else []
    if len(box) != 4 or abs(box[2] - size[0]) > 2 or abs(box[3] - size[1]) > 2:
        return f"its page is {box}, not {paper} ({size[0]}x{size[1]}pt)"
    return None


def check_pdf_server(obs: Mapping[str, object], empty: bool, run: Profile | None = None) -> Result:
    """The run's PDF made on the server through the API: ready within 2 minutes, a PDF with pages
    on the paper asked for, under 50 MB, named "<title> – <run date>.pdf". A run without a
    dashboard is refused (422), or accepted and then failed cleanly as `no_dashboard`."""
    name = "pdf-server"
    server = obs.get("server_pdf")
    if not isinstance(server, Mapping):
        return Result(name, SKIP, "Not tried")
    if server.get("error"):
        return Result(name, FAIL, f"The suite could not complete the export: {server['error']}")
    post = server.get("post") or {}
    assert isinstance(post, Mapping)
    skipped = _not_live(post)
    if skipped:
        return Result(name, SKIP, skipped.detail)
    status, final = post.get("status"), server.get("export") or {}
    assert isinstance(final, Mapping)
    if empty:
        if status == 422:
            return Result(name, PASS, f"No dashboard: refused with {_answer(post)}")
        if status == 202 and server.get("outcome") == "final":
            reason = (final.get("failure") or {}).get("reason")  # type: ignore[union-attr]
            if final.get("state") == "failed" and reason == "no_dashboard":
                return Result(name, PASS, f"No dashboard: accepted, then failed as no_dashboard: {_timeline(server)}")
            return Result(name, FAIL, f"The run published no dashboard, yet its export ended {final.get('state')} ({reason}): {_timeline(server)}")
        return Result(name, FAIL, f"The run published no dashboard: {_answer(post)}, expected 422 or a no_dashboard failure")
    if status == 422:
        return Result(name, SKIP, f"{REFUSED_RUN} ({_answer(post)})")
    if status != 202:
        return Result(name, FAIL, f"{_answer(post)}, expected 202")
    notes = [f"GET answered {e.get('status') or e.get('error')} at {e.get('at_s')}s" for e in server.get("errors") or []]  # type: ignore[union-attr]
    if server.get("outcome") == "timeout":
        return Result(name, FAIL, f"Not final within {SERVER_TIMEOUT_S}s: {_timeline(server)}", notes)
    if server.get("outcome") == "gone":
        return Result(name, FAIL, f"The export was gone (GET 404) while queued: {_timeline(server)}", notes)
    if final.get("state") != "ready":
        failure = final.get("failure") or {}
        assert isinstance(failure, Mapping)
        return Result(name, FAIL, f"Ended {final.get('state')} {failure.get('reason')!r} {failure.get('message')!r}: {_timeline(server)}", notes)
    got = server.get("download") or {}
    assert isinstance(got, Mapping)
    problems = []
    if got.get("status") != 200 or got.get("error"):
        problems.append(f"the download answered {got.get('status') or got.get('error')}")
    elif got.get("over_limit") or (got.get("bytes") or 0) >= SERVER_MAX_BYTES:
        problems.append("the file is 50 MB or more")
    else:
        if not got.get("pdf_header"):
            problems.append("the file is not a PDF (no %PDF- header)")
        if (got.get("pages") or 0) < 1:
            problems.append("the PDF has no pages")
        wrong = paper_problem(got.get("media_box"), server.get("paper"))
        if wrong:
            problems.append(wrong)
    if not str(got.get("content_disposition") or "").startswith("attachment"):
        problems.append(f"Content-Disposition {got.get('content_disposition')!r}, expected an attachment")
    file_name = final.get("file_name")
    expected = expected_file_name(run) if run is not None else None
    if expected is None:
        notes.append("The file name was not compared: no run profile")
    elif file_name != expected:
        problems.append(f"file_name {file_name!r}, expected {expected!r}")
    if problems:
        return Result(name, FAIL, "; ".join(problems) + f" ({_timeline(server)})", notes)
    size = f"{(got.get('bytes') or 0) / 1024:.0f} kB"
    return Result(name, PASS, f"{_timeline(server)}; {got.get('pages')} pages, {size}; {file_name!r}", notes)


def check_pdf_server_cancel(obs: Mapping[str, object]) -> Result:
    """DELETE on a queued export answers 204, and the export then reads `cancelled`."""
    name = "pdf-server-cancel"
    probe = obs.get("server_pdf_cancel") or {}
    assert isinstance(probe, Mapping)
    post = probe.get("post") or {}
    assert isinstance(post, Mapping)
    skipped = _not_live(post)
    if skipped:
        return Result(name, SKIP, skipped.detail)
    if post.get("status") != 202:
        return Result(name, FAIL, f"{_answer(post)}, expected 202")
    deleted, after = probe.get("delete") or {}, probe.get("after") or {}
    assert isinstance(deleted, Mapping) and isinstance(after, Mapping)
    if deleted.get("status") != 204:
        return Result(name, FAIL, f"DELETE answered {deleted.get('status') or deleted.get('error')} {deleted.get('message')!r}, expected 204")
    if after.get("status") != 200 or after.get("state") != "cancelled":
        return Result(name, FAIL, f"After DELETE, GET answered {after.get('status')} with state {after.get('state')!r}, expected 'cancelled'")
    return Result(name, PASS, f"DELETE on a {probe.get('state_before')} export answered 204; it then reads 'cancelled'")


def check_pdf_server_other_owner(obs: Mapping[str, object]) -> Result:
    """Another owner reading this owner's export gets 404, as for an unknown ID."""
    name = "pdf-server-other-owner"
    probe = obs.get("server_pdf_other_owner") or {}
    assert isinstance(probe, Mapping)
    if not probe.get("second_identity"):
        return Result(name, SKIP, "The suite signs in as one owner; another owner's read of an export isn't tried")
    if not probe.get("export_id"):
        return Result(name, SKIP, "No export was made to read as another owner")
    got = probe.get("get") or {}
    assert isinstance(got, Mapping)
    if got.get("status") != 404:
        return Result(name, FAIL, f"Another owner's GET answered {got.get('status') or got.get('error')}, expected 404")
    return Result(name, PASS, "Another owner's GET answered 404")


def check_pdf_server_ui(obs: Mapping[str, object]) -> Result:
    """Export → PDF in the Terminal: "Preparing your PDF…", then the file downloads on the reader's
    paper. A refused export says "The export couldn’t be made. Try again."; that is a skip only
    where the service isn't live (404, 503) or the hourly limit is reached (429)."""
    name = "pdf-server-ui"
    ui = obs.get("server_pdf_ui") or {}
    assert isinstance(ui, Mapping)
    if ui.get("error"):
        return Result(name, FAIL, str(ui["error"]))
    toasts = [t.get("text") for t in ui.get("toasts") or []]  # type: ignore[union-attr]
    popup = ui.get("popup") or {}
    assert isinstance(popup, Mapping)
    expected = f"/print/studies/{ui.get('study_id')}"
    printed = popup.get("path") == expected and popup.get("run") == ui.get("run_id")
    if ui.get("build") == "print-link":
        if not printed:
            return Result(name, FAIL, f"Export → PDF opened {popup.get('path')!r}, not the run's print layout")
        return Result(name, SKIP, f"{NOT_DEPLOYED}: this Terminal build has no server PDF; Export → PDF opens the print layout in a new tab")
    problems = [] if PREPARING_TOAST in toasts else [f"no “{PREPARING_TOAST}” toast (saw {toasts})"]
    post = {"status": ui.get("post_status"), "message": ui.get("post_message")}
    if post["status"] == 202:
        got = ui.get("download") or {}
        assert isinstance(got, Mapping)
        if not got:
            problems.append(f"no download within {ui.get('waited_s')}s")
        elif got.get("failure"):
            problems.append(f"the download {got.get('suggested_filename')!r} failed: {got['failure']}")
        elif not got.get("pdf_header"):
            problems.append(f"the download {got.get('suggested_filename')!r} is not a PDF")
        else:
            wrong = paper_problem(got.get("media_box"), ui.get("paper"))
            if wrong:
                problems.append(f"the reader asked for {ui.get('paper')}, but {wrong}")
        if problems:
            return Result(name, FAIL, "; ".join(problems))
        return Result(
            name,
            PASS,
            f"“{PREPARING_TOAST}”, then {got.get('suggested_filename')!r} downloaded ({got.get('bytes')} bytes, "
            f"{got.get('pages')} {ui.get('paper')} pages in {ui.get('theme')}) after {got.get('at_s')}s",
        )
    if post["status"] == 429:
        return Result(name, SKIP, f"{LIMIT_REACHED} ({_answer(post)})")
    if EXPORT_FAILED not in toasts:
        problems.append(f"after {_answer(post)} the reader wasn't told “{EXPORT_FAILED}” (saw {toasts})")
    if problems:
        return Result(name, FAIL, "; ".join(problems))
    reason = server_unavailable(post["status"], post["message"])
    if reason:
        return Result(name, SKIP, f"{reason} ({_answer(post)}): “{PREPARING_TOAST}”, then “{EXPORT_FAILED}”")
    if post["status"] == 422:
        return Result(name, SKIP, f"{REFUSED_RUN} ({_answer(post)}): the reader is told “{EXPORT_FAILED}”")
    return Result(name, FAIL, f"{_answer(post)}, expected 202: the reader is told “{EXPORT_FAILED}”")


def _server_file(obs: Mapping[str, object], fmt: str) -> tuple[Mapping[str, object] | None, Result | None]:
    """The format's server export, or the result that stops its check."""
    name = f"{fmt}-server"
    made = (obs.get("server_exports") or {}).get(fmt)  # type: ignore[union-attr]
    if not isinstance(made, Mapping):
        return None, Result(name, SKIP, f"{fmt} wasn't asked for in this attempt (--server-formats)")
    if made.get("error"):
        return None, Result(name, FAIL, f"The suite could not complete the export: {made['error']}")
    post = made.get("post") or {}
    assert isinstance(post, Mapping)
    skipped = _not_live(post)
    if skipped:
        return None, Result(name, SKIP, skipped.detail)
    if post.get("status") == 422:
        return None, Result(name, SKIP, f"{REFUSED_RUN} ({_answer(post)})")
    if post.get("status") != 202:
        return None, Result(name, FAIL, f"{_answer(post)}, expected 202")
    final = made.get("export") or {}
    assert isinstance(final, Mapping)
    if made.get("outcome") != "final" or final.get("state") != "ready":
        reason = (final.get("failure") or {}).get("reason")  # type: ignore[union-attr]
        return None, Result(name, FAIL, f"Ended {final.get('state')} {reason!r}: {_timeline(made)}")
    got = made.get("download") or {}
    assert isinstance(got, Mapping)
    if got.get("status") != 200 or got.get("error"):
        return None, Result(name, FAIL, f"The download answered {got.get('status') or got.get('error')}")
    return got, None


# --- Markdown and HTML made on the server ---------------------------------------------------


def _file_problems(got: Mapping[str, object], obs: Mapping[str, object], run: Profile | None, where: str) -> tuple[list[str], list[str]]:
    """What a Markdown or HTML export must hold, compared with the study page and Backend: the
    study's title; the dashboard's sections and its charts and tables, in its order; every row of
    each table; an image of every chart; the notices Backend's record calls for; and every link
    the study page shows."""
    problems, notes = [], []
    if run is not None and flat(got.get("title")) != flat(run.name or "Untitled study"):
        problems.append(f"titled {got.get('title')!r}, the study is {run.name!r}")
    blocks = [b for b in got.get("blocks") or [] if isinstance(b, Mapping)]  # type: ignore[union-attr]
    board = _dashboard(obs)
    if board is not None:
        missing = missing_from(dashboard_sections(board), list(got.get("sections") or []))  # type: ignore[arg-type]
        if missing:
            problems.append(f"sections not in the dashboard's order: {missing[:3]}")
        missing = missing_from(drawn_titles(board, with_cards=False), [b.get("title") for b in blocks])
        if missing:
            problems.append(f"charts or tables not in the dashboard's order: {missing[:3]}")
        graphs = flat(got.get("text")).count(flat(GRAPH_MESSAGE))
        images = sum(1 for b in blocks if b.get("image"))
        expected = drawn_charts(board) - graphs
        if images < expected:
            problems.append(f"{images} chart images, the study page draws {expected} charts" + (f" ({graphs} graphs aren't exported)" if graphs else ""))
        elif images > expected:
            notes.append(f"{images} chart images for the study page's {expected} charts")
        shown = [link[1] for link in board.get("links") or [] if isinstance(link, (list, tuple)) and len(link) == 2]  # type: ignore[union-attr]
        unlinked = sorted(set(shown) - set(got.get("links") or []))  # type: ignore[arg-type]
        if unlinked:
            problems.append(f"{len(unlinked)} of the study page's links aren't links, e.g. {unlinked[0]}")
    rows_by_title: dict[str, list[int]] = {}
    for block in blocks:
        if "table_rows" in block:
            rows_by_title.setdefault(flat(block.get("title")), []).append(int(block["table_rows"]))  # type: ignore[call-overload]
    for table in detailed_tables(run):
        found = rows_by_title.get(flat(table["title"]))
        if found is None:
            continue
        rows = found.pop(0) if found else None
        if rows != table["rows"]:
            problems.append(f"{table['title']!r} has {rows} rows, Backend's has {table['rows']}")
    if run is not None:
        problems += _notice_problems(where, list(got.get("notes") or []), run)  # type: ignore[arg-type]
    return problems, notes


def check_markdown_server(obs: Mapping[str, object], run: Profile | None) -> Result:
    """The Markdown export: report.md with the dashboard's sections, charts and tables in its order,
    every table row, a key for keyed charts, briefing markers and citations, and each chart as a
    PNG beside it."""
    got, stop = _server_file(obs, "markdown")
    if stop:
        return stop
    assert got is not None
    if not got.get("zip") or got.get("error"):
        return Result("markdown-server", FAIL, f"Not a readable zip ({got.get('error')})")
    problems, notes = _file_problems(got, obs, run, "Markdown")
    if sorted(got.get("images") or []) != sorted(got.get("charts") or []):  # type: ignore[type-var]
        problems.append("report.md doesn't refer to exactly its chart files")
    if got.get("unsafe"):
        problems.append("report.md has a javascript: link")
    if problems:
        return Result("markdown-server", FAIL, "; ".join(problems[:6]), notes)
    rows = sum(int(b.get("table_rows") or 0) for b in got.get("blocks") or [])  # type: ignore[union-attr]
    return Result(
        "markdown-server",
        PASS,
        f"{len(got.get('sections') or [])} sections, {rows} table rows, {len(got.get('charts') or [])} chart files, "  # type: ignore[arg-type]
        f"{got.get('key_lines')} keys, {len(got.get('links') or [])} links, in the dashboard's order",  # type: ignore[arg-type]
        notes,
    )


def check_html_server(obs: Mapping[str, object], run: Profile | None) -> Result:
    """The HTML export: in the theme asked for, the dashboard's sections, charts and tables in its
    order, every table row and chart image, briefing markers, citations as links that open only
    when followed, and nothing that runs or loads."""
    got, stop = _server_file(obs, "html")
    if stop:
        return stop
    assert got is not None
    made = (obs.get("server_exports") or {}).get("html") or {}  # type: ignore[union-attr]
    theme = made.get("theme", "light")  # type: ignore[union-attr]
    problems, notes = _file_problems(got, obs, run, "HTML")
    if not got.get("doctype"):
        problems.append("no <!doctype html>")
    if got.get("theme") != theme:
        problems.append(f"shown {got.get('theme')!r}, asked for {theme!r}")
    for key, what in (("scripts", "scripts"), ("external_src", "external loads"), ("event_attributes", "event attributes")):
        if got.get(key):
            problems.append(f"{got[key]} {what}")
    if got.get("unsafe_links"):
        problems.append(f"links without an http(s) address or noopener: {list(got['unsafe_links'])[:2]}")  # type: ignore[call-overload]
    if problems:
        return Result("html-server", FAIL, "; ".join(problems[:6]), notes)
    return Result(
        "html-server",
        PASS,
        f"{theme}, {len(got.get('sections') or [])} sections, {got.get('rows')} table rows, {got.get('images')} images, "  # type: ignore[arg-type]
        f"{len(got.get('links') or [])} links (noopener), in the dashboard's order; nothing runs or loads",  # type: ignore[arg-type]
        notes,
    )


def check_chart_images(obs: Mapping[str, object]) -> Result:
    """The chart images Markdown and HTML embed decode, aren't blank and are drawn at twice their
    pixels (720 px wide printed)."""
    name = "chart-images"
    checked, problems = [], []
    for fmt, label in (("markdown", "Markdown"), ("html", "HTML")):
        got = ((obs.get("server_exports") or {}).get(fmt) or {}).get("download")  # type: ignore[union-attr]
        stats = got.get("image_stats") if isinstance(got, Mapping) else None
        if isinstance(stats, Mapping) and stats.get("error"):
            problems.append(f"the {label} images couldn't be sampled: {stats['error']}")
            continue
        if not isinstance(stats, list):
            continue
        checked.append(f"{len(stats)} in the {label}")
        for index, stat in enumerate(stats, start=1):
            if not stat.get("decoded"):
                problems.append(f"{label} image {index} did not decode ({stat.get('error')})")
            elif (stat.get("non_background") or 0) < MIN_NON_BACKGROUND or (stat.get("distinct_colors") or 0) < MIN_DISTINCT_COLOURS:
                problems.append(f"{label} image {index} is blank ({stat.get('distinct_colors')} colours)")
            elif (stat.get("natural_width") or 0) < MIN_IMAGE_WIDTH:
                problems.append(f"{label} image {index} is {stat.get('natural_width')} px wide, under {MIN_IMAGE_WIDTH}")
    if problems:
        return Result(name, FAIL, "; ".join(problems[:8]))
    if not checked:
        return Result(name, SKIP, "No Markdown or HTML export was read (--server-formats)")
    return Result(name, PASS, "Chart images decoded, not blank and sharp: " + ", ".join(checked))


def evaluate(
    obs: Mapping[str, object], fixture: Fixture, formats: Sequence[Format], run: Profile | None
) -> list[Result]:
    empty = run is not None and run.status == "completed" and not run.categories
    results = [check_no_dashboard_menu(obs) if empty else check_menu(obs, formats), *check_formats(obs, formats)]
    if "server_pdf" in obs:
        results.append(check_pdf_server(obs, empty, run))
        if not empty:
            results += [
                check_pdf_matches_dashboard(obs),
                check_cover(obs, run),
                check_charts_drawn(obs),
                check_margins(obs),
                check_row_limit(obs, run),
                check_notices(obs, run),
                check_screen_controls(obs),
                check_shape(obs, fixture, run),
            ]
            if fixture.expect.get("notices") or fixture.expect.get("sections_with_tables"):
                results.append(check_expectations(obs, fixture))
    if "server_exports" in obs and not empty:
        results += [check_markdown_server(obs, run), check_html_server(obs, run), check_chart_images(obs)]
    if not empty and ("server_pdf" in obs or "server_exports" in obs):
        results.append(check_internal_reasons(obs, fixture, run))
    if server_pdf(obs) is not None or server_pdf(obs, "server_pdf_ui") is not None:
        results.append(check_themes(obs))
    # The attempt-wide probes (cancel, another owner, the Terminal's Export → PDF) are on one
    # fixture's observation.
    if "server_pdf_cancel" in obs:
        results.append(check_pdf_server_cancel(obs))
    if "server_pdf_other_owner" in obs:
        results.append(check_pdf_server_other_owner(obs))
    if "server_pdf_ui" in obs:
        results.append(check_pdf_server_ui(obs))
    results.append(check_no_ai(obs))
    return results


def outcome(results: Iterable[Result]) -> str:
    return FAIL if any(r.status == FAIL for r in results) else PASS


def chart_coverage(
    kinds: Sequence[str], observed: Mapping[str, tuple[Profile | None, Mapping[str, object] | None, str]]
) -> dict[str, list[dict[str, str]]]:
    """For each required chart kind, the fixtures whose server PDF printed one (by its title), and
    how the PDF's charts fared.

    `observed` maps fixture id to (profile, observation, charts-drawn status).
    """
    coverage: dict[str, list[dict[str, str]]] = {kind: [] for kind in kinds}
    for fixture_id, (run, obs, status) in observed.items():
        pdf = server_pdf(obs) if isinstance(obs, Mapping) else None
        if run is None or pdf is None or not isinstance(pdf.get("text"), str):
            continue
        within = flat(pdf["text"])
        printed = {str(c["kind"]) for c in run.charts if c.get("title") and flat(c["title"]) in within}
        for kind in sorted(printed):
            coverage.setdefault(kind, []).append({"fixture": fixture_id, "charts": status})
    return coverage
