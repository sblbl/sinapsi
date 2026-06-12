"""Orchestrates the pipeline over one PDF into the Topic/Concept/Definition model.

    ingest + figure screenshots -> group & title -> classify (coarse pieces) ->
    elaborate concepts -> resolve & compile Definitions -> render
    (Topic, Concept ring, Definitions, Figures)

Semantic links (Topic↔Topic, Definition↔Definition) are added by `connect.py`
as a separate pass. Re-running updates rather than duplicates and preserves
manual edits (idempotent writer + content-hash caches).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from . import extract
from .cache import ClassificationCache, figure_key, section_key, text_key
from .classify import Classifier
from .config import Config
from .hubs import HubResolver
from .models import AtomicPiece, Document, SectionClassification
from .render import Renderer
from .seed import seed_taxonomy, write_graph_view


@dataclass
class PipelineReport:
    title: str = ""
    topics: int = 1
    sections: int = 0
    figures_extracted: int = 0
    figures_significant: int = 0
    topic_written: bool = False
    concept_notes: int = 0
    figure_notes: int = 0
    non_content_figures: int = 0
    compiled_this_run: int = 0
    definitions_compiled: int = 0     # level 1
    definitions_empty: int = 0        # level 2
    cache_hits: int = 0
    low_confidence_figures: list[str] = field(default_factory=list)

    def summary(self) -> str:
        lines = [
            f"Source: {self.title}",
            f"  topics (chapters): {self.topics}",
            f"  concept notes (rings): {self.concept_notes}",
            f"  figures: {self.figure_notes} notes / {self.figures_significant} significant "
            f"/ {self.figures_extracted} extracted ({self.non_content_figures} dropped non-content)",
            f"  definitions: {self.definitions_compiled} compiled (L1, "
            f"{self.compiled_this_run} defined this run) / {self.definitions_empty} empty (L2)",
            f"  cache hits (skipped LLM calls): {self.cache_hits}",
        ]
        if self.low_confidence_figures:
            lines.append(f"  ⚠ low-confidence figures (spot-check): "
                         f"{', '.join(self.low_confidence_figures)}")
        return "\n".join(lines)


def ensure_vault(config: Config) -> None:
    """Create the folder layout, seed the taxonomy hubs, write the graph view."""
    for d in config.vault.all_dirs():
        d.mkdir(parents=True, exist_ok=True)
    seed_taxonomy(config)
    write_graph_view(config)


def run(pdf_path: Path | str, config: Config, classifier: Classifier,
        *, chapter: str = "") -> PipelineReport:
    from .noteio import safe_name
    from . import compile as _compile
    ensure_vault(config)
    hubs = HubResolver(config)
    renderer = Renderer(config, hubs)
    cache = ClassificationCache(
        config.vault.root / ".sinapsi" / "classify-cache.json", enabled=config.use_cache)
    path = Path(pdf_path)

    # Book (multi-chapter TOC) -> one Topic per chapter; else single Topic.
    docs = _book_documents(path, config)
    book_mode = bool(docs)
    if not docs:
        document = extract.ingest(path, config, chapter=chapter)
        extract.save_figures(document, config)
        if config.group_slides:
            from . import structure
            structure.structure_document(config, document, classifier, cache=cache)
            cache.save()
        docs = [document]
    else:
        for d in docs:
            extract.save_figures(d, config)

    report = PipelineReport(
        title=docs[0].source_title if book_mode else (docs[0].title or docs[0].source_title),
        topics=len(docs),
    )

    # --- Pass 1: classify each Topic-doc, collect pieces + name concepts -----
    per: list[tuple] = []
    all_pieces: list[AtomicPiece] = []
    all_figcls: list = []
    for d in docs:
        sec_map, fig_map = _classify(d, config, classifier, cache, report)
        piece_ctx = [(piece, sec.text) for sec in d.sections
                     if (cls := sec_map.get(sec.section_id)) for piece in cls.pieces]
        entries = renderer.assign_concept_names([p for p, _ in piece_ctx])
        per.append((d, sec_map, fig_map, piece_ctx, entries))
        all_pieces += [p for p, _ in piece_ctx]
        all_figcls += list(fig_map.values())
        report.sections += len(d.sections)
        report.concept_notes += len(entries)
        report.figures_extracted += len(d.figures)
        report.figures_significant += sum(1 for f in d.figures if f.significant)
    cache.save()

    # --- global Definition tiers (across all chapters) ----------------------
    levels = _definition_levels(config, all_pieces, all_figcls)
    hubs.set_levels(levels)

    # --- Pass 2: elaborate + render each Topic (ring), spine, compile defs ---
    topic_names = [renderer.topic_name(d) for d, *_ in per]
    source_link = renderer.source_name(docs[0])   # per-file hub (shared source_title)
    for idx, (d, sec_map, fig_map, piece_ctx, entries) in enumerate(per):
        _elaborate(piece_ctx, config, classifier, cache)
        cache.save()
        prev_t = topic_names[idx - 1] if idx > 0 else None
        next_t = topic_names[idx + 1] if idx < len(per) - 1 else None
        if renderer.render_topic(d, entries, prev_topic=prev_t, next_topic=next_t,
                                 source_link=source_link):
            report.topic_written = True
        n = len(entries)
        for i, (name, piece) in enumerate(entries):
            next_name = entries[(i + 1) % n][0] if n else name
            renderer.render_concept(d, name, piece, next_name)
        _prune_orphan_concepts(config, renderer.topic_name(d), {nm for nm, _ in entries})
        for figure in d.figures:
            if not figure.significant:
                continue
            fcls = fig_map.get(figure.figure_id)
            if fcls is None:
                continue
            if not fcls.is_content or not fcls.is_useful:
                report.non_content_figures += 1
                continue
            if fcls.low_confidence:
                report.low_confidence_figures.append(figure.figure_id)
            if renderer.render_figure(d, figure, fcls):
                report.figure_notes += 1
        # compile this chapter's important definitions (bounded context = chapter)
        important = sorted({safe_name(x) for p, _ in piece_ctx
                            for x in p.definitions if levels.get(safe_name(x)) == 1})
        definitions = _compile.compile_definitions(config, classifier, d, important)
        for name, deftext in definitions.items():
            renderer.render_definition(name, deftext)
        report.compiled_this_run += len(definitions)
    cache.save()

    # Per-file Source hub: the central node linking every Topic of this source.
    renderer.render_source(docs[0], topic_names)

    report.definitions_compiled, report.definitions_empty = _tier_definitions(config)
    return report


def _book_documents(path: Path, config: Config) -> list[Document]:
    """Chapter Documents for a multi-chapter book, or [] for a single Topic."""
    import fitz
    from . import preprocess
    try:
        with fitz.open(path) as d:
            chapters = preprocess.outline_chapters(d)
    except Exception:
        return []
    if len(chapters) <= 1:
        return []
    return extract.ingest_chapters(path, config)


# --- classification (cached) -------------------------------------------------

def _classify(document, config, classifier, cache, report):
    bk, model = config.backend, config.model
    sec_map: dict[str, SectionClassification] = {}
    fig_map: dict = {}
    sec_key_by_id: dict[str, str] = {}
    fig_key_by_id: dict[str, str] = {}
    miss_sections, miss_figures = [], []

    for s in document.sections:
        if not s.text.strip():
            continue
        key = section_key(bk, model, s.text)
        sec_key_by_id[s.section_id] = key
        hit = cache.get_section(key)
        if hit is not None:
            sec_map[s.section_id] = hit
        else:
            miss_sections.append(s)

    for f in document.figures:
        if not f.significant or f.image_bytes is None:
            continue
        key = figure_key(bk, model, f.image_bytes, f.caption, _figure_context(document, f))
        fig_key_by_id[f.figure_id] = key
        hit = cache.get_figure(key)
        if hit is not None:
            fig_map[f.figure_id] = hit
        else:
            miss_figures.append(f)

    report.cache_hits += len(sec_map) + len(fig_map)

    if hasattr(classifier, "classify_document"):
        if miss_sections or miss_figures:
            new_sec, new_fig = classifier.classify_document(
                document,
                only_section_ids={s.section_id for s in miss_sections},
                only_figure_ids={f.figure_id for f in miss_figures},
            )
            for sid, c in new_sec.items():
                sec_map[sid] = c
                cache.put_section(sec_key_by_id[sid], c)
            for fid, fc in new_fig.items():
                fig_map[fid] = fc
                cache.put_figure(fig_key_by_id[fid], fc)
    else:
        for s in miss_sections:
            c = classifier.classify_section(s, document.source_title)
            sec_map[s.section_id] = c
            cache.put_section(sec_key_by_id[s.section_id], c)
        for f in miss_figures:
            fc = classifier.classify_figure(f, _figure_context(document, f))
            if fc is not None:
                fig_map[f.figure_id] = fc
                cache.put_figure(fig_key_by_id[f.figure_id], fc)
    cache.save()
    return sec_map, fig_map


# --- elaboration (cached) ----------------------------------------------------

def _elaborate(piece_ctx, config, classifier, cache):
    from . import elaborate
    bk, model = config.backend, config.model
    by_index: dict[int, str] = {}
    misses = []   # (global_index, title, context, code)
    for i, (piece, ctx) in enumerate(piece_ctx):
        # v2 key includes the knowledge code — content is now type-formatted.
        k = text_key(bk, model, "elab3", piece.summary, ctx, piece.knowledge_code)
        hit = cache.get_text(k)
        if hit is not None:
            by_index[i] = hit
        else:
            misses.append((i, piece.summary, ctx, piece.knowledge_code))
    if misses:
        res = elaborate.elaborate_pieces(
            config, classifier, [(t, c, code) for _, t, c, code in misses])
        for local, (gi, t, c, code) in enumerate(misses):
            txt = res.get(local, "")
            by_index[gi] = txt
            if txt:
                cache.put_text(text_key(bk, model, "elab3", t, c, code), txt)
    for i, (piece, _) in enumerate(piece_ctx):
        piece.elaboration = by_index.get(i, "")


# --- Definition tiering ------------------------------------------------------

def _definition_levels(config: Config, pieces, figcls) -> dict[str, int]:
    """Sanitized definition name -> 1 (important) | 2 (background)."""
    from collections import Counter
    from .noteio import safe_name, END

    counts: Counter = Counter()
    for piece in pieces:
        for name in {safe_name(d) for d in piece.definitions}:
            counts[name] += 1
    for fc in figcls:
        for name in {safe_name(d) for d in fc.depicts}:
            counts[name] += 1
    levels = {name: (1 if c >= config.min_concept_refs else 2) for name, c in counts.items()}

    ddir = config.vault.definitions_dir
    if ddir.exists():
        for p in ddir.glob("*.md"):
            raw = p.read_text(encoding="utf-8")
            if END in raw and raw.split(END, 1)[1].strip():
                levels[p.stem] = 1
    return levels


def _tier_definitions(config: Config) -> tuple[int, int]:
    """Tier every Definition note by whether it has content (compiled/enriched)."""
    from .hubs import _WEIGHT
    from .noteio import BEGIN, END, update_frontmatter, _split

    ddir = config.vault.definitions_dir
    n1 = n2 = 0
    if not ddir.exists():
        return 0, 0
    for p in ddir.glob("*.md"):
        _, body = _split(p.read_text(encoding="utf-8"))
        generated = ""
        if BEGIN in body and END in body:
            generated = body.split(BEGIN, 1)[1].split(END, 1)[0]
        trailing = body.split(END, 1)[1] if END in body else ""
        is_title_only = generated.strip() in ("", f"# {p.stem}")
        level = 1 if ((not is_title_only) or trailing.strip()) else 2
        update_frontmatter(p, {"definition-level": level, "graph-weight": _WEIGHT[level]})
        n1 += level == 1
        n2 += level == 2
    return n1, n2


def _prune_orphan_concepts(config: Config, topic_name: str, valid: set[str]) -> int:
    """Delete Concept notes of THIS topic that weren't regenerated this run
    (stale leftovers from a different grouping). Other topics are untouched."""
    from .noteio import _load_fm, _split, wikilink
    cdir = config.vault.concepts_dir
    target = wikilink(topic_name)
    removed = 0
    if not cdir.exists():
        return 0
    for p in cdir.glob("*.md"):
        if p.stem in valid:
            continue
        fm = _load_fm(_split(p.read_text(encoding="utf-8"))[0])
        if fm.get("topic") == target:
            p.unlink()
            removed += 1
    return removed


def _figure_context(document: Document, figure) -> str:
    for section in document.sections:
        if figure.figure_id in section.figure_ids:
            return f"{section.title}\n{section.text}"
    return ""
