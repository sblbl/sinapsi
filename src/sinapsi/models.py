"""Intermediate representation shared between extraction and classification.

Extraction (extract.py) produces a `Document` of `Section`s and `Figure`s with
page references and raw text/image bytes. Classification (classify.py)
annotates them with `SectionClassification` / `FigureClassification`. Rendering
(render.py) consumes the annotated IR. Keeping these as plain dataclasses lets
the classifier be swapped or tested without touching PDF parsing.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional


# --- Extraction output --------------------------------------------------------

@dataclass
class Figure:
    """A figure region extracted from the PDF.

    `figure_id` is the human/citation id ("3.2") when a caption supplies one,
    otherwise a synthetic stable id ("p4-i1"). It is the idempotency key
    together with the source.
    """
    figure_id: str
    page: int                      # 1-based page number
    image_path: Optional[Path] = None   # path under attachments/, set on extract
    image_bytes: Optional[bytes] = None
    image_media_type: str = "image/png"
    caption: str = ""
    significant: bool = True       # L2: gets its own note when True
    width: float = 0.0
    height: float = 0.0


@dataclass
class Section:
    """A logical section of the document (a slide, or a heading-delimited run)."""
    section_id: str                # stable slug, unique within the document
    title: str
    text: str
    page_start: int                # 1-based
    page_end: int
    figure_ids: list[str] = field(default_factory=list)  # figures cited here


@dataclass
class Document:
    """The whole ingested PDF."""
    source_title: str              # book / deck title (from metadata or filename)
    source_id: str                 # stable slug used in note keys and filenames
    path: Path
    page_count: int = 0
    has_text_layer: bool = True
    chapter: str = ""              # optional chapter grouping
    title: str = ""                # LLM-extracted real title (falls back to source_title)
    sections: list[Section] = field(default_factory=list)
    figures: list[Figure] = field(default_factory=list)

    def figure(self, figure_id: str) -> Optional[Figure]:
        return next((f for f in self.figures if f.figure_id == figure_id), None)


# --- Classification output ----------------------------------------------------

@dataclass
class AtomicPiece:
    """One (coarse) knowledge piece — becomes a Concept note in the new model."""
    summary: str                   # concise title of the piece (used as Concept name)
    knowledge_code: str            # AA..DC
    cognitive_process: str         # one of COGNITIVE_NAMES
    rationale: str                 # why this code — kept visible/auditable
    definitions: list[str] = field(default_factory=list)  # domain terms this piece references
    elaboration: str = ""          # rich grounded content (filled by the elaborate pass)


@dataclass
class SectionClassification:
    pieces: list[AtomicPiece] = field(default_factory=list)
    topics: list[str] = field(default_factory=list)  # concept-hub names

    @property
    def knowledge_codes(self) -> list[str]:
        seen: list[str] = []
        for p in self.pieces:
            if p.knowledge_code not in seen:
                seen.append(p.knowledge_code)
        return seen

    @property
    def cognitive_processes(self) -> list[str]:
        seen: list[str] = []
        for p in self.pieces:
            if p.cognitive_process not in seen:
                seen.append(p.cognitive_process)
        return seen


@dataclass
class GraphNode:
    id: str
    label: str


@dataclass
class GraphEdge:
    source: str                    # GraphNode.id
    target: str                    # GraphNode.id
    label: str = ""


@dataclass
class FigureClassification:
    diagram_kind: str              # cyclic-flow | linear-flow | schematic | chart | structure | micrograph | other
    knowledge_codes: list[str] = field(default_factory=list)
    cognitive_processes: list[str] = field(default_factory=list)
    depicts: list[str] = field(default_factory=list)  # concept-hub names
    alt_text: str = ""
    caption: str = ""              # refined / verbatim caption
    is_content: bool = True        # False for logos/icons/decorations -> no note
    is_useful: bool = True         # False for illustration-only / decorative art -> no note
    low_confidence: bool = False   # flag for manual spot-check (decision D1)
    # L3 structured process graph (optional, process diagrams only)
    nodes: list[GraphNode] = field(default_factory=list)
    edges: list[GraphEdge] = field(default_factory=list)

    @property
    def has_graph(self) -> bool:
        return bool(self.nodes)
