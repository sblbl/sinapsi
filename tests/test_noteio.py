from sinapsi import noteio


def test_slugify():
    assert noteio.slugify("ATP & Metabolismo!") == "atp-metabolismo"
    assert noteio.slugify("   ") == "untitled"


def test_write_is_idempotent(tmp_path):
    p = tmp_path / "note.md"
    fm = {"type": "content", "knowledge-types": ["[[AB]]"]}
    assert noteio.write_note(p, fm, "# Title\n\nbody") is True
    # second identical write is a no-op
    assert noteio.write_note(p, fm, "# Title\n\nbody") is False


def test_preserves_trailing_user_content(tmp_path):
    p = tmp_path / "note.md"
    noteio.write_note(p, {"type": "content"}, "generated body")
    # user appends their own section after the generated block
    raw = p.read_text()
    raw += "\n## My Notes\nhand-written, keep me\n"
    p.write_text(raw)
    # re-run with changed generated body
    noteio.write_note(p, {"type": "content"}, "regenerated body")
    out = p.read_text()
    assert "regenerated body" in out
    assert "## My Notes" in out
    assert "hand-written, keep me" in out


def test_preserves_user_frontmatter_keys(tmp_path):
    p = tmp_path / "note.md"
    noteio.write_note(p, {"type": "content"}, "body")
    raw = p.read_text().replace("type: content", "type: content\nrating: 5")
    p.write_text(raw)
    noteio.write_note(p, {"type": "content", "page-range": "1-2"}, "body2")
    out = p.read_text()
    assert "rating: 5" in out          # user key preserved
    assert "page-range: 1-2" in out    # managed key written
