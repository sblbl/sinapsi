"""Add the central per-file Source hub to a vault rendered before it existed.

A Source node (the book/paper title) ties all of a file's chapter Topics into
one hub, so it becomes the central node of the graph and keeps multiple ingested
files clustered apart. This script back-fills that node for the existing vault
without re-ingesting (no API cost): it writes the Source note, adds a `source:`
backlink to each Topic, and patches the Obsidian graph view.

The book title can't be recovered from the existing notes (older Topics never
stored it), so it's the BOOK_TITLE constant below — override with --title="...".

Run with --apply to write; default is a dry run that only reports. Idempotent:
re-running after --apply reports zero changes.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

# Make the package importable when not installed editable (repo-root run).
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from sinapsi.noteio import safe_name, update_frontmatter, wikilink, write_note, yaml_link_list
from sinapsi.render import prettify

VAULT = Path(__file__).resolve().parent.parent / "sinapsi"

# Not recoverable from disk — supply the source file's title here (or via --title).
BOOK_TITLE = "ATKINSON & HILGARD'S INTRODUCTION TO PSYCHOLOGY"

SOURCE_COLOR_GROUP = {"query": "path:Sources", "color": {"a": 1, "rgb": 0xF5B301}}


def _chapter_order(path: Path) -> tuple[int, str]:
    """Sort key: by the chapter number in the filename, else alphabetical tail."""
    m = re.match(r"\s*chapter\s*(\d+)", path.stem, re.I)
    return (int(m.group(1)) if m else 10_000, path.stem.lower())


def patch_graph_view(apply: bool) -> bool:
    """Add the gold Sources color group + search term to .obsidian/graph.json."""
    path = VAULT / ".obsidian" / "graph.json"
    if not path.exists():
        print("  graph.json: not found (skip)")
        return False
    cfg = json.loads(path.read_text(encoding="utf-8"))
    groups = cfg.get("colorGroups", [])
    has_group = any(g.get("query") == "path:Sources" for g in groups)
    search = cfg.get("search", "")
    has_search = "path:Sources" in search
    if has_group and has_search:
        print("  graph.json: already patched")
        return False
    print("  graph.json: add gold Sources color group + search term")
    if apply:
        if not has_group:
            cfg["colorGroups"] = [SOURCE_COLOR_GROUP] + groups
        if not has_search:
            cfg["search"] = ("path:Sources OR " + search) if search else "path:Sources"
        path.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
    return True


def main(apply: bool, title: str) -> int:
    topics_dir = VAULT / "Topics"
    topics = sorted(topics_dir.glob("*.md"), key=_chapter_order)
    if not topics:
        print(f"No Topics found in {topics_dir}")
        return 1

    topic_names = [p.stem for p in topics]
    src_stem = safe_name(prettify(title))

    print(f"Source hub: Sources/{src_stem}.md  ({len(topic_names)} chapters)")
    source_path = VAULT / "Sources" / f"{src_stem}.md"
    fm = {
        "type": "source",
        "title": title,
        "chapters": len(topic_names),
        "graph-weight": 8.0,
        "chapters-list": yaml_link_list(topic_names),
    }
    body = [f"# {title}", "", "## Chapters", ""] + [f"- [[{t}]]" for t in topic_names]

    if apply:
        source_path.parent.mkdir(parents=True, exist_ok=True)
        wrote = write_note(source_path, fm, "\n".join(body).strip())
        print(f"  {'wrote' if wrote else 'unchanged'} {source_path.name}")

    backlinked = 0
    for p in topics:
        if src_stem == p.stem:
            continue  # don't self-link if a Topic happens to share the title
        print(f"  backlink: {p.stem}  →  [[{src_stem}]]")
        if apply and update_frontmatter(p, {"source": wikilink(src_stem),
                                            "source-title": title}):
            backlinked += 1

    patch_graph_view(apply)

    if apply:
        print(f"\nDone: Source hub + {backlinked} Topic backlinks written.")
    else:
        print(f"\nDry run: would link {len(topic_names)} chapters to [[{src_stem}]]. "
              "Re-run with --apply to write.")
    return 0


if __name__ == "__main__":
    title = BOOK_TITLE
    for arg in sys.argv[1:]:
        if arg.startswith("--title="):
            title = arg.split("=", 1)[1]
    raise SystemExit(main("--apply" in sys.argv, title))
