"""Semantic linking — RAG-style `related:` edges from vector similarity.

A separate pass over an already-rendered vault: embed each note (Gemini
`gemini-embedding-001`), then for every note write a `related:` frontmatter
property linking its nearest neighbours by cosine similarity. These are the
*semantic* edges (distinct from the structural `topics:`/`knowledge-types:`
links), so the graph reflects meaning, not just hierarchy.

Embeddings are cached by content hash (`<vault>/.sinapsi/embeddings-cache.json`)
so re-running after an edit or a threshold change only re-embeds changed notes.
Only frontmatter is touched (via noteio.update_frontmatter) — generated bodies
and manual edits are preserved.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from .config import Config
from .noteio import BEGIN, END, update_frontmatter, yaml_link_list

_FM = re.compile(r"^---\n.*?\n---\n", re.DOTALL)
_EMBED_MODEL = "gemini-embedding-001"
_DIM = 768
_BATCH = 100


@dataclass
class ConnectReport:
    notes: int = 0
    embedded: int = 0
    cache_hits: int = 0
    links_written: int = 0
    notes_linked: int = 0
    scopes: list[str] = field(default_factory=list)

    def summary(self) -> str:
        return "\n".join([
            f"Semantic linking ({', '.join(self.scopes)})",
            f"  notes: {self.notes}",
            f"  embedded: {self.embedded} (cache hits: {self.cache_hits})",
            f"  notes given related-links: {self.notes_linked}",
            f"  total related-links written: {self.links_written}",
        ])


@dataclass
class _Note:
    path: Path
    name: str          # wikilink target (filename stem)
    text: str          # text fed to the embedder
    scope: str = ""    # which layer it belongs to (links stay within a scope)


def _strip(raw: str) -> str:
    """Remove frontmatter and the generated markers, keep readable body text."""
    body = _FM.sub("", raw)
    body = body.replace(BEGIN, "").replace(END, "")
    return re.sub(r"\s+", " ", body).strip()


def _gather(config: Config, scopes: list[str]) -> list[_Note]:
    dirs = {
        "topics": config.vault.topics_dir,
        "definitions": config.vault.definitions_dir,
        "concepts": config.vault.concepts_dir,
        "figures": config.vault.figures_dir,
    }
    notes: list[_Note] = []
    for scope in scopes:
        d = dirs.get(scope)
        if not d or not d.exists():
            continue
        for p in sorted(d.glob("*.md")):
            raw = p.read_text(encoding="utf-8")
            text = f"{p.stem}. {_strip(raw)}".strip()
            notes.append(_Note(path=p, name=p.stem, text=text, scope=scope))
    return notes


class _EmbedCache:
    def __init__(self, path: Path):
        self.path = path
        self.data: dict[str, list[float]] = {}
        self._dirty = False
        if path.exists():
            try:
                self.data = json.loads(path.read_text(encoding="utf-8"))
            except Exception:
                self.data = {}

    @staticmethod
    def key(text: str) -> str:
        return hashlib.sha256(f"{_EMBED_MODEL}:{_DIM}:{text}".encode("utf-8")).hexdigest()

    def get(self, text: str):
        return self.data.get(self.key(text))

    def put(self, text: str, vec: list[float]) -> None:
        self.data[self.key(text)] = vec
        self._dirty = True

    def save(self) -> None:
        if not self._dirty:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.data), encoding="utf-8")


def _cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


class SemanticLinker:
    def __init__(self, config: Config, client=None):
        from google import genai
        self.config = config
        if client is not None:
            self.client = client
        else:
            api_key = os.environ.get("GEMINI_API_KEY")
            if not api_key:
                raise RuntimeError("GEMINI_API_KEY is not set (needed for embeddings).")
            self.client = genai.Client(api_key=api_key)

    def _embed(self, texts: list[str]) -> list[list[float]]:
        from google.genai import types
        out: list[list[float]] = []
        for i in range(0, len(texts), _BATCH):
            chunk = texts[i:i + _BATCH]
            resp = self.client.models.embed_content(
                model=_EMBED_MODEL,
                contents=chunk,
                config=types.EmbedContentConfig(
                    task_type="SEMANTIC_SIMILARITY", output_dimensionality=_DIM),
            )
            out.extend(e.values for e in resp.embeddings)
        return out

    def run(self, scopes: list[str], *, threshold: float = 0.80,
            top_k: int = 6) -> ConnectReport:
        report = ConnectReport(scopes=scopes)
        notes = _gather(self.config, scopes)
        report.notes = len(notes)
        if not notes:
            return report

        cache = _EmbedCache(self.config.vault.root / ".sinapsi" / "embeddings-cache.json")
        vectors: list[list[float]] = [None] * len(notes)  # type: ignore
        missing_idx, missing_text = [], []
        for i, n in enumerate(notes):
            cached = cache.get(n.text)
            if cached is not None:
                vectors[i] = cached
                report.cache_hits += 1
            else:
                missing_idx.append(i)
                missing_text.append(n.text)
        if missing_text:
            fresh = self._embed(missing_text)
            for idx, vec in zip(missing_idx, fresh):
                vectors[idx] = vec
                cache.put(notes[idx].text, vec)
                report.embedded += 1
        cache.save()

        # Nearest neighbours per note (cosine, top-K above threshold).
        for i, n in enumerate(notes):
            sims = []
            for j, m in enumerate(notes):
                if i == j or m.scope != n.scope:   # links stay within a layer
                    continue
                s = _cosine(vectors[i], vectors[j])
                if s >= threshold:
                    sims.append((s, m.name))
            sims.sort(reverse=True)
            related = [name for _, name in sims[:top_k]]
            if related:
                update_frontmatter(n.path, {"related": yaml_link_list(related)})
                report.notes_linked += 1
                report.links_written += len(related)
        return report
