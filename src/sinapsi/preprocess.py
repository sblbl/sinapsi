"""PDF preprocessing — clean noise and recover structure before ingestion.

Strategy: pure-Python + PDF metadata/outline first, then an optional lite-LLM
pass to refine title/author/chapters. The most reliable structure source is the
embedded table of contents (`doc.get_toc()`): L1 "Chapter N" entries give chapter
intervals, their L2 entries give subsections, and everything outside the chapter
range (cover, TOC, preface, index, bibliography, glossary) is dropped. When a PDF
has no usable outline we fall back to heading detection and conservative
line-level cleaning only.

Goal: hand the system clean, digestible, structured content so it never builds
concepts/definitions about page numbers, running headers/footers, or back-matter.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

import fitz  # PyMuPDF
import pdfplumber

_PAGENUM = re.compile(r"^\s*(?:p(?:ag|age)?\.?\s*)?\d{1,4}\s*(?:/\s*\d{1,4})?\s*$",
                      re.IGNORECASE)
# A TOC L1 entry that is an actual chapter (vs cover/preface/index).
_CHAPTER_TITLE = re.compile(
    r"^\s*(?:chapter|capitolo|unit[àa]?|parte|part|lezione|lecture)\b|^\s*\d+[\s.:)\-]",
    re.IGNORECASE)
# L1 entries that mark back-matter (everything from here on is non-content).
_BACKMATTER = re.compile(
    r"^\s*(index|indice analitico|bibliogra(?:f|ph)\w*|references?|works cited|"
    r"glossar\w*|appendix|appendice|credits|crediti|colophon)\b", re.IGNORECASE)
# Heading patterns for the no-TOC fallback.
_CHAPTER = re.compile(
    r"^\s*(?:cap(?:itolo)?\.?|chapter|unit[àa]?|parte|part|sezione|section)\s+"
    r"(\d+|[ivxlcdm]+)\b", re.IGNORECASE)


@dataclass
class Chapter:
    title: str
    start_page: int   # 1-based, inclusive
    end_page: int     # 1-based, inclusive
    subsections: list[tuple[str, int]] = field(default_factory=list)  # (title, page)


@dataclass
class Chunk:
    text: str
    page_start: int
    page_end: int
    chapter: str = ""


@dataclass
class PreprocessResult:
    title: str = ""
    author: str = ""
    chapters: list[Chapter] = field(default_factory=list)
    chunks: list[Chunk] = field(default_factory=list)
    pages_total: int = 0
    pages_dropped: int = 0
    noise_removed: dict = field(default_factory=dict)

    def summary(self) -> str:
        return "\n".join([
            f"Title:  {self.title or '(unknown)'}",
            f"Author: {self.author or '(unknown)'}",
            f"Pages:  {self.pages_total - self.pages_dropped} kept / {self.pages_total} "
            f"({self.pages_dropped} dropped as front/back-matter)",
            f"Chapters: {len(self.chapters)}",
            f"Chunks:   {len(self.chunks)}",
            f"Noise removed: {self.noise_removed}",
        ])


# --- outline (TOC) -----------------------------------------------------------

def outline_chapters(doc: fitz.Document) -> list[Chapter]:
    """Chapters (with subsections) from the embedded TOC, or [] if none usable."""
    toc = doc.get_toc() or []
    if not toc:
        return []
    l1 = [(t.strip(), p) for lvl, t, p in toc if lvl == 1]
    l2 = [(t.strip(), p) for lvl, t, p in toc if lvl == 2]
    # First back-matter L1 entry caps the content region.
    back_page = next((p for t, p in l1 if _BACKMATTER.match(t)), doc.page_count + 1)
    chap_l1 = [(t, p) for t, p in l1 if _CHAPTER_TITLE.match(t) and p < back_page]
    if not chap_l1:
        return []
    chapters: list[Chapter] = []
    for i, (title, start) in enumerate(chap_l1):
        nxt = chap_l1[i + 1][1] if i + 1 < len(chap_l1) else back_page
        end = max(start, nxt - 1)
        subs = [(t, p) for t, p in l2 if start <= p <= end]
        chapters.append(Chapter(title=title, start_page=start, end_page=end, subsections=subs))
    return chapters


# --- per-page lines & line-level cleaning ------------------------------------

def _page_lines(path: Path) -> list[list[str]]:
    pages: list[list[str]] = []
    with pdfplumber.open(path) as pdf:
        for page in pdf.pages:
            text = page.extract_text() or ""
            pages.append([ln.rstrip() for ln in text.split("\n")])
    return pages


def _normalize(line: str) -> str:
    return re.sub(r"[\d\W_]+", "", line).lower().strip()


def _repeated_marginals(pages: list[list[str]], frac: float = 0.4) -> set[str]:
    n = max(len(pages), 1)
    counts: Counter = Counter()
    for lines in pages:
        nonempty = [ln for ln in lines if ln.strip()]
        for ln in nonempty[:2] + nonempty[-2:]:
            norm = _normalize(ln)
            if len(norm) >= 3:
                counts[norm] += 1
    threshold = max(3, int(n * frac))
    return {norm for norm, c in counts.items() if c >= threshold}


def analyze(path: Path, aggressive: bool | None = None) -> tuple[list[str], list[Chapter], dict]:
    """Return (cleaned_per_page_text, chapters, stats).

    Drops front/back-matter via the TOC (pages outside chapter intervals) and
    removes recurring headers/footers + page numbers (line-level). On slide decks
    or TOC-less PDFs the page-dropping is skipped (only line-level cleaning)."""
    path = Path(path)
    with fitz.open(path) as doc:
        total = doc.page_count
        chapters = outline_chapters(doc)
        if aggressive is None:
            landscape = sum(1 for pg in doc if pg.rect.width > pg.rect.height)
            aggressive = (landscape / max(total, 1)) < 0.6   # books, not decks

    pages = _page_lines(path)
    marginals = _repeated_marginals(pages)
    stats = {"headers_footers": 0, "page_numbers": 0, "dropped_outside_chapters": 0}

    cleaned_lines: list[list[str]] = []
    for lines in pages:
        kept = []
        for ln in lines:
            if not ln.strip():
                continue
            if _normalize(ln) in marginals:
                stats["headers_footers"] += 1
                continue
            if aggressive and _PAGENUM.match(ln):
                stats["page_numbers"] += 1
                continue
            kept.append(ln)
        cleaned_lines.append(kept)

    # TOC-driven drop: keep only pages inside a chapter interval.
    in_chapter = [False] * total
    if chapters:
        for ch in chapters:
            for p in range(ch.start_page, ch.end_page + 1):
                if 1 <= p <= total:
                    in_chapter[p - 1] = True
    else:
        in_chapter = [True] * total   # no outline -> keep everything

    cleaned = []
    for i in range(total):
        if i < len(cleaned_lines) and in_chapter[i]:
            cleaned.append("\n".join(cleaned_lines[i]))
        else:
            cleaned.append("")
            if not in_chapter[i]:
                stats["dropped_outside_chapters"] += 1
    return cleaned, chapters, stats


def clean_pages(path: Path, aggressive: bool | None = None) -> tuple[list[str], dict]:
    """Cleaned per-page text + stats (compat wrapper used by extraction)."""
    cleaned, _chapters, stats = analyze(path, aggressive=aggressive)
    return cleaned, stats


# --- no-TOC fallback chapter detection & chunking ----------------------------

def _detect_chapters_by_heading(cleaned: list[str]) -> list[Chapter]:
    chapters: list[Chapter] = []
    for i, text in enumerate(cleaned):
        first = next((ln for ln in text.split("\n") if ln.strip()), "")
        if _CHAPTER.match(first):
            if chapters:
                chapters[-1].end_page = i
            chapters.append(Chapter(title=first.strip(), start_page=i + 1, end_page=len(cleaned)))
    return chapters


def _chunk(cleaned: list[str], chapters: list[Chapter], max_chars: int = 1500) -> list[Chunk]:
    def chapter_of(page: int) -> str:
        for ch in chapters:
            if ch.start_page <= page <= ch.end_page:
                return ch.title
        return ""
    chunks: list[Chunk] = []
    for i, text in enumerate(cleaned):
        text = text.strip()
        if not text:
            continue
        page = i + 1
        for j in range(0, len(text), max_chars):
            chunks.append(Chunk(text=text[j:j + max_chars], page_start=page,
                                page_end=page, chapter=chapter_of(page)))
    return chunks


# --- main entry --------------------------------------------------------------

def preprocess(pdf_path: Path | str, *, config=None, refine: bool = True) -> PreprocessResult:
    pdf_path = Path(pdf_path)
    with fitz.open(pdf_path) as doc:
        meta = doc.metadata or {}
        title = (meta.get("title") or "").strip()
        author = (meta.get("author") or "").strip()
        total = doc.page_count

    cleaned, chapters, stats = analyze(pdf_path)
    if not chapters:
        chapters = _detect_chapters_by_heading(cleaned)
    chunks = _chunk(cleaned, chapters)
    result = PreprocessResult(
        title=title, author=author, chapters=chapters, chunks=chunks,
        pages_total=total, pages_dropped=sum(1 for c in cleaned if not c.strip()),
        noise_removed=stats,
    )
    if refine and config is not None and not title:
        _refine_with_llm(result, cleaned, config)
    return result


def _refine_with_llm(result: PreprocessResult, cleaned: list[str], config) -> None:
    """Lite-LLM fallback for title/author when metadata is missing."""
    from pydantic import BaseModel, Field

    class _Meta(BaseModel):
        title: str = Field(default="", description="The document's real title.")
        author: str = Field(default="", description="Author(s), or '' if unknown.")

    digest = []
    for i, text in enumerate(cleaned[:30]):
        head = " ".join(text.split())[:160]
        if head:
            digest.append(f"p{i+1}: {head}")
    prompt = ("Extract the document title and author(s) from this opening-page "
              "digest.\n\n" + "\n".join(digest))
    system = "You recover a document's title and author. Leave fields empty if unsure."
    try:
        import os
        if config.backend == "gemini":
            from google import genai
            from google.genai import types
            client = genai.Client(api_key=os.environ.get("GEMINI_API_KEY"))
            resp = client.models.generate_content(
                model=config.lite_model, contents=prompt,
                config=types.GenerateContentConfig(
                    system_instruction=system, response_mime_type="application/json",
                    response_schema=_Meta))
            out = resp.parsed if isinstance(resp.parsed, _Meta) else _Meta.model_validate_json(resp.text)
        else:
            import anthropic
            client = anthropic.Anthropic(
                api_key=os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("CLAUDE_API_KEY"))
            resp = client.messages.parse(
                model=config.lite_model, max_tokens=1000, system=system,
                messages=[{"role": "user", "content": prompt}], output_format=_Meta)
            out = resp.parsed_output
    except Exception:
        return
    if out.title:
        result.title = out.title.strip()
    if out.author:
        result.author = out.author.strip()
