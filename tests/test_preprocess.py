from sinapsi.preprocess import (
    _BACKMATTER, _CHAPTER, _CHAPTER_TITLE, _PAGENUM, _chunk,
    _detect_chapters_by_heading, _normalize, _repeated_marginals,
)


def test_pagenum_matches_numbers_not_content():
    assert _PAGENUM.match("12")
    assert _PAGENUM.match("Pag. 340")
    assert _PAGENUM.match("12 / 340")
    assert not _PAGENUM.match("Capitolo 3")
    assert not _PAGENUM.match("ATP is the energy currency")


def test_chapter_title_vs_frontmatter():
    assert _CHAPTER_TITLE.match("Chapter 1: The Nature of Psychology")
    assert _CHAPTER_TITLE.match("12 Memory")           # numbered
    assert not _CHAPTER_TITLE.match("Preface")
    assert not _CHAPTER_TITLE.match("Contents")
    assert not _CHAPTER_TITLE.match("About the Authors")


def test_backmatter_detection():
    assert _BACKMATTER.match("Index")
    assert _BACKMATTER.match("Bibliography")
    assert _BACKMATTER.match("Glossary")
    assert _BACKMATTER.match("References")
    assert not _BACKMATTER.match("Chapter 5: Memory")


def test_repeated_marginals_flags_recurring_headers():
    pages = [["Introduction to Psychology", "content A", "5"],
             ["Introduction to Psychology", "content B", "6"],
             ["Introduction to Psychology", "content C", "7"]]
    marg = _repeated_marginals(pages, frac=0.4)
    assert _normalize("Introduction to Psychology") in marg
    assert _normalize("content A") not in marg


def test_heading_fallback_chapters_and_chunk():
    cleaned = ["Capitolo 1\nintro text", "more text", "Capitolo 2\nsecond"]
    chapters = _detect_chapters_by_heading(cleaned)
    assert [c.title for c in chapters] == ["Capitolo 1", "Capitolo 2"]
    assert chapters[0].start_page == 1 and chapters[0].end_page == 2
    chunks = _chunk(cleaned, chapters, max_chars=1000)
    assert chunks and chunks[0].chapter == "Capitolo 1"
