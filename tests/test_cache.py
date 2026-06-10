from pathlib import Path

from sinapsi.cache import (
    ClassificationCache, figure_key, section_key,
)
from sinapsi.models import (
    AtomicPiece, FigureClassification, GraphEdge, GraphNode,
    SectionClassification,
)


def test_keys_are_sensitive_to_inputs():
    assert section_key("claude", "m1", "x") != section_key("claude", "m2", "x")
    assert section_key("claude", "m1", "x") != section_key("gemini", "m1", "x")
    assert section_key("claude", "m1", "x") == section_key("claude", "m1", "x")
    assert figure_key("c", "m", b"img", "cap", "ctx") != figure_key("c", "m", b"IMG", "cap", "ctx")


def test_section_roundtrip(tmp_path):
    p = tmp_path / "cache.json"
    c = ClassificationCache(p)
    sc = SectionClassification(
        pieces=[AtomicPiece("s", "AB", "Understanding", "why")],
        topics=["ATP", "Glicolisi"],
    )
    k = section_key("claude", "m", "text")
    c.put_section(k, sc)
    c.save()

    c2 = ClassificationCache(p)
    got = c2.get_section(k)
    assert got is not None
    assert got.topics == ["ATP", "Glicolisi"]
    assert got.pieces[0].knowledge_code == "AB"
    assert c2.get_section(section_key("claude", "m", "other")) is None


def test_figure_roundtrip(tmp_path):
    p = tmp_path / "cache.json"
    c = ClassificationCache(p)
    fc = FigureClassification(
        diagram_kind="cyclic-flow", knowledge_codes=["BC"],
        cognitive_processes=["Understanding"], depicts=["Krebs"],
        alt_text="alt", caption="cap", low_confidence=False,
        nodes=[GraphNode("a", "A")], edges=[GraphEdge("a", "b", "to")],
    )
    k = figure_key("claude", "m", b"bytes", "cap", "ctx")
    c.put_figure(k, fc)
    c.save()

    got = ClassificationCache(p).get_figure(k)
    assert got is not None
    assert got.diagram_kind == "cyclic-flow"
    assert got.nodes[0].label == "A"
    assert got.edges[0].target == "b"


def test_disabled_cache_never_hits(tmp_path):
    p = tmp_path / "cache.json"
    c = ClassificationCache(p, enabled=False)
    c.put_section(section_key("c", "m", "t"), SectionClassification())
    c.save()
    assert not p.exists()
    assert ClassificationCache(p, enabled=False).get_section(section_key("c", "m", "t")) is None
