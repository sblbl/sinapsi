"""Content-hash cache for classifications.

Re-running the pipeline is idempotent at the *file* level (the renderer skips
unchanged notes), but without this cache it would still re-call the LLM for
every section and figure — re-paying on each run and after any mid-run failure.

The cache keys each result by a hash of the exact input that produced it
(backend + model + text / image bytes + context), so:
  * re-running the same PDF with the same backend/model costs nothing;
  * a dropped batch recovers for free on the next run;
  * switching model or backend, or editing the source, misses and re-classifies.

Stored as one JSON file under `<vault>/.sinapsi/classify-cache.json` (a dotfile,
so Obsidian ignores it).
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict
from pathlib import Path
from typing import Optional

from .models import (
    AtomicPiece, FigureClassification, GraphEdge, GraphNode,
    SectionClassification,
)


def _h(*parts: object) -> str:
    m = hashlib.sha256()
    for p in parts:
        if isinstance(p, bytes):
            m.update(p)
        else:
            m.update(str(p).encode("utf-8"))
        m.update(b"\x00")
    return m.hexdigest()


def section_key(backend: str, model: str, text: str) -> str:
    # v2: coarse-piece classification + per-piece definitions (schema changed).
    # v3: per-piece is_subject_content flag drops ancillary/companion material.
    return "sec:" + _h(backend, model, "v3", text)


def figure_key(backend: str, model: str, image_bytes: bytes,
               caption: str, context: str) -> str:
    # v2: figure schema adds is_useful (illustration-only filtering).
    return "fig:" + _h(backend, model, "v2", image_bytes, caption, context[:1500])


def text_key(backend: str, model: str, kind: str, *parts: object) -> str:
    """Key for a cached plain-text result (e.g. a concept elaboration)."""
    return f"{kind}:" + _h(backend, model, kind, "v1", *parts)


class ClassificationCache:
    def __init__(self, path: Path, enabled: bool = True):
        self.path = path
        self.enabled = enabled
        self.data: dict[str, dict] = {}
        self._dirty = False
        if enabled and path.exists():
            try:
                self.data = json.loads(path.read_text(encoding="utf-8"))
            except Exception:
                self.data = {}

    # --- sections ---
    def get_section(self, key: str) -> Optional[SectionClassification]:
        if not self.enabled:
            return None
        d = self.data.get(key)
        return _section_from_dict(d) if d else None

    def put_section(self, key: str, value: SectionClassification) -> None:
        if not self.enabled:
            return
        self.data[key] = asdict(value)
        self._dirty = True

    # --- figures ---
    def get_figure(self, key: str) -> Optional[FigureClassification]:
        if not self.enabled:
            return None
        d = self.data.get(key)
        return _figure_from_dict(d) if d else None

    def put_figure(self, key: str, value: FigureClassification) -> None:
        if not self.enabled:
            return
        self.data[key] = asdict(value)
        self._dirty = True

    # --- plain text (elaborations) ---
    def get_text(self, key: str):
        if not self.enabled:
            return None
        v = self.data.get(key)
        return v if isinstance(v, str) else None

    def put_text(self, key: str, value: str) -> None:
        if not self.enabled:
            return
        self.data[key] = value
        self._dirty = True

    def save(self) -> None:
        if not self.enabled or not self._dirty:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.data, ensure_ascii=False, indent=0),
                             encoding="utf-8")
        self._dirty = False


def _section_from_dict(d: dict) -> SectionClassification:
    return SectionClassification(
        pieces=[AtomicPiece(**p) for p in d.get("pieces", [])],
        topics=list(d.get("topics", [])),
    )


def _figure_from_dict(d: dict) -> FigureClassification:
    return FigureClassification(
        diagram_kind=d.get("diagram_kind", "other"),
        knowledge_codes=list(d.get("knowledge_codes", [])),
        cognitive_processes=list(d.get("cognitive_processes", [])),
        depicts=list(d.get("depicts", [])),
        alt_text=d.get("alt_text", ""),
        caption=d.get("caption", ""),
        is_content=d.get("is_content", True),
        is_useful=d.get("is_useful", True),
        low_confidence=d.get("low_confidence", False),
        nodes=[GraphNode(**n) for n in d.get("nodes", [])],
        edges=[GraphEdge(**e) for e in d.get("edges", [])],
    )
