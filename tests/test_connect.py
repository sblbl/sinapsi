from sinapsi.connect import _EmbedCache, _cosine, _strip
from sinapsi.noteio import BEGIN, END


def test_cosine():
    assert _cosine([1, 0], [1, 0]) == 1.0
    assert abs(_cosine([1, 0], [0, 1])) < 1e-9
    assert _cosine([0, 0], [1, 1]) == 0.0


def test_strip_removes_frontmatter_and_markers():
    raw = f"---\na: 1\n---\n{BEGIN}\n# Title\n\nbody text\n{END}\n## Notes\nmine"
    out = _strip(raw)
    assert "a: 1" not in out
    assert BEGIN not in out and END not in out
    assert "Title" in out and "body text" in out and "mine" in out


def test_embed_cache_roundtrip(tmp_path):
    p = tmp_path / "emb.json"
    c = _EmbedCache(p)
    assert c.get("hello") is None
    c.put("hello", [0.1, 0.2, 0.3])
    c.save()
    c2 = _EmbedCache(p)
    assert c2.get("hello") == [0.1, 0.2, 0.3]
