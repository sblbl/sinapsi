from sinapsi import taxonomy as tax


def test_counts():
    # The spec's prose says "twelve leaf subcategories / 22 hubs", but it only
    # lists eleven leaf codes (AA, AB, BA, BB, BC, CA, CB, CC, DA, DB, DC) — the
    # canonical Anderson & Krathwohl knowledge dimension. So the real totals are
    # 4 categories + 11 leaves + 6 processes = 21 seeded hubs.
    assert len(tax.CATEGORIES) == 4
    assert len(tax.LEAVES) == 11
    assert len(tax.COGNITIVE_PROCESSES) == 6
    assert len(tax.CATEGORIES) + len(tax.LEAVES) + len(tax.COGNITIVE_PROCESSES) == 21


def test_every_leaf_has_a_real_parent():
    for leaf in tax.LEAVES.values():
        assert leaf.parent in tax.CATEGORIES


def test_codes_are_two_letters_under_their_category():
    for code, leaf in tax.LEAVES.items():
        assert len(code) == 2
        assert code[0] == leaf.parent


def test_category_of():
    assert tax.category_of("AB") == "A"
    assert tax.category_of("CC") == "C"
