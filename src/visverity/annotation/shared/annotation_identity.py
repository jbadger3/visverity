from __future__ import annotations

from typing import Any


def _annotation_id_value(payload: dict[str, Any], fallback: int) -> str:
    raw_value = payload.get("id")
    if isinstance(raw_value, bool):
        return str(fallback)
    if isinstance(raw_value, (int, float)):
        return str(int(raw_value))
    if isinstance(raw_value, str) and raw_value.strip():
        return raw_value.strip()
    return str(fallback)


def annotation_visibility_key(payload: dict[str, Any], fallback: int) -> str:
    raw_value = payload.get("id")
    if isinstance(raw_value, bool):
        return f"row:{fallback}"
    if isinstance(raw_value, (int, float)):
        return f"id:{int(raw_value)}"
    if isinstance(raw_value, str) and raw_value.strip():
        return f"id:{raw_value.strip()}"
    return f"row:{fallback}"


def next_annotation_id(annotations: list[dict[str, Any]]) -> int:
    max_id = 0
    for annotation in annotations:
        if not isinstance(annotation, dict):
            continue
        raw_value = annotation.get("id")
        if isinstance(raw_value, bool):
            continue
        if isinstance(raw_value, (int, float)):
            max_id = max(max_id, int(raw_value))
        elif isinstance(raw_value, str) and raw_value.strip().isdigit():
            max_id = max(max_id, int(raw_value.strip()))
    return max_id + 1
