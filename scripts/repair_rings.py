"""Repair concept rings left dangling after ancillary notes were deleted.

The deleted junk sat at the TAIL of each chapter's concept ring, so the last
surviving concept now points its `ring-next` at a removed note. The Topic→Concept
model wants a wraparound ring, so we rewire each dangling tail back to the first
concept listed in its Topic's Map.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

VAULT = Path(__file__).resolve().parent.parent / "sinapsi"


def first_concept_of_topic(topic_file: Path) -> str | None:
    for line in topic_file.read_text(encoding="utf-8").splitlines():
        m = re.match(r"- \[\[([^\]]+)\]\]", line.strip())
        if m:
            return m.group(1)
    return None


def main(apply: bool) -> int:
    concept_names = {f.stem for f in (VAULT / "Concepts").glob("*.md")}
    topic_first = {f.stem: first_concept_of_topic(f)
                   for f in (VAULT / "Topics").glob("*.md")}

    fixed = 0
    for f in sorted((VAULT / "Concepts").glob("*.md")):
        text = f.read_text(encoding="utf-8")
        m = re.search(r"↻ next: \[\[([^\]]+)\]\]", text)
        if not m or m.group(1) in concept_names:
            continue  # no ring line, or it points at a surviving concept
        topic_m = re.search(r"^topic: '\[\[([^\]]+)\]\]'", text, re.M)
        if not topic_m:
            continue
        target = topic_first.get(topic_m.group(1))
        if not target or target == f.stem:
            continue  # can't resolve, or this note is itself the ring head
        print(f"  {f.stem}  →  {target}")
        if apply:
            text = text.replace(m.group(0), f"↻ next: [[{target}]]")
            # restore the frontmatter ring-next key (scrubbed when it was dangling)
            if re.search(r"^ring-next:", text, re.M) is None:
                # double-quote: a target with an apostrophe (e.g. "Descartes'
                # Mind-Body Dualism") breaks a single-quoted YAML scalar.
                text = re.sub(r"^(graph-weight:)", f'ring-next: "[[{target}]]"\n\\1',
                              text, count=1, flags=re.M)
            f.write_text(text, encoding="utf-8")
        fixed += 1

    print(f"\n{'Repaired' if apply else 'Would repair'} {fixed} ring tails.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main("--apply" in sys.argv))
