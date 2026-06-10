from pathlib import Path

from sinapsi.config import Config, VaultLayout
from sinapsi.hubs import HubResolver
from sinapsi.noteio import write_note, _load_fm, _split
from sinapsi.pipeline import _tier_definitions
from sinapsi.render import Renderer


def _cfg(tmp_path) -> Config:
    return Config(vault=VaultLayout(root=tmp_path))


def _level(path: Path) -> int:
    return _load_fm(_split(path.read_text())[0]).get("definition-level")


def test_tier_definitions_by_content(tmp_path):
    cfg = _cfg(tmp_path)
    ddir = cfg.vault.definitions_dir
    ddir.mkdir(parents=True)
    write_note(ddir / "ATP.md", {"type": "definition"}, "# ATP")                       # empty
    write_note(ddir / "Glicolisi.md", {"type": "definition"}, "# Glicolisi\n\nLa glicolisi è…")  # compiled
    write_note(ddir / "NADH.md", {"type": "definition"}, "# NADH")
    p = ddir / "NADH.md"
    p.write_text(p.read_text() + "\n## My notes\nhand-written\n")                       # enriched

    n1, n2 = _tier_definitions(cfg)
    assert _level(ddir / "Glicolisi.md") == 1
    assert _level(ddir / "NADH.md") == 1
    assert _level(ddir / "ATP.md") == 2
    assert (n1, n2) == (2, 1)


def test_render_definition_writes_body(tmp_path):
    cfg = _cfg(tmp_path)
    ddir = cfg.vault.definitions_dir
    ddir.mkdir(parents=True)
    write_note(ddir / "ATP.md", {"type": "definition", "graph-weight": 0.25}, "# ATP")  # stub

    r = Renderer(cfg, HubResolver(cfg))
    assert r.render_definition("ATP", "L'ATP è la moneta energetica della cellula.")
    body = (ddir / "ATP.md").read_text()
    assert "moneta energetica" in body
    assert _load_fm(_split(body)[0])["type"] == "definition"   # frontmatter preserved

    _tier_definitions(cfg)
    assert _level(ddir / "ATP.md") == 1
