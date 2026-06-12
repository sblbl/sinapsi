"""Stage 6: render the Topic / Concept-ring / Definition notes.

Layers (low→high): Topic (one per file) → Concept (one per coarse piece, in a
ring) → Definition (domain-term hubs). Edges:
  * Topic links each of its Concepts (anchor) — built from the Topic's map.
  * Concept → next Concept (ring, wraparound) + Concept → Definitions it references.
  * Definition ↔ Definition (semantic, added by connect.py).
Bloom codes/processes are plain strings (no taxonomy graph nodes). All writes
go through the idempotent writer in noteio.
"""

from __future__ import annotations

import datetime as _dt
import re

from .config import Config
from .hubs import HubResolver
from .models import AtomicPiece, Document, Figure, FigureClassification
from .noteio import safe_name, wikilink, write_note, yaml_link_list


def prettify(name: str) -> str:
    """Turn a filename-ish string into a readable title."""
    s = re.sub(r"[._\-]+", " ", name).strip()
    s = re.sub(r"\s+", " ", s)
    return s or name


class Renderer:
    def __init__(self, config: Config, hubs: HubResolver):
        self.config = config
        self.hubs = hubs
        self._today = _dt.date.today().isoformat()
        self._seen_names: set[str] = set()   # global concept-name uniqueness (across chapters)

    # --- link-target naming --------------------------------------------------

    def topic_name(self, document: Document) -> str:
        return safe_name(document.title or prettify(document.source_title))

    def source_name(self, document: Document) -> str:
        """Name of the per-file Source hub node (the book/paper title)."""
        return safe_name(prettify(document.source_title))

    def assign_concept_names(self, pieces: list[AtomicPiece]) -> list[tuple[str, AtomicPiece]]:
        """One readable Concept name per piece, unique across the whole run."""
        out: list[tuple[str, AtomicPiece]] = []
        for piece in pieces:
            base = safe_name(piece.summary) or "Concept"
            name, n = base, 1
            while name.lower() in self._seen_names:
                n += 1
                name = f"{base} ({n})"
            self._seen_names.add(name.lower())
            out.append((name, piece))
        return out

    def figure_name(self, document: Document, figure: Figure) -> str:
        return f"{document.source_id} - Fig {figure.figure_id}"

    # --- Topic ---------------------------------------------------------------

    def render_topic(self, document: Document, entries: list[tuple[str, AtomicPiece]],
                     *, prev_topic: str | None = None, next_topic: str | None = None,
                     source_link: str | None = None) -> bool:
        path = self.config.vault.topics_dir / f"{self.topic_name(document)}.md"
        fm = {
            "type": "topic",
            "title": document.title or prettify(document.source_title),
            "source-file": document.path.name,
            "source-title": document.source_title,   # book/paper title (recoverable from disk)
            "pages": document.page_count,
            "graph-weight": 5.0,            # large node; the Source hub above it is larger
            "created": self._today,
        }
        # Backlink up to the per-file Source hub (skip if it would collide with
        # this Topic's own name — in single-file mode the Topic *is* the file node).
        if source_link and source_link != self.topic_name(document):
            fm["source"] = wikilink(source_link)
        # Chapter spine: Topics link only to other Topics (prev/next chapter).
        spine = [t for t in (prev_topic, next_topic) if t]
        if spine:
            fm["adjacent"] = yaml_link_list(spine)
        body = [f"# {fm['title']}", "", "## Map", ""]
        for name, piece in entries:
            body.append(
                f"- [[{name}]] — {piece.summary} · `{piece.knowledge_code}`/`{piece.cognitive_process}`"
            )
        figs = [f for f in document.figures if f.significant]
        if figs:
            body.append("")
            body.append("## Figures")
            for f in figs:
                body.append(f"- [[{self.figure_name(document, f)}]]")
        return write_note(path, fm, "\n".join(body).strip())

    # --- Source (per-file hub) ----------------------------------------------

    def render_source(self, document: Document, topic_names: list[str]) -> bool:
        """The central per-file node: the book/paper title, linking every Topic
        of this source. Most-linked node → Obsidian's native graph sizes it as
        the central hub, and keeps multiple ingested files clustered apart."""
        path = self.config.vault.sources_dir / f"{self.source_name(document)}.md"
        fm = {
            "type": "source",
            "title": document.source_title,
            "source-file": document.path.name,
            "chapters": len(topic_names),
            "graph-weight": 8.0,           # above Topic 5.0 (the largest node)
            "created": self._today,
            "chapters-list": yaml_link_list(topic_names),
        }
        body = [f"# {document.source_title}", "", "## Chapters", ""]
        body += [f"- [[{t}]]" for t in topic_names]
        return write_note(path, fm, "\n".join(body).strip())

    # --- Concept (per piece, ring) ------------------------------------------

    def render_concept(self, document: Document, name: str, piece: AtomicPiece,
                       next_name: str) -> bool:
        path = self.config.vault.concepts_dir / f"{name}.md"
        definitions = [self.hubs.definition_link(d) for d in piece.definitions]
        fm = {
            "type": "concept",
            "topic": wikilink(self.topic_name(document)),
            "knowledge-type": piece.knowledge_code,        # plain (no taxonomy node)
            "cognitive-process": piece.cognitive_process,
            "definitions": yaml_link_list(definitions),
            "ring-next": wikilink(next_name),              # ring edge
            "graph-weight": 1.0,
            "created": self._today,
        }
        body = [f"# {piece.summary}", ""]
        if piece.elaboration:
            body += [piece.elaboration, ""]
        elif piece.rationale:
            body += [piece.rationale, ""]
        body.append(f"→ {piece.knowledge_code} · {piece.cognitive_process}")
        if definitions:
            body += ["", "## Definitions",
                     *[f"- {wikilink(d)}" for d in definitions]]
        body += ["", f"↻ next: {wikilink(next_name)}"]
        return write_note(path, fm, "\n".join(body).strip())

    # --- Definition (domain-term hub) ---------------------------------------

    def render_definition(self, name: str, definition: str) -> bool:
        path = self.config.vault.definitions_dir / f"{safe_name(name)}.md"
        body = f"# {name}\n\n{definition}".strip()
        return write_note(path, {}, body)   # {} merges -> keep tier frontmatter

    # --- Figure --------------------------------------------------------------

    def render_figure(self, document: Document, figure: Figure,
                      cls: FigureClassification) -> bool:
        path = self.config.vault.figures_dir / f"{self.figure_name(document, figure)}.md"
        depicts = [self.hubs.definition_link(d) for d in cls.depicts]
        rel_image = ""
        if figure.image_path is not None:
            rel_image = f"{self.config.vault.attachments}/{figure.image_path.name}"
        fm = {
            "type": "figure",
            "figure-id": figure.figure_id,
            "topic": wikilink(self.topic_name(document)),
            "page": figure.page,
            "image": rel_image,
            "caption": cls.caption,
            "diagram-kind": cls.diagram_kind,
            "knowledge-types": list(cls.knowledge_codes),       # plain
            "cognitive-processes": list(cls.cognitive_processes),
            "depicts": yaml_link_list(depicts),
            "graph-weight": 0.6,
            "created": self._today,
        }
        if cls.low_confidence:
            fm["needs-review"] = True
        body = [f"# Figure {figure.figure_id}", ""]
        if rel_image:
            body += [f"![[{figure.image_path.name}]]", ""]
        if cls.caption:
            body += [f"**Caption.** {cls.caption}", ""]
        if cls.has_graph:
            body.append("## Process graph")
            body.append("```yaml")
            body.append("graph:")
            body.append("  nodes:")
            for nd in cls.nodes:
                body.append(f"    - id: {nd.id}")
                body.append(f"      label: {nd.label!r}")
            body.append("  edges:")
            for e in cls.edges:
                lbl = f", label: {e.label!r}" if e.label else ""
                body.append(f"    - {{ from: {e.source}, to: {e.target}{lbl} }}")
            body.append("```")
            body.append("")
        if cls.alt_text:
            body += ["## Description", cls.alt_text, ""]
        return write_note(path, fm, "\n".join(body).strip())
