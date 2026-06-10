"""Stage 5: resolve hubs (check-or-create).

Taxonomy hubs are seeded once (seed.py); pieces reference Bloom codes as plain
strings, so taxonomy hubs are not linked here.

Definition hubs (domain terms — ATP, Glicolisi…) are created lazily: the first
time a Concept references `[[ATP]]` and no such note exists, a one-line stub is
emitted in Definitions/. Definitions are tiered: level 1 = compiled (has a
definition or manual edits), level 2 = empty (ontological). The tier sets
`definition-level` and `graph-weight`. Writes are idempotent; manual edits after
the markers are preserved.
"""

from __future__ import annotations

from .config import Config
from .noteio import safe_name, write_note

# Node size per Definition tier (Extended Graph property-based sizing).
_WEIGHT = {1: 0.7, 2: 0.25}


class HubResolver:
    def __init__(self, config: Config):
        self.config = config
        self._definitions_created: set[str] = set()
        self._levels: dict[str, int] = {}   # safe_name -> 1 (compiled) | 2 (empty)

    def set_levels(self, levels: dict[str, int]) -> None:
        self._levels = levels

    def definition_link(self, name: str) -> str:
        """Ensure a Definition hub exists, returning its link target (the name)."""
        name = safe_name(name)
        self._ensure_definition(name)
        return name

    def _ensure_definition(self, name: str) -> None:
        if name in self._definitions_created:
            return
        self._definitions_created.add(name)
        path = self.config.vault.definitions_dir / f"{name}.md"
        if path.exists():
            return  # already a hub (possibly compiled/enriched) — never clobber
        level = self._levels.get(name, 2)
        frontmatter = {
            "type": "definition",
            "aliases": [name],
            "definition-level": level,         # 1 = compiled, 2 = empty
            "graph-weight": _WEIGHT[level],
        }
        write_note(path, frontmatter, f"# {name}")
