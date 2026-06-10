"""Note IO: slugs, wikilinks, frontmatter, and idempotent writes.

The renderer never clobbers human edits. A generated note is laid out as:

    ---
    <managed + preserved frontmatter>
    ---
    <!-- sinapsi:generated:begin -->
    <generated body>
    <!-- sinapsi:generated:end -->
    <preserved trailing content, e.g. a `## Notes` section a user added>

On re-run we rewrite only the managed frontmatter keys (preserving any keys a
user added) and the region between the markers; everything after the end marker
is preserved verbatim.
"""

from __future__ import annotations

import io
import re
from pathlib import Path
from typing import Any

from ruamel.yaml import YAML

BEGIN = "<!-- sinapsi:generated:begin -->"
END = "<!-- sinapsi:generated:end -->"

_yaml = YAML()
_yaml.default_flow_style = False
_yaml.preserve_quotes = True
_yaml.width = 4096  # avoid line-wrapping long wikilink lists


# --- slugs & links ------------------------------------------------------------

def slugify(text: str, max_len: int = 80) -> str:
    """Filesystem/link-safe slug. Keeps spaces out; collapses punctuation."""
    text = text.strip()
    text = re.sub(r"[^\w\s-]", "", text, flags=re.UNICODE)
    text = re.sub(r"[\s_]+", "-", text)
    text = re.sub(r"-{2,}", "-", text).strip("-")
    return (text[:max_len] or "untitled").lower()


# Characters illegal in a filename and/or that break an Obsidian wikilink target.
_ILLEGAL = re.compile(r'[\\/:*?"<>|#^\[\]]+')


def safe_name(name: str) -> str:
    """A display name safe to use BOTH as a filename stem and a wikilink target.

    Replaces path/link-breaking characters (notably `/`, which the OS would turn
    into a directory separator) with `-`. Must be applied consistently to the
    filename and the `[[...]]` that points at it, so the link still resolves.
    """
    name = _ILLEGAL.sub("-", name)
    name = re.sub(r"\s+", " ", name).strip(" -")
    return name or "untitled"


def wikilink(target: str) -> str:
    return f"[[{target}]]"


def yaml_link_list(targets: list[str]) -> list[str]:
    """A YAML-property value list of wikilinks (each as a quoted string)."""
    return [f"[[{t}]]" for t in targets]


# --- frontmatter --------------------------------------------------------------

def _split(raw: str) -> tuple[str, str]:
    """Split a markdown file into (frontmatter_yaml, body). Body excludes fences."""
    if raw.startswith("---"):
        m = re.match(r"^---\n(.*?)\n---\n?(.*)$", raw, flags=re.DOTALL)
        if m:
            return m.group(1), m.group(2)
    return "", raw


def _load_fm(fm_text: str) -> dict[str, Any]:
    if not fm_text.strip():
        return {}
    data = _yaml.load(fm_text)
    return dict(data) if data else {}


def _dump_fm(data: dict[str, Any]) -> str:
    buf = io.StringIO()
    _yaml.dump(data, buf)
    return buf.getvalue()


def merge_frontmatter(existing: dict[str, Any], managed: dict[str, Any]) -> dict[str, Any]:
    """Managed keys overwrite; keys only the user added are preserved."""
    merged = dict(existing)
    merged.update(managed)
    return merged


# --- idempotent write ---------------------------------------------------------

def update_frontmatter(path: Path, updates: dict[str, Any]) -> bool:
    """Merge `updates` into a note's YAML frontmatter, leaving the body intact.

    Used by the semantic-linking pass to add a `related:` property without
    touching the generated block or any manual edits. Returns True if changed.
    """
    if not path.exists():
        return False
    raw = path.read_text(encoding="utf-8")
    fm_text, body = _split(raw)
    fm = _load_fm(fm_text)
    fm.update(updates)
    new_raw = "---\n" + _dump_fm(fm).rstrip("\n") + "\n---\n" + body
    if new_raw == raw:
        return False
    path.write_text(new_raw, encoding="utf-8")
    return True


def write_note(path: Path, frontmatter: dict[str, Any], body: str) -> bool:
    """Write a note idempotently. Returns True if the file changed on disk."""
    body = body.strip("\n")
    generated_block = f"{BEGIN}\n{body}\n{END}"

    preserved_fm: dict[str, Any] = {}
    trailing = ""
    if path.exists():
        old_raw = path.read_text(encoding="utf-8")
        fm_text, old_body = _split(old_raw)
        preserved_fm = _load_fm(fm_text)
        if END in old_body:
            trailing = old_body.split(END, 1)[1]
        # (if no markers found, treat the old body as fully managed/legacy)

    fm = merge_frontmatter(preserved_fm, frontmatter)
    parts = ["---", _dump_fm(fm).rstrip("\n"), "---", generated_block]
    new_raw = "\n".join(parts)
    if trailing.strip():
        new_raw += "\n" + trailing.lstrip("\n").rstrip("\n") + "\n"
    else:
        new_raw += "\n"

    if path.exists() and path.read_text(encoding="utf-8") == new_raw:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(new_raw, encoding="utf-8")
    return True
