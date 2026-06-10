"""Stage 2+: group slides into semantically meaningful topical sections.

Extraction yields one Section per slide. This pass asks the LLM to group
consecutive slides into coherent topics and name each by its subject (e.g.
"Fermentazione", not "Slide 16" or the book title). The grouped Sections become
the content notes — fewer, topical, and named by topic.

Backend-aware (reuses the classifier's Gemini/Claude client); a dry run with the
heuristic classifier falls back to a trivial one-section-per-slide grouping.
"""

from __future__ import annotations

from pydantic import BaseModel, Field

from .config import Config
from .models import Document, Section
from .noteio import slugify


class _GroupModel(BaseModel):
    title: str = Field(description="Concise topic title naming the subject "
                                   "(e.g. 'La glicolisi'). Not 'Slide N' or the book name.")
    first_slide: int = Field(description="1-based slide number where the topic starts.")
    last_slide: int = Field(description="1-based slide number where the topic ends (inclusive).")


class _StructureModel(BaseModel):
    title: str = Field(
        default="",
        description="The real title of the document (book/paper/chapter title) as it "
                    "appears in the material, e.g. 'Il racconto delle scienze naturali — "
                    "Il metabolismo cellulare'. Empty if genuinely not determinable.",
    )
    groups: list[_GroupModel]


_SYSTEM = (
    "You organise a slide deck into a small number of semantically coherent "
    "topical sections, and identify the document's real title. Given the ordered "
    "slides (number, title, excerpt): (1) extract the actual title of the "
    "book/paper/chapter from the material; (2) group CONSECUTIVE slides that "
    "belong to the same topic, covering every slide exactly once, in order, with "
    "no gaps or overlaps; give each section a concise subject title (e.g. "
    "'Fermentazione') — never 'Slide 16' or the source filename. Typically 4-12 "
    "sections for ~30 slides."
)


def _slide_digest(document: Document) -> str:
    lines = []
    for s in document.sections:
        excerpt = " ".join(s.text.split())[:200]
        lines.append(f"Slide {s.page_start}: {s.title} — {excerpt}")
    return "\n".join(lines)


def structure_document(config: Config, document: Document, classifier, cache=None) -> None:
    """Group sections + set document.title in place (no-op on failure).

    The grouping LLM call is cached (keyed by the slide digest) so re-runs are
    deterministic — otherwise each run regroups differently and orphans notes.
    """
    import json
    from .cache import text_key

    key = None
    if cache is not None:
        key = text_key(config.backend, config.model, "struct", _slide_digest(document))
        cached = cache.get_text(key)
        if cached:
            data = json.loads(cached)
            title, groups = data["title"], [tuple(g) for g in data["groups"]]
            if title:
                document.title = title
            if groups and len(document.sections) > 1:
                document.sections = _apply(document, groups)
            return

    title, groups = _get_groups(config, document, classifier)
    if cache is not None and (title or groups):
        cache.put_text(key, json.dumps({"title": title, "groups": groups}))
    if title:
        document.title = title
    if groups and len(document.sections) > 1:
        document.sections = _apply(document, groups)


def _get_groups(config: Config, document: Document, classifier):
    """Return (title, [(group_title, first_slide, last_slide), ...])."""
    # Dry-run / heuristic: keep one section per slide; no title extraction.
    if classifier.__class__.__name__ == "HeuristicClassifier":
        return "", [(s.title, s.page_start, s.page_start) for s in document.sections]
    client = getattr(classifier, "client", None)
    digest = _slide_digest(document)
    try:
        if config.backend == "gemini":
            model = _gemini(client, config, digest)
        else:
            model = _anthropic(client, config, digest)
    except Exception:
        return "", []
    groups = [(g.title.strip(), g.first_slide, g.last_slide) for g in model.groups]
    return model.title.strip(), groups


def _gemini(client, config: Config, digest: str) -> _StructureModel:
    from google.genai import types
    resp = client.models.generate_content(
        model=config.model,
        contents=f"Slides:\n{digest}",
        config=types.GenerateContentConfig(
            system_instruction=_SYSTEM,
            response_mime_type="application/json",
            response_schema=_StructureModel,
        ),
    )
    out = resp.parsed
    if not isinstance(out, _StructureModel):
        return _StructureModel.model_validate_json(resp.text)
    return out


def _anthropic(client, config: Config, digest: str) -> _StructureModel:
    resp = client.messages.parse(
        model=config.model,
        max_tokens=4000,
        thinking={"type": "adaptive"},
        output_config={"effort": config.effort},
        system=_SYSTEM,
        messages=[{"role": "user", "content": f"Slides:\n{digest}"}],
        output_format=_StructureModel,
    )
    return resp.parsed_output


def _apply(document: Document, groups) -> list[Section]:
    """Merge slide-sections into the topical groups; cover every slide once."""
    by_page = {s.page_start: s for s in document.sections}
    pages = sorted(by_page)
    used: set[int] = set()
    out: list[Section] = []
    seen_titles: set[str] = set()

    def merge(title: str, members: list[Section]) -> Section:
        members = sorted(members, key=lambda s: s.page_start)
        text = "\n\n".join(m.text for m in members if m.text.strip())
        fids: list[str] = []
        for m in members:
            for fid in m.figure_ids:
                if fid not in fids:
                    fids.append(fid)
        title = _unique_title(title, seen_titles)   # topic = filename, keep unique
        sid = slugify(title)
        return Section(
            section_id=sid, title=title, text=text,
            page_start=members[0].page_start, page_end=members[-1].page_end,
            figure_ids=fids,
        )

    for title, lo, hi in groups:
        lo, hi = min(lo, hi), max(lo, hi)
        members = [by_page[p] for p in pages if lo <= p <= hi and p not in used]
        if not members:
            continue
        used.update(m.page_start for m in members)
        out.append(merge(title or f"Section p{lo}", members))

    # Safety net: any slide the model left out keeps its own section.
    for p in pages:
        if p not in used:
            s = by_page[p]
            out.append(merge(s.title or f"Slide {p}", [s]))

    out.sort(key=lambda s: s.page_start)
    return out


def _unique_title(title: str, seen: set[str]) -> str:
    title = title.strip() or "Untitled"
    candidate, n = title, 1
    while candidate.lower() in seen:
        n += 1
        candidate = f"{title} ({n})"
    seen.add(candidate.lower())
    return candidate
