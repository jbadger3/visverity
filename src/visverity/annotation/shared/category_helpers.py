from __future__ import annotations

from typing import Any


def category_id_value(payload: dict[str, Any]) -> int | None:
    raw_value = payload.get("id")
    if isinstance(raw_value, bool):
        return None
    if isinstance(raw_value, int):
        return raw_value
    if isinstance(raw_value, float):
        return int(raw_value)
    if isinstance(raw_value, str):
        stripped = raw_value.strip()
        if stripped.isdigit():
            return int(stripped)
    return None


def category_label(payload: dict[str, Any], category_id: int) -> str:
    raw_name = payload.get("name")
    if isinstance(raw_name, str) and raw_name.strip():
        return raw_name.strip()
    return f"Category {category_id}"
