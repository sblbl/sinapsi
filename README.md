# Sinapsi

A pipeline that ingests PDFs (textbook / slide material), classifies their
knowledge against the **Revised Bloom knowledge dimension**, and emits Markdown
notes into an **Obsidian vault** so that meaningful connections surface in the
graph.

Graph edges are expressed as wikilinks and property-valued frontmatter — every
note links the taxonomy and concept **hubs** it belongs to, so same-category
notes and shared concepts cluster in the Obsidian graph view.

## Install

```bash
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
```

Requires Python ≥ 3.11. Core deps: `pdfplumber` (text), `pymupdf` (figures),
`pillow`, `ruamel.yaml`, `google-genai` and `anthropic` (classifier backends),
`pydantic`.

## Configure the model backend

The classifier is swappable. Set the key for the backend you want in a `.env`
file at the project root (gitignored — see `.env.example`):

```
GEMINI_API_KEY=...        # default backend
ANTHROPIC_API_KEY=...     # used with --backend claude
```

| Backend  | Flag                | Default model       | Key                                  |
| -------- | ------------------- | ------------------- | ------------------------------------ |
| Gemini   | `--backend gemini`  | `gemini-2.5-pro`    | `GEMINI_API_KEY`                     |
| Claude   | `--backend claude`  | `claude-sonnet-4-6` | `ANTHROPIC_API_KEY` or `CLAUDE_API_KEY` |

Both use structured outputs (Gemini `response_schema` / Claude
`messages.parse`) for section classification and multimodal image input for
figure description.

**Batch mode** — add `--batch` (both backends) to classify the whole document
in one batch: ~50% cheaper, at the cost of minutes of latency instead of
seconds. Claude uses the Message Batches API (`output_config.format` structured
outputs, Pydantic schema strictified to `additionalProperties:false`, indexed
`custom_id`s); Gemini uses Batch Mode with inline requests (`response_schema`,
results correlated by list position). Pairs naturally with the classification
cache — a dropped batch recovers for free on the next run.

## Usage

```bash
# Seed the 21 taxonomy hubs into a vault (idempotent; safe to re-run)
.venv/bin/python -m sinapsi.cli seed --vault /path/to/vault

# Ingest a PDF (Gemini by default)
.venv/bin/python -m sinapsi.cli ingest --vault /path/to/vault path/to/deck.pdf --chapter "CAP03"

# Use Claude instead
.venv/bin/python -m sinapsi.cli ingest --vault /path/to/vault deck.pdf --backend claude

# Run the whole pipeline offline (no API calls, heuristic stub) to validate structure
.venv/bin/python -m sinapsi.cli ingest --vault /path/to/vault deck.pdf --dry-run

# Inspect batch jobs — list recent jobs + their states (read-only; safe to run
# in a second terminal while a `--batch` ingest is polling)
.venv/bin/python -m sinapsi.cli batches                 # Gemini (default)
.venv/bin/python -m sinapsi.cli batches --backend claude --limit 20

# List every ingested source in the vault
.venv/bin/python -m sinapsi.cli sources --vault /path/to/vault

# Delete all notes produced by one source — Topics, Concepts, Figures + images.
# Definitions are shared across sources, so they are kept. Dry run by default;
# pass --apply to actually delete. Accepts the source name, title, or PDF name.
.venv/bin/python -m sinapsi.cli delete-source "Intro to Psychology"
.venv/bin/python -m sinapsi.cli delete-source "Intro to Psychology" --apply
```

Useful flags: `--no-alt-text` (skip vision figure descriptions), `--no-graph`
(skip L3 structured process-graph extraction), `--model ID`,
`--effort low|medium|high|max` (Claude only).

If installed as a script (`pip install -e .` exposes the `sinapsi` entry point),
drop the `python -m`: `sinapsi ingest --vault … deck.pdf`.

## Vault layout

```
vault/
  Sources/      one note per book/PDF
  Chapters/     one note per chapter
  Content/      section notes (the main output)
  Figures/      figure notes
  attachments/  extracted images
  Taxonomy/     21 seeded hubs (4 categories + 11 leaves + 6 cognitive processes)
  Concepts/     topic hubs, created lazily on first reference
```

## Pipeline stages

`ingest & inventory → segment → extract figures → classify → resolve hubs →
render → idempotent write` (one module each: `extract`, `classify`, `hubs`,
`render`, `seed`, `pipeline`). Extraction and classification are decoupled
through the dataclass IR in `models.py`, so the classifier can be swapped or
tested in isolation.

Segmentation is shape-aware: mostly-landscape PDFs are treated as slide decks
(one section per slide, title = largest-font line); portrait/text documents use
font-size heading detection.

### Note schemas

- **Content note** (per section): `knowledge-types`, `cognitive-processes`, and
  `topics` are lists of property-valued wikilinks; the body has one subsection
  per atomic knowledge piece ending in an auditable `→ [[CODE]] · [[Process]]`
  rationale line.
- **Figure note** (per significant figure): the bitmap is embedded, with
  `appears-in` (content notes citing it) vs. `depicts` (concept hubs it is
  about) kept distinct, a `diagram-kind`, alt-text, and an optional structured
  `graph:` block for process diagrams (pathways/cycles).
- **Hubs**: taxonomy hubs are seeded once and linked by their stable code via an
  Obsidian `aliases` entry (so `[[AB]]` resolves even if you rename the
  readable part of the filename); concept hubs are stubbed on first reference.

## Idempotency & manual edits

Re-running on the same PDF **updates rather than duplicates** — notes are keyed
by `(source, section/figure id)`. The renderer writes generated content between
`<!-- sinapsi:generated:begin -->` / `:end` markers and only ever rewrites that
region plus the managed frontmatter keys: anything you add after the end marker
(e.g. a `## Notes` section) and any extra frontmatter keys you add are
preserved.

## Design decisions

Settled (see the spec): graph edges come from wikilinks/frontmatter; every
taxonomy node and concept is its own hub note; stable code = identifier, human
label = editable title; the two Bloom axes (`knowledge-types`,
`cognitive-processes`) stay independent; figures exist at three levels
(embed → figure note → optional `graph:` block); `appears-in` ≠ `depicts`.

Open decisions and current defaults: **D1** auto-generate figure alt-text for
significant figures, flagging low-confidence ones (`--no-alt-text` to disable);
**D3** structured `graph:` only for process diagrams (`--no-graph` to disable);
**D4** one note per section with pieces as subsections (`--granularity` flag
reserved for per-piece).

## Note on the taxonomy count

The spec's prose says "twelve leaf subcategories / 22 hubs", but it lists only
**eleven** leaf codes (AA, AB, BA, BB, BC, CA, CB, CC, DA, DB, DC) — the
canonical Anderson & Krathwohl knowledge dimension. The real total is therefore
**4 categories + 11 leaves + 6 cognitive processes = 21 hubs**. The code follows
the eleven actually listed.

## Tests

```bash
.venv/bin/python -m pytest -q
```

Covers the taxonomy counts, slug/wikilink helpers, and the idempotent writer
(no-op on identical re-write; preserves user-added trailing content and
frontmatter keys).
