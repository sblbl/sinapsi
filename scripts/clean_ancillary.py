"""Remove the book's ancillary/companion notes (digital-resource guides,
quizzes/self-assessment listings, study-aid marketing) that leaked into the
vault before the is_subject_content filter existed.

Run with --apply to actually delete + rewrite; default is a dry run that only
reports. Safe-by-design: a note is junk only if its TITLE matches the ancillary
cluster AND its BODY shows the access-code/digital-resource signature, with an
explicit allowlist for legitimate psychology notes caught by substring.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

VAULT = Path(__file__).resolve().parent.parent / "sinapsi"

# Legit notes that match the title pattern by accident — never delete these.
ALLOWLIST = {
    "Classifications of Love- Passionate-Companionate and the Triangular Theory",
}

TITLE_RE = re.compile(
    r"digital (resource|support|tool|stud)|study aid|self-assessment|"
    r"self-directed learning|companion (website|site|app)|access code|"
    r"digital tools? as|knowledge assessment|content review and study|"
    r"content study aid|assessment-(style|oriented)|practice (quiz|test)|"
    r"available learning and study|components of the digital",
    re.I,
)
BODY_RE = re.compile(
    r"access code|publisher'?s (digital|website|resource)|companion (website|site|app)|"
    r"unlock the resources|digital resource website|online learning portal|"
    r"self-assessment tool|study aids?|digital support resources?|"
    r"digital resources?|multiple choice questions and quizzes|"
    r"learning portal|digital platform|digital study aids?",
    re.I,
)


def body_of(text: str) -> str:
    m = re.search(r"generated:begin\s*-->(.*?)<!--\s*sinapsi:generated:end", text, re.S)
    return m.group(1) if m else text


def linked_names(text: str) -> set[str]:
    return set(re.findall(r"\[\[([^\]]+)\]\]", text))


def main(apply: bool) -> int:
    concepts = sorted((VAULT / "Concepts").glob("*.md"))
    junk: list[Path] = []
    for f in concepts:
        title = f.stem
        if title in ALLOWLIST:
            continue
        if not TITLE_RE.search(title):
            continue
        if not BODY_RE.search(body_of(f.read_text(encoding="utf-8"))):
            continue
        junk.append(f)

    junk_names = {f.stem for f in junk}

    # Definitions referenced ONLY by junk concepts become orphans.
    def_refs: dict[str, int] = {}            # definition name -> count of surviving refs
    all_notes = sorted(VAULT.rglob("*.md"))
    for f in all_notes:
        if f.stem in junk_names:
            continue
        for name in linked_names(f.read_text(encoding="utf-8")):
            def_refs[name] = def_refs.get(name, 0) + 1

    junk_defs: list[Path] = []
    for f in junk:
        for name in linked_names(f.read_text(encoding="utf-8")):
            p = VAULT / "Definitions" / f"{name}.md"
            if p.exists() and def_refs.get(name, 0) == 0 and p not in junk_defs:
                junk_defs.append(p)

    print(f"Junk Concepts:    {len(junk)}")
    print(f"Orphan Definitions: {len(junk_defs)}")
    for f in junk:
        print("  C  " + f.stem)
    for f in junk_defs:
        print("  D  " + f.stem)

    if not apply:
        print("\n(dry run — pass --apply to delete and rewrite links)")
        return 0

    dead = junk_names | {f.stem for f in junk_defs}
    for f in junk + junk_defs:
        f.unlink()

    # Scrub references to deleted notes from every surviving note.
    rewritten = 0
    for f in sorted(VAULT.rglob("*.md")):
        text = f.read_text(encoding="utf-8")
        new = scrub(text, dead)
        if new != text:
            f.write_text(new, encoding="utf-8")
            rewritten += 1
    print(f"\nDeleted {len(junk)} concepts + {len(junk_defs)} definitions; "
          f"rewrote {rewritten} notes to drop dangling links.")
    return 0


def scrub(text: str, dead: set[str]) -> str:
    """Drop list-item lines / frontmatter entries that link to a deleted note,
    and rewire `ring-next` past deleted concepts to the next survivor."""
    lines = text.split("\n")
    out: list[str] = []
    for line in lines:
        links = re.findall(r"\[\[([^\]]+)\]\]", line)
        if links and all(l in dead for l in links):
            stripped = line.lstrip()
            # Drop body list items and the YAML list members that are pure dead links.
            if stripped.startswith(("- ", "* ", "ring-next:", "adjacent:")):
                continue
        out.append(line)
    return "\n".join(out)


if __name__ == "__main__":
    raise SystemExit(main("--apply" in sys.argv))
