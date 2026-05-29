from __future__ import annotations

from visverity.annotation.shared.category_helpers import category_id_value, category_label


def test_category_id_value_parses_common_input_types() -> None:
    assert category_id_value({"id": 7}) == 7
    assert category_id_value({"id": 7.9}) == 7
    assert category_id_value({"id": " 12 "}) == 12


def test_category_id_value_rejects_invalid_input_types() -> None:
    assert category_id_value({"id": True}) is None
    assert category_id_value({"id": "abc"}) is None
    assert category_id_value({}) is None


def test_category_label_uses_trimmed_name_or_fallback() -> None:
    assert category_label({"name": " Person "}, 4) == "Person"
    assert category_label({"name": "   "}, 4) == "Category 4"
    assert category_label({}, 9) == "Category 9"
