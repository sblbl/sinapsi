"""Pipeline configuration and the fixed vault layout."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

Granularity = Literal["section", "piece"]
Backend = Literal["gemini", "claude"]

# Default model per backend, used when --model is not given.
DEFAULT_MODELS: dict[str, str] = {
    "gemini": "gemini-2.5-pro",
    "claude": "claude-sonnet-4-6",
}

# Lighter/cheaper model per backend for preprocessing refinement.
DEFAULT_LITE_MODELS: dict[str, str] = {
    "gemini": "gemini-2.5-flash",
    "claude": "claude-haiku-4-5",
}


@dataclass
class VaultLayout:
    """Folder layout of the target Obsidian vault — the Topic/Concept/Definition
    meta-taxonomy.

      Sources/      one hub note per ingested file (book/paper title; links its Topics)
      Topics/       one note per file *or per chapter* (title + ordered map of its pieces)
      Concepts/     one note per coarse classified piece (the ring; rich body)
      Definitions/  domain-term hubs (compiled/empty tiers) — was 'Concepts'
      Figures/      figure notes (page-region screenshots)
      attachments/  extracted images
      Taxonomy/     21 seeded Bloom hubs (kept; pieces reference codes as plain strings)
    """
    root: Path
    sources: str = "Sources"
    topics: str = "Topics"
    concepts: str = "Concepts"      # per-piece notes (new meaning)
    definitions: str = "Definitions"
    figures: str = "Figures"
    attachments: str = "attachments"
    taxonomy: str = "Taxonomy"

    def dir(self, name: str) -> Path:
        return self.root / name

    @property
    def sources_dir(self) -> Path: return self.root / self.sources
    @property
    def topics_dir(self) -> Path: return self.root / self.topics
    @property
    def concepts_dir(self) -> Path: return self.root / self.concepts
    @property
    def definitions_dir(self) -> Path: return self.root / self.definitions
    @property
    def figures_dir(self) -> Path: return self.root / self.figures
    @property
    def attachments_dir(self) -> Path: return self.root / self.attachments
    @property
    def taxonomy_dir(self) -> Path: return self.root / self.taxonomy

    def all_dirs(self) -> list[Path]:
        return [
            self.sources_dir, self.topics_dir, self.concepts_dir,
            self.definitions_dir, self.figures_dir, self.attachments_dir,
            self.taxonomy_dir,
        ]


@dataclass
class Config:
    vault: VaultLayout
    # --- classifier backend (swappable: gemini | claude) ---
    backend: Backend = "gemini"
    model: str = "gemini-2.5-pro"
    lite_model: str = "gemini-2.5-flash"   # preprocessing refinement (cheap)
    preprocess: bool = True                # clean noise (headers/footers/page-nums/TOC/biblio)
    thinking_budget: int | None = None    # Gemini only; None -> model default, 0 disables
    effort: Literal["low", "medium", "high", "max"] = "high"  # Claude only
    # --- decisions with leanings (see §8 of the spec) ---
    granularity: Granularity = "section"   # D4: one note per section (pieces as subsections)
    group_slides: bool = True              # group slides into topical sections (LLM)
    extract_figures: bool = True           # extract/classify figures (off for cheap book runs)
    max_chapters: int | None = None        # cap chapters processed (book testing)
    min_concept_refs: int = 2              # only hub a concept referenced >= this many times
                                           # (or manually enriched) — keeps the graph to important concepts
    auto_alt_text: bool = True             # D1: vision-generated descriptions for significant figures
    l3_graph: bool = True                  # D3: structured graph: block for process diagrams
    # --- classification cache (content-hash keyed; makes re-runs ~free) ---
    use_cache: bool = True
    # --- figure significance heuristics (extract.py) ---
    figure_min_area_frac: float = 0.02     # ignore images smaller than this fraction of the page
    # --- chapter grouping ---
    default_chapter: str = ""

    @classmethod
    def for_vault(cls, root: Path | str, **kw) -> "Config":
        return cls(vault=VaultLayout(root=Path(root)), **kw)
