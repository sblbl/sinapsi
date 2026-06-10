"""Stage 1-3: ingest & inventory, segment, extract figures.

Text comes from pdfplumber; figure rasters come from PyMuPDF (fitz). The two
libraries open the same file independently. Everything here is heuristic and
deliberately easy to tune once a real sample PDF is available — segmentation in
particular (heading detection vs. one-section-per-slide) is the most
PDF-shape-dependent step.
"""

from __future__ import annotations

import re
import statistics
from pathlib import Path
from typing import Optional

import fitz  # PyMuPDF
import pdfplumber

from .config import Config
from .models import Document, Figure, Section
from .noteio import slugify

# Matches "Fig. 3.2", "Figure 12", "Figura 4.1", capturing the number.
_CAPTION_RE = re.compile(
    r"\b(?:fig(?:ure|ura)?\.?|tav(?:ola)?\.?)\s*(\d+(?:[.\-]\d+)?)",
    re.IGNORECASE,
)


def ingest(path: Path, config: Config, *, chapter: str = "") -> Document:
    """Run stages 1-3 and return a fully-populated, unclassified Document."""
    path = Path(path)
    with fitz.open(path) as doc:
        page_count = doc.page_count
        title = (doc.metadata or {}).get("title") or path.stem
    source_id = slugify(title)

    document = Document(
        source_title=title,
        source_id=source_id,
        path=path,
        page_count=page_count,
        chapter=chapter or config.default_chapter,
    )

    is_deck = _is_slide_deck(path)
    document.sections = _segment(path)
    if config.preprocess:
        _strip_noise(document, path)   # rebuild section text from cleaned pages
    document.has_text_layer = any(s.text.strip() for s in document.sections)
    if config.extract_figures:
        document.figures = _extract_figures(path, config, is_slide_deck=is_deck)
        _link_figures_to_sections(document)
    return document


def ingest_chapters(path: Path, config: Config) -> list[Document]:
    """One Document per chapter (book mode), built from the TOC outline.

    Each chapter Document becomes a Topic: title = chapter title, sections = the
    chapter's TOC subsections (text from the cleaned page range), figures = the
    figures on the chapter's pages. Front/back-matter is already dropped by
    preprocess.analyze. Returns [] if the PDF has no usable chapter outline.
    """
    from . import preprocess
    path = Path(path)
    cleaned, chapters, _ = preprocess.analyze(path)
    if not chapters:
        return []
    if config.max_chapters:
        chapters = chapters[:config.max_chapters]

    with fitz.open(path) as doc:
        book_title = (doc.metadata or {}).get("title") or path.stem
    book_id = slugify(book_title)

    figures_all: list[Figure] = []
    if config.extract_figures:
        figures_all = _extract_figures(path, config, is_slide_deck=False)

    def page_text(a: int, b: int) -> str:
        return "\n".join(cleaned[p - 1] for p in range(a, b + 1)
                         if 0 < p <= len(cleaned) and cleaned[p - 1].strip()).strip()

    docs: list[Document] = []
    for ch in chapters:
        seen: set[str] = set()
        sections: list[Section] = []
        subs = ch.subsections
        if subs:
            for i, (stitle, spage) in enumerate(subs):
                end = (subs[i + 1][1] - 1) if i + 1 < len(subs) else ch.end_page
                end = max(spage, end)
                sid = _unique(slugify(f"{spage:04d}-{stitle}"), seen)
                sections.append(Section(section_id=sid, title=stitle,
                                        text=page_text(spage, end),
                                        page_start=spage, page_end=end))
        else:
            sid = _unique(slugify(ch.title), seen)
            sections.append(Section(section_id=sid, title=ch.title,
                                    text=page_text(ch.start_page, ch.end_page),
                                    page_start=ch.start_page, page_end=ch.end_page))

        figs = [f for f in figures_all if ch.start_page <= f.page <= ch.end_page]
        d = Document(
            source_title=book_title,
            source_id=f"{book_id}-{slugify(ch.title)}",
            path=path,
            page_count=ch.end_page - ch.start_page + 1,
            title=ch.title,
            sections=sections,
            figures=figs,
        )
        _link_figures_to_sections(d)
        docs.append(d)
    return docs


def _strip_noise(document: Document, path: Path) -> None:
    """Replace each section's text with the noise-cleaned page text (headers/
    footers/page-numbers removed, TOC/index/biblio pages dropped). Sections that
    end up empty (e.g. a bibliography page) are skipped by classification."""
    from . import preprocess
    cleaned, _ = preprocess.clean_pages(path)
    for s in document.sections:
        pages = [cleaned[p - 1] for p in range(s.page_start, s.page_end + 1)
                 if 0 < p <= len(cleaned)]
        s.text = "\n".join(t for t in pages if t.strip()).strip()


