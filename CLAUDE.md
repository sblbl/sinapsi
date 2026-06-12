# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

Sinapsi ingests PDFs (textbooks / slide decks), classifies their knowledge
against the **Revised Bloom knowledge dimension**, and emits Markdown into an
**Obsidian vault** so connections surface in the graph. Graph edges are just
wikilinks + property-valued frontmatter; there is no separate graph store.

## Commands

```bash
# Install (editable, with dev extras)
python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"

# ALWAYS use the venv interpreter — `python` on this machine is Xcode's 3.9 and
# will fail to import PyMuPDF. Use .venv/bin/python everywhere.
.venv/bin/python -m pytest -q                      # full suite
.venv/bin/python -m pytest tests/test_render.py -q # one file
.venv/bin/python -m pytest -q -k ring              # one test by name

# Validate the whole pipeline offline (heuristic classifier, no API calls/cost)
# --vault defaults to ./sinapsi; pass it to target a different vault.
.venv/bin/python -m sinapsi.cli ingest deck.pdf --dry-run

# Real ingest (Gemini default; --batch ≈ half cost, minutes of latency)
.venv/bin/python -m sinapsi.cli ingest deck.pdf --batch
```

There is no lint/format step configured. `pip install -e .` also exposes a
`sinapsi` console script, so `sinapsi ingest …` works without `python -m`.

API keys load from a project-root `.env` (gitignored): `GEMINI_API_KEY`
(default backend) and `ANTHROPIC_API_KEY` or `CLAUDE_API_KEY` (`--backend
claude`, default model `claude-sonnet-4-6`). `--vault` defaults to `./sinapsi/`
in the repo root — the same vault the `scripts/` repair utilities hardcode — so
it can be omitted.

## Architecture: the Topic → Concept → Definition model

> NOTE: `README.md` is **stale** — it documents an older Sources/Chapters/Content
> layout. The current model (in code) is the 3-layer meta-taxonomy below. Trust
> the code and this file over the README.

The vault layout is fixed in `config.py:VaultLayout`:

