from __future__ import annotations

from visverity.annotation.shared.class_helpers import class_id_value, class_label


def test_class_id_value_parses_common_input_types() -> None:
    assert class_id_value({"id": 7}) == 7
    assert class_id_value({"id": 7.9}) == 7
    assert class_id_value({"id": " 12 "}) == 12


def test_class_id_value_rejects_invalid_input_types() -> None:
    assert class_id_value({"id": True}) is None
    assert class_id_value({"id": "abc"}) is None
    assert class_id_value({}) is None


def test_class_label_uses_trimmed_name_or_fallback() -> None:
    assert class_label({"name": " Person "}, 4) == "Person"
    assert class_label({"name": "   "}, 4) == "Class 4"
    assert class_label({}, 9) == "Class 9"
