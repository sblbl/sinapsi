"""Vault-level housekeeping: list ingested sources, and delete a source's notes.

A Source hub links its Topics (`chapters-list`); each Topic carries a `source:`
backlink, and each Concept/Figure carries a `topic:` backlink. We trace those
edges to find everything a single ingested file produced.

Definitions are intentionally **never** deleted: they are domain-term hubs shared
across the whole vault, so other sources may still reference them.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .config import Config
from .noteio import _load_fm, _split

_WIKILINK = re.compile(r"^\[\[(.*)\]\]$")


def _unlink(value: Any) -> str:
    """`'[[Foo]]'` -> `'Foo'`; pass plain strings through."""
    if not isinstance(value, str):
        return ""
    m = _WIKILINK.match(value.strip())
    return m.group(1).strip() if m else value.strip()


def _fm(path: Path) -> dict[str, Any]:
    try:
        return _load_fm(_split(path.read_text(encoding="utf-8"))[0])
    except Exception:
        return {}


# --- list ---------------------------------------------------------------------

@dataclass
class SourceInfo:
    name: str        # the Source note's filename stem (the delete identifier)
    title: str
    source_file: str
    chapters: int


def list_sources(config: Config) -> list[SourceInfo]:
    """Every Source hub note in the vault, sorted by title."""
    out: list[SourceInfo] = []
    sdir = config.vault.sources_dir
    if not sdir.exists():
        return out
    for p in sorted(sdir.glob("*.md")):
        fm = _fm(p)
        if fm.get("type") != "source":
            continue
        chapters = fm.get("chapters")
        if chapters is None:
            chapters = len(fm.get("chapters-list") or [])
        out.append(SourceInfo(
            name=p.stem,
            title=str(fm.get("title") or p.stem),
            source_file=str(fm.get("source-file") or ""),
            chapters=int(chapters),
        ))
    return sorted(out, key=lambda s: s.title.lower())


# --- delete -------------------------------------------------------------------

@dataclass
class DeletePlan:
    source: Path
    topics: list[Path] = field(default_factory=list)
    concepts: list[Path] = field(default_factory=list)
    figures: list[Path] = field(default_factory=list)
    attachments: list[Path] = field(default_factory=list)

    @property
    def notes(self) -> list[Path]:
        return [self.source, *self.topics, *self.concepts, *self.figures]

    @property
    def all_files(self) -> list[Path]:
        return [*self.notes, *self.attachments]


def _find_source(config: Config, identifier: str) -> Path:
    """Resolve a Source note by filename stem, title, or source-file."""
    sdir = config.vault.sources_dir
    candidates = []
    ident = identifier.strip().lower()
    for p in sorted(sdir.glob("*.md")):
        fm = _fm(p)
        if fm.get("type") != "source":
            continue
        keys = {p.stem.lower(), str(fm.get("title") or "").lower(),
                str(fm.get("source-file") or "").lower()}
        if ident in keys:
            candidates.append(p)
    if not candidates:
        names = ", ".join(s.name for s in list_sources(config)) or "(none)"
        raise LookupError(f"no source matches {identifier!r}. Known sources: {names}")
    if len(candidates) > 1:
        raise LookupError(
            f"{identifier!r} is ambiguous: {', '.join(c.stem for c in candidates)}")
    return candidates[0]


def plan_delete(config: Config, identifier: str) -> DeletePlan:
    """Trace a Source -> its Topics -> their Concepts/Figures (+ figure images)."""
    source = _find_source(config, identifier)
    sfm = _fm(source)
    vault = config.vault

    # Topics: the chapters-list union with any Topic backlinking this Source.
    topic_names = {_unlink(t) for t in (sfm.get("chapters-list") or [])}
    topic_names.discard("")
    for p in vault.topics_dir.glob("*.md"):
        fm = _fm(p)
        if fm.get("type") == "topic" and _unlink(fm.get("source")) == source.stem:
            topic_names.add(p.stem)

    topics = [vault.topics_dir / f"{n}.md" for n in sorted(topic_names)]
    topics = [p for p in topics if p.exists()]

    plan = DeletePlan(source=source, topics=topics)

    # Concepts + Figures whose `topic` points at one of those Topics.
    for p in vault.concepts_dir.glob("*.md"):
        fm = _fm(p)
        if fm.get("type") == "concept" and _unlink(fm.get("topic")) in topic_names:
            plan.concepts.append(p)
    for p in vault.figures_dir.glob("*.md"):
        fm = _fm(p)
        if fm.get("type") == "figure" and _unlink(fm.get("topic")) in topic_names:
            plan.figures.append(p)
            img = str(fm.get("image") or "")
            if img:
                ap = vault.root / img
                if ap.exists():
                    plan.attachments.append(ap)

    plan.concepts.sort()
    plan.figures.sort()
    return plan


def delete_source(config: Config, identifier: str, *, apply: bool = False) -> DeletePlan:
    """Delete every note a source produced (Definitions are left untouched)."""
    plan = plan_delete(config, identifier)
    if apply:
        for f in plan.all_files:
            f.unlink(missing_ok=True)
    return plan