- **Sources/** — one hub note per ingested file (the book/paper title, from
  `document.source_title`). Links every Topic of that file (`chapters-list` +
  a `## Chapters` body list) and each Topic links back up (`source:`). It's the
  **central node**: Obsidian's native graph sizes nodes by *link count* (the
  `graph-weight` property is cosmetic, not read by the native graph), so the
  most-linked Source becomes the hub — and multiple ingested files cluster apart
  around their own Source. Rendered once per file in `pipeline.run` (every file,
  not just books). Single-file collision guard: if `source_name == topic_name`
  (single Topic falling back to `source_title`), the backlink is skipped — the
  lone Topic already *is* the file node.
- **Topics/** — one note per source *or per chapter* (book mode). Title is
  LLM-extracted; body is an ordered **map** of the file's pieces. `graph-weight`
  is largest (central node). Topics link only their own Concepts + adjacent
  Topics (the chapter spine, via `adjacent`).
- **Concepts/** — one note per coarse classified piece (`AtomicPiece`), holding
  **real elaborated knowledge** (not a meta-description of what the piece is
  about), formatted per Bloom type (e.g. a procedural piece → an actual numbered
  list). Concepts of one Topic form a **ring** (`ring-next`, wraparound) and each
  links the Definitions it references. Concept names are deduped **globally**
  across the whole run (`Renderer._seen_names`). The classifier flags each piece
  with `is_subject_content`; pieces that are the book's **ancillary/companion
  material** (digital-resource guides, access codes, video/quiz/self-assessment
  listings, "how to use this book", front-matter, copyright, indexes) are dropped
  in `_to_section_classification` and never become Concepts. Their definitions
  are excluded from the section topic union too.
- **Definitions/** — domain-term hubs (the old "concept hubs"), tiered: **L1**
  compiled (referenced often → real one-line definition, lavender, heavier
  weight) vs **L2** empty stub (background, gray). Definitions link to other
  Definitions semantically.
- **Figures/**, **attachments/**, **Taxonomy/** (21 seeded Bloom hubs).

Bloom codes/processes are written as **plain strings**, not wikilinks — this is
deliberate so the A/AA/AB… taxonomy nodes do *not* appear in the graph. Do not
"helpfully" turn them back into `[[links]]`.

### Pipeline flow (`pipeline.py:run`)

`run()` auto-dispatches **book vs single-Topic**: if the PDF's TOC yields >1
chapter (`_book_documents` → `extract.ingest_chapters`), each chapter becomes a
Topic; otherwise the single deck/doc path runs. Book mode is **two-pass**:

1. **Pass 1** — classify every chapter, name its concept ring, collect *all*
   pieces + figure classifications.
2. **Global Definition tiers** — `_definition_levels()` scores L1/L2 across the
   *whole book* before any rendering, so a term cited in several chapters is
   promoted correctly. `hubs.set_levels()`.
3. **Pass 2** — per chapter: elaborate → render Topic (with prev/next spine) →
   render Concept ring → prune orphans → figures → compile that chapter's L1
   Definitions. Then `_tier_definitions()` once at the end.

Stage modules: `extract` (PDF→IR, figure screenshots) → `structure` (LLM
grouping + title, single-deck only) → `classify` (coarse pieces) → `elaborate`
(rich Concept bodies) → `hubs`/`compile` (resolve + compile Definitions) →
`render` → `connect` (semantic Topic↔Topic / Definition↔Definition, separate
pass/CLI command).

### Decoupling & determinism

- Extraction and classification communicate only through the plain dataclass IR
  in `models.py` (`Document`/`Section`/`Figure` → `SectionClassification`/
  `AtomicPiece`/`FigureClassification`), so the classifier is swappable and
  testable in isolation. `make_classifier(config, dry_run, batch)` returns the
  Gemini/Anthropic/batch/heuristic implementation.
- **Caching is load-bearing for idempotency.** `cache.py` keys every LLM result
  by a content hash of `(backend, model, version, content)`. Re-running the same
  PDF costs nothing; a dropped batch recovers free next run. When you change a
  prompt or schema, **bump the version string** in the relevant key
  (`section_key` v3, `figure_key` v2, `text_key` kinds) or stale cached results
  will be served.
- Grouping/structure results are cached too, because non-deterministic grouping
  was orphaning notes — `structure_document` caches `(title, groups)`.

### Idempotent writing (`noteio.py`)

`write_note` only rewrites the region between
`<!-- sinapsi:generated:begin -->` / `:end` markers plus managed frontmatter
keys; anything the user adds after the end marker or as extra frontmatter is
preserved. Use `safe_name()` for any value that becomes a filename (a raw `/`
in a classification once created nested dirs).

## Taxonomy count

The spec prose says "12 leaves / 22 hubs" but lists only **11** leaf codes (AA,
AB, BA, BB, BC, CA, CB, CC, DA, DB, DC — the canonical Anderson & Krathwohl
dimension). The real total is **4 categories + 11 leaves + 6 cognitive
processes = 21 hubs**, and the code follows the eleven. `test_taxonomy.py`
asserts this — don't "fix" it back to 12.

## One-off vault repair scripts

`scripts/` holds throwaway migration utilities for vaults built before a fix
landed — not part of the pipeline. Both default to a dry run; pass `--apply` to
write. They operate on the `sinapsi/` vault in the repo root.

- `clean_ancillary.py` — deletes ancillary/companion notes that leaked in before
  the `is_subject_content` filter existed (title-cluster **and** body-signature
  match, with an allowlist for legit notes caught by substring).
- `repair_rings.py` — rewires concept rings whose `ring-next` tail dangles after
  those junk notes were deleted, wrapping it back to the Topic's first concept.
- `add_source_node.py` — back-fills the central **Source** hub for a vault
  rendered before it existed: writes `Sources/<book title>.md`, adds the
  `source:` backlink to each Topic, and patches `.obsidian/graph.json`. The book
  title isn't recoverable from old notes, so it's the `BOOK_TITLE` constant
  (override with `--title="…"`).

## Gotchas

- Editing Obsidian's `data.json` / graph config while Obsidian is **open** is
  futile — it overwrites the file on close. Apply live graph edits with Obsidian
  closed.
- Slide decks vs text: segmentation is shape-aware (`_is_slide_deck`, ≥60%
  landscape → one section per slide). Don't assume heading-based segmentation.
- Figure extraction is a **screenshot** pass (`page.get_pixmap(clip=…, matrix
  2x)`), not XObject extraction, so vector/overlay art is captured; dedup +
  near-uniform + is_content/is_useful filters drop logos and illustration-only
  art.
