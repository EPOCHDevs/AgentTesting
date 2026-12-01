"""What a PDF holds, read with poppler (pdftotext, pdftoppm, pdfimages): its pages and paper, its
text, page 1's colour, its images (charts print as images) and any text past the page's margins.

The suite judges Platform's PDFs this way: since ENG-3029 the Terminal's print page opens only with
an export's read pass, which Platform makes for its own renderer, so the printed file is what can
be seen. Each helper answers None when poppler isn't installed.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
from collections import Counter
from pathlib import Path

# The print page's @page margins (EpochClientPortal StudyPrintPage), in points.
MARGIN_PT = 15 / 25.4 * 72
# Text this far past a margin is past it; less is a glyph's side bearing.
MARGIN_TOLERANCE_PT = 2.0
# An image at least this wide is a chart (drawn at twice its pixels); flags and logos are smaller.
CHART_MIN_WIDTH = 300
# Pixels sampled per image, at most: enough to tell a chart from a blank canvas.
MAX_SAMPLES = 200_000
WORD = re.compile(
    r'<word xMin="([\d.]+)" yMin="([\d.]+)" xMax="([\d.]+)" yMax="([\d.]+)">([^<]*)</word>'
)
PAGE = re.compile(r'<page width="([\d.]+)" height="([\d.]+)">')


def pdf_pages(data: bytes) -> int:
    return len(re.findall(rb"/Type\s*/Page(?![s\w])", data))


def pdf_media_box(data: bytes) -> list[float] | None:
    found = re.search(rb"/MediaBox\s*\[\s*([\d.\s-]+)\]", data)
    return [float(x) for x in found.group(1).split()] if found else None


def pdf_uris(data: bytes) -> list[str]:
    """The web addresses the PDF links to (its link annotations)."""
    return [m.decode("latin-1") for m in re.findall(rb"/URI\s*\(([^)]*)\)", data)]


def _run(command: list[str], **kwargs: object) -> subprocess.CompletedProcess | None:
    if not shutil.which(command[0]):
        return None
    done = subprocess.run(command, capture_output=True, timeout=180, **kwargs)  # type: ignore[call-overload]
    return done if done.returncode == 0 else None


def pdf_text(pdf: Path) -> str | None:
    """The PDF's text, pages separated by form feeds (pdftotext)."""
    done = _run(["pdftotext", str(pdf), "-"], text=True)
    return done.stdout if done else None


def pdf_corner(pdf: Path) -> dict[str, object] | None:
    """Page 1's top-left margin colour and mean brightness: a dark export is dark to the page's edge."""
    done = _run(["pdftoppm", "-r", "20", "-f", "1", "-l", "1", "-singlefile", str(pdf)])
    return ppm_facts(done.stdout) if done else None


def ppm_facts(data: bytes) -> dict[str, object] | None:
    """The top-left pixel and mean brightness (0–255) of a binary PPM (P6) image."""
    header = re.match(rb"P6\s+(\d+)\s+(\d+)\s+(\d+)\s", data)
    if not header:
        return None
    width, height = int(header[1]), int(header[2])
    pixels = data[header.end() :]
    if len(pixels) < width * height * 3:
        return None
    corner = list(pixels[0:3])
    brightness = sum(pixels[: width * height * 3]) / (width * height * 3)
    return {"corner_rgb": corner, "mean_brightness": round(brightness, 1), "size": [width, height]}


def image_colours(data: bytes) -> dict[str, object] | None:
    """A PPM (P6) or PGM (P5) image's distinct colours (5 bits a channel) and the share of pixels
    that aren't its most common colour, from up to MAX_SAMPLES pixels: a blank canvas has one."""
    header = re.match(rb"(P[56])\s+(\d+)\s+(\d+)\s+(\d+)\s", data)
    if not header:
        return None
    channels = 3 if header[1] == b"P6" else 1
    width, height = int(header[2]), int(header[3])
    pixels = data[header.end() :]
    count = min(width * height, len(pixels) // channels)
    if not count:
        return None
    step = max(1, count // MAX_SAMPLES)
    colours: Counter[bytes] = Counter()
    for at in range(0, count * channels, step * channels):
        colours[bytes(value >> 3 for value in pixels[at : at + channels])] += 1
    samples = sum(colours.values())
    return {
        "size": [width, height],
        "distinct_colors": len(colours),
        "non_background": round(1 - max(colours.values()) / samples, 5),
    }


def pdf_images(pdf: Path) -> list[dict[str, object]] | None:
    """The PDF's images (pdfimages): page, size and, for each chart-sized one, its colours.
    A chart prints as an image with an alpha mask; the masks aren't listed."""
    listed = _run(["pdfimages", "-list", str(pdf)], text=True)
    if listed is None:
        return None
    rows = []
    for line in listed.stdout.splitlines()[2:]:
        parts = line.split()
        if len(parts) > 4 and parts[0].isdigit():
            rows.append({"page": int(parts[0]), "num": int(parts[1]), "type": parts[2], "width": int(parts[3]), "height": int(parts[4])})
    images = [r for r in rows if r["type"] == "image"]
    with tempfile.TemporaryDirectory() as folder:
        if _run(["pdfimages", "-p", str(pdf), f"{folder}/img"]) is None:
            return images
        for image in images:
            if int(image["width"]) < CHART_MIN_WIDTH:  # type: ignore[call-overload]
                continue
            stem = f"{folder}/img-{image['page']:03d}-{image['num']:03d}"
            for suffix in (".ppm", ".pgm"):
                path = Path(stem + suffix)
                if path.exists():
                    image.update(image_colours(path.read_bytes()) or {"unreadable": True})
                    break
    return images


def pdf_margins(pdf: Path, margin: float = MARGIN_PT) -> dict[str, object] | None:
    """Words printed past the page's left or right margin (pdftotext -bbox): a table or a word
    running off the page. Page numbers sit in the bottom margin, within the left and right ones."""
    done = _run(["pdftotext", "-bbox", str(pdf), "-"], text=True)
    if done is None:
        return None
    outside: list[dict[str, object]] = []
    words = 0
    for number, chunk in enumerate(done.stdout.split("<page ")[1:], start=1):
        size = PAGE.match("<page " + chunk)
        if not size:
            continue
        width = float(size[1])
        for x_min, _y_min, x_max, _y_max, word in WORD.findall(chunk):
            words += 1
            past = max(margin - float(x_min), float(x_max) - (width - margin))
            if past > MARGIN_TOLERANCE_PT:
                outside.append({"page": number, "word": word[:40], "past_pt": round(past, 1)})
    return {"words": words, "outside": len(outside), "examples": outside[:8]}


def page1_png(pdf: Path, png: Path) -> str | None:
    """Page 1 as a picture, kept as evidence."""
    done = _run(["pdftoppm", "-png", "-r", "80", "-f", "1", "-l", "1", "-singlefile", str(pdf), str(png.with_suffix(""))])
    return png.name if done else None


def pdf_file_facts(pdf: Path, picture: Path | None = None) -> dict[str, object]:
    """Everything the checks read from one PDF file."""
    data = pdf.read_bytes()
    facts: dict[str, object] = {
        "pdf_header": data[:5] == b"%PDF-",
        "pages": pdf_pages(data),
        "bytes": len(data),
        "media_box": pdf_media_box(data),
        "uris": pdf_uris(data),
        "text": pdf_text(pdf),
        "page1_corner": pdf_corner(pdf),
        "images": pdf_images(pdf),
        "margins": pdf_margins(pdf),
    }
    if picture is not None:
        facts["page1"] = page1_png(pdf, picture)
    return facts