# --- segmentation -------------------------------------------------------------

def _segment(path: Path) -> list[Section]:
    """Split into sections, choosing a strategy by document shape.

    Slide decks (mostly landscape pages) segment one section per slide, with the
    largest-font line as the title. Portrait/text documents use font-size
    heading detection. The two shapes need different rules: in a deck nearly
    every bullet can out-size the sparse body text and would wrongly start a new
    section under heading detection.
    """
    if _is_slide_deck(path):
        return _segment_slides(path)
    return _segment_by_heading(path)


def _is_slide_deck(path: Path) -> bool:
    with fitz.open(path) as doc:
        if doc.page_count == 0:
            return False
        landscape = sum(1 for pg in doc if pg.rect.width > pg.rect.height)
        return landscape / doc.page_count >= 0.6


def _segment_slides(path: Path) -> list[Section]:
    """One section per slide; title = the topmost line at the largest font size."""
    sections: list[Section] = []
    seen_ids: set[str] = set()
    with pdfplumber.open(path) as pdf:
        for pageno, page in enumerate(pdf.pages, start=1):
            lines = _lines_with_sizes(page)
            title = ""
            if lines:
                max_size = max(s for _, s in lines)
                title = next(t for t, s in lines if s == max_size).strip()
            body = "\n".join(t for t, _ in lines if t.strip() != title).strip()
            display = title or f"Slide {pageno}"
            sid = _unique(slugify(f"{pageno:03d}-{display}"), seen_ids)
            sections.append(Section(
                section_id=sid, title=display, text=body,
                page_start=pageno, page_end=pageno,
            ))
    return sections


def _segment_by_heading(path: Path) -> list[Section]:
    """Split a text document at lines whose font is clearly larger than body."""
    sections: list[Section] = []
    cur_title = ""
    cur_lines: list[str] = []
    cur_start = 1
    seen_ids: set[str] = set()

    def flush(page_end: int) -> None:
        nonlocal cur_title, cur_lines, cur_start
        text = "\n".join(cur_lines).strip()
        if not cur_title and not text:
            cur_lines = []
            return
        title = cur_title or f"Section p{cur_start}"
        sid = _unique(slugify(f"{cur_start:03d}-{title}"), seen_ids)
        sections.append(Section(
            section_id=sid, title=title, text=text,
            page_start=cur_start, page_end=page_end,
        ))
        cur_title = ""
        cur_lines = []

    with pdfplumber.open(path) as pdf:
        for pageno, page in enumerate(pdf.pages, start=1):
            lines = _lines_with_sizes(page)
            body_size = _median_body_size(lines)
            heading_threshold = body_size * 1.3 if body_size else 0.0
            for line_text, line_size in lines:
                is_heading = (
                    heading_threshold
                    and line_size >= heading_threshold
                    and len(line_text) <= 120
                    and line_text.strip()
                )
                if is_heading:
                    flush(page_end=pageno)
                    cur_title = line_text.strip()
                    cur_start = pageno
                else:
                    if not cur_lines and not cur_title:
                        cur_start = pageno
                    cur_lines.append(line_text)
        flush(page_end=len(pdf.pages))

    if not sections:  # no text layer at all — emit one stub section per page
        with pdfplumber.open(path) as pdf:
            for pageno in range(1, len(pdf.pages) + 1):
                sections.append(Section(
                    section_id=_unique(f"{pageno:03d}-page", seen_ids),
                    title=f"Page {pageno}", text="",
                    page_start=pageno, page_end=pageno,
                ))
    return sections


def _lines_with_sizes(page) -> list[tuple[str, float]]:
    """Group a page's characters into lines, each with its max font size."""
    rows: dict[int, dict] = {}
    for ch in page.chars:
        key = round(ch["top"])
        row = rows.setdefault(key, {"chars": [], "size": 0.0})
        row["chars"].append(ch)
        row["size"] = max(row["size"], ch.get("size", 0.0))
    out: list[tuple[str, float]] = []
    for key in sorted(rows):
        chars = sorted(rows[key]["chars"], key=lambda c: c["x0"])
        text = "".join(c["text"] for c in chars).rstrip()
        if text.strip():
            out.append((text, rows[key]["size"]))
    return out


def _median_body_size(lines: list[tuple[str, float]]) -> float:
    sizes = [s for _, s in lines if s > 0]
    return statistics.median(sizes) if sizes else 0.0


def _unique(slug: str, seen: set[str]) -> str:
    candidate, n = slug, 1
    while candidate in seen:
        n += 1
        candidate = f"{slug}-{n}"
    seen.add(candidate)
    return candidate


# --- figure extraction --------------------------------------------------------

