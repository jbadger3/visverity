from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from visverity.annotation.types import Annotation


def _raw_annotation_id(annotation: Annotation | Mapping[str, Any]) -> object:
    if isinstance(annotation, Annotation):
        return annotation.id
    return annotation.get("id")


def _annotation_id_value(annotation: Annotation, fallback: int) -> str:
    raw_value = annotation.id
    if isinstance(raw_value, bool):
        return str(fallback)
    if isinstance(raw_value, (int, float)):
        return str(int(raw_value))
    if isinstance(raw_value, str) and raw_value.strip():
        return raw_value.strip()
    return str(fallback)


def annotation_visibility_key(
    annotation: Annotation | Mapping[str, Any], fallback: int
) -> str:
    raw_value = _raw_annotation_id(annotation)
    if isinstance(annotation, Annotation):
        return f"id:{annotation.id}"
    if isinstance(raw_value, bool):
        return f"row:{fallback}"
    if isinstance(raw_value, (int, float)):
        return f"id:{int(raw_value)}"
    if isinstance(raw_value, str) and raw_value.strip():
        return f"id:{raw_value.strip()}"
    return f"row:{fallback}"


def next_annotation_id(annotations: Sequence[Annotation]) -> int:
    max_id = 0
    for annotation in annotations:
        raw_value = annotation.id
        if isinstance(raw_value, bool):
            continue
        if isinstance(raw_value, (int, float)):
            max_id = max(max_id, int(raw_value))
        elif isinstance(raw_value, str) and raw_value.strip().isdigit():
            max_id = max(max_id, int(raw_value.strip()))
    return max_id + 1
