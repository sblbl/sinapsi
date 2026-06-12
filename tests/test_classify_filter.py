"""The is_subject_content filter drops the book's ancillary/companion material
(digital-resource guides, quiz/video listings, front-matter) so it never becomes
a note. See classify._to_section_classification."""

from sinapsi.classify import _PieceModel, _SectionModel, _to_section_classification


def _piece(summary: str, *, content: bool, defs=None) -> _PieceModel:
    return _PieceModel(
        summary=summary,
        knowledge_code="AA",
        cognitive_process="Memory",
        rationale="—",
        definitions=defs or [],
        is_subject_content=content,
    )


def test_ancillary_pieces_are_dropped():
    model = _SectionModel(pieces=[
        _piece("Definition and Scope of Psychology", content=True, defs=["psychology"]),
        _piece("Procedure for Accessing Digital Resources", content=False, defs=["access code"]),
        _piece("Available Self-Assessment Tools", content=False, defs=["quizzes"]),
    ])
    sc = _to_section_classification(model)

    kept = [p.summary for p in sc.pieces]
    assert kept == ["Definition and Scope of Psychology"]
    # the junk pieces' definitions must not leak into the section topic union
    assert "access code" not in sc.topics
    assert "quizzes" not in sc.topics
    assert "psychology" in sc.topics


def test_subject_pieces_default_kept():
    model = _SectionModel(pieces=[_piece("Operant Conditioning", content=True)])
    assert len(_to_section_classification(model).pieces) == 1