def _extract_figures(path: Path, config: Config, *, is_slide_deck: bool = False) -> list[Figure]:
    import hashlib

    figures: list[Figure] = []
    seen_ids: set[str] = set()
    seen_hashes: set[str] = set()   # MD5 of image bytes -> dedup repeated logos
    with fitz.open(path) as doc:
        for pageno in range(doc.page_count):
            page = doc[pageno]
            page_w = abs(page.rect.width) or 1.0
            page_h = abs(page.rect.height) or 1.0
            page_area = page_w * page_h
            page_text = page.get_text("text")
            for idx, img in enumerate(page.get_images(full=True)):
                xref = img[0]
                rects = page.get_image_rects(xref)
                w = h = 0.0
                if rects:
                    r = rects[0]
                    w, h = r.width, r.height
                area_frac = (w * h) / page_area if page_area else 0.0
                significant = area_frac >= config.figure_min_area_frac

                # Full-page background: covers >80% of the page in both
                # dimensions. In a text/portrait document that's almost always a
                # backdrop, so drop it — but NOT in a slide deck, where the
                # central content diagram routinely fills the slide. (Flat
                # backdrops in decks are still caught by the near-uniform check.)
                if not is_slide_deck and w >= 0.8 * page_w and h >= 0.8 * page_h:
                    significant = False

                caption, cap_num = _caption_for(page_text)
                fid = cap_num or f"p{pageno + 1}-i{idx + 1}"
                fid = _unique(fid, seen_ids)

                # Screenshot pass: render the figure's PAGE REGION (not the bare
                # embedded image) so vector/overlay elements — labels, arrows,
                # annotations drawn over or around the image — are captured.
                try:
                    if rects:
                        clip = _padded(rects[0], page.rect, frac=0.04)
                    else:
                        clip = page.rect
                    pix = page.get_pixmap(matrix=fitz.Matrix(2, 2), clip=clip)
                    png_bytes = pix.tobytes("png")
                except Exception:
                    png_bytes = None
                    significant = False

                if png_bytes is not None:
                    # Dedup repeated images (logos/watermarks on every slide):
                    # keep the first occurrence significant, demote the rest.
                    digest = hashlib.md5(png_bytes).hexdigest()
                    if digest in seen_hashes:
                        significant = False
                    else:
                        seen_hashes.add(digest)
                    # Drop near-uniform images (flat black/white fills).
                    if significant and _is_near_uniform(png_bytes):
                        significant = False

                figures.append(Figure(
                    figure_id=fid, page=pageno + 1,
                    image_bytes=png_bytes, caption=caption,
                    significant=significant, width=w, height=h,
                ))
    return figures


def _padded(rect, page_rect, frac: float = 0.04):
    """Expand a rect by `frac` of its size, clamped to the page (catch labels)."""
    pad_x = rect.width * frac
    pad_y = rect.height * frac
    clip = fitz.Rect(rect.x0 - pad_x, rect.y0 - pad_y,
                     rect.x1 + pad_x, rect.y1 + pad_y)
    return clip & page_rect   # intersect -> clamp to page


def _is_near_uniform(png_bytes: bytes, span_threshold: int = 16) -> bool:
    """True if the image is essentially a single flat colour (no content)."""
    import io
    from PIL import Image
    try:
        with Image.open(io.BytesIO(png_bytes)) as im:
            gray = im.convert("L")
            lo, hi = gray.getextrema()
        return (hi - lo) < span_threshold
    except Exception:
        return False


def _caption_for(page_text: str) -> tuple[str, Optional[str]]:
    """Find the first figure caption line on a page and its number, if any."""
    for line in page_text.splitlines():
        m = _CAPTION_RE.search(line)
        if m:
            return line.strip(), m.group(1).replace("-", ".")
    return "", None


def save_figures(document: Document, config: Config) -> None:
    """Write figure bitmaps to attachments/ with stable names (stage 3 sink)."""
    out = config.vault.attachments_dir
    out.mkdir(parents=True, exist_ok=True)
    for fig in document.figures:
        if fig.image_bytes is None:
            continue
        slug = slugify(fig.caption) if fig.caption else "figure"
        name = f"fig-{document.source_id}-{slugify(fig.figure_id)}-{slug}.png"
        dest = out / name
        if not dest.exists() or dest.read_bytes() != fig.image_bytes:
            dest.write_bytes(fig.image_bytes)
        fig.image_path = dest


def _link_figures_to_sections(document: Document) -> None:
    """Associate each figure with sections on the same page span (appears-in)."""
    for fig in document.figures:
        for sec in document.sections:
            if sec.page_start <= fig.page <= sec.page_end:
                sec.figure_ids.append(fig.figure_id)
