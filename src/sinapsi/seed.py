"""Seed the 21 fixed taxonomy hubs (4 categories + 11 leaves + 6 processes).

(The spec's prose says "12 leaves / 22 hubs" but lists only 11 leaf codes —
the canonical Anderson & Krathwohl knowledge dimension. The real total is 21.)

Run once per vault. Hubs are keyed by their stable code via an `aliases` entry,
so the renderer can emit `[[AB]]` and Obsidian resolves it even after the
human-readable part of the filename is renamed. Idempotent: re-seeding only
rewrites the generated block, preserving any manual notes appended afterwards.
"""

from __future__ import annotations

import json

from . import taxonomy as tax
from .config import Config
from .noteio import safe_name, write_note


def write_graph_view(config: Config) -> bool:
    """Write a default Obsidian graph view for the Topic/Concept/Definition model.

    Shows per-file Source hubs (gold, central), their Topics (magenta), each
    Topic's Concept ring (peach), and compiled Definitions (lavender); empty
    Definitions stay hidden by default. The full
    link structure stays on disk — this only sets the default *view*. Written
    once; never clobbers a config the user tweaked.
    """
    obs = config.vault.root / ".obsidian"
    path = obs / "graph.json"
    if path.exists():
        # Don't clobber a config the user actually tuned, but DO replace the
        # blank default Obsidian writes the first time the vault is opened.
        try:
            existing = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            existing = {}
        user_tuned = bool(existing.get("search")) or bool(existing.get("colorGroups"))
        if user_tuned:
            return False
    obs.mkdir(parents=True, exist_ok=True)
    graph = {
        "collapse-filter": True,
        # Topics + their Concept ring + compiled Definitions; empty Definitions
        # and taxonomy hubs hidden from the default view.
        "search": 'path:Sources OR path:Topics OR path:Concepts OR (path:Definitions ["definition-level":1])',
        "showTags": False,
        "showAttachments": False,
        "hideUnresolved": True,
        "showOrphans": False,
        "collapse-color-groups": True,
        "colorGroups": [
            {"query": "path:Sources", "color": {"a": 1, "rgb": 0xF5B301}},       # gold — source hub (center)
            {"query": "path:Topics", "color": {"a": 1, "rgb": 0xE060D5}},        # magenta — topic
            {"query": "path:Concepts", "color": {"a": 1, "rgb": 0xF3C088}},      # peach — concept ring
            {"query": 'path:Definitions ["definition-level":1]', "color": {"a": 1, "rgb": 0xC5A8EF}},   # lavender — compiled
            {"query": 'path:Definitions ["definition-level":2]', "color": {"a": 0.3, "rgb": 0x7D7D7D}}, # faint gray — empty
            {"query": "path:Figures", "color": {"a": 1, "rgb": 0x9AA0A6}},       # grey — figures
        ],
        "collapse-display": True,
        "showArrow": False,
        "textFadeMultiplier": 0,
        "nodeSizeMultiplier": 1,
        "lineSizeMultiplier": 1,
        "collapse-forces": True,
        "centerStrength": 0.518,
        "repelStrength": 10,
        "linkStrength": 1,
        "linkDistance": 250,
        "scale": 1,
        "close": True,
    }
    path.write_text(json.dumps(graph, indent=2), encoding="utf-8")
    return True


def seed_taxonomy(config: Config) -> list[str]:
    """Create/update all taxonomy hubs. Returns the list of file paths written."""
    tdir = config.vault.taxonomy_dir
    tdir.mkdir(parents=True, exist_ok=True)
    written: list[str] = []

    # Categories (A..D)
    for cat in tax.CATEGORIES.values():
        path = tdir / f"{cat.code} - {safe_name(cat.name)}.md"
        fm = {"type": "taxonomy", "level": "category", "code": cat.code,
              "aliases": [cat.code]}
        children = [leaf for leaf in tax.LEAVES.values() if leaf.parent == cat.code]
        body = "\n".join([
            f"# {cat.code} — {cat.name}",
            "",
            cat.definition,
            "",
            "## Subcategories",
            *[f"- [[{leaf.code}]] — {leaf.name}" for leaf in children],
        ])
        write_note(path, fm, body)
        written.append(str(path))

    # Leaves (AA..DC)
    for leaf in tax.LEAVES.values():
        path = tdir / f"{leaf.code} - {safe_name(leaf.name)}.md"
        fm = {"type": "taxonomy", "level": "leaf", "code": leaf.code,
              "parent": f"[[{leaf.parent}]]", "aliases": [leaf.code]}
        examples = ""
        if leaf.examples:
            examples = "\n\n## Examples\n" + "\n".join(f"- {e}" for e in leaf.examples)
        body = (
            f"# {leaf.code} — {leaf.name}\n\n"
            f"{leaf.definition}\n\n"
            f"Part of [[{leaf.parent}]]."
            f"{examples}"
        )
        write_note(path, fm, body)
        written.append(str(path))

    # Cognitive processes (by name, no code)
    for proc in tax.COGNITIVE_PROCESSES.values():
        path = tdir / f"{safe_name(proc.name)}.md"
        fm = {"type": "cognitive-process", "aliases": [proc.name]}
        body = (
            f"# {proc.name}\n\n"
            f"{proc.definition}\n\n"
            f"Cognitive-process axis (independent of the knowledge dimension)."
        )
        write_note(path, fm, body)
        written.append(str(path))

    return written
