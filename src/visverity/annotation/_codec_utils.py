"""Private validation helpers shared by annotation format codecs."""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any

from visverity.annotation.types import BBox, RLEMask


class AnnotationCodecError(ValueError):
    """Raised when annotation data cannot be encoded or decoded."""


def mapping(value: object, field: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping) or any(not isinstance(key, str) for key in value):
        raise AnnotationCodecError(f"{field} must be an object with string keys")
    return value


def check_fields(
    value: Mapping[str, Any],
    *,
    allowed: set[str],
    required: set[str],
    context: str,
) -> None:
    missing = required - value.keys()
    unknown = value.keys() - allowed
    if missing:
        raise AnnotationCodecError(
            f"{context} is missing required fields: {sorted(missing)}"
        )
    if unknown:
        raise AnnotationCodecError(
            f"{context} has unsupported fields: {sorted(unknown)}"
        )


def number(value: object, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise AnnotationCodecError(f"{field} must be a number")
    result = float(value)
    if not math.isfinite(result):
        raise AnnotationCodecError(f"{field} must be finite")
    return result


def integer(value: object, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise AnnotationCodecError(f"{field} must be an integer")
    return value


def optional_number(value: object, field: str) -> float | None:
    return None if value is None else number(value, field)


def bbox(value: object, field: str = "bbox") -> BBox:
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        raise AnnotationCodecError(
            f"{field} must contain exactly four values (x, y, w, h)"
        )
    x, y, width, height = (number(part, field) for part in value)
    if width < 0 or height < 0:
        raise AnnotationCodecError(f"{field} width and height must not be negative")
    return (x, y, width, height)


def optional_bbox(value: object, field: str = "bbox") -> BBox | None:
    return None if value is None else bbox(value, field)


def area(value: object) -> float | None:
    result = optional_number(value, "area")
    if result is not None and result < 0:
        raise AnnotationCodecError("area must not be negative")
    return result


def iscrowd(value: object, *, coco: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if (
        coco
        and isinstance(value, int)
        and not isinstance(value, bool)
        and value in (0, 1)
    ):
        return bool(value)
    raise AnnotationCodecError(
        "iscrowd must be a boolean" if not coco else "iscrowd must be 0 or 1"
    )


def rle_size(size: object) -> tuple[int, int]:
    if not isinstance(size, (list, tuple)) or len(size) != 2:
        raise AnnotationCodecError("RLE size must be (height, width)")
    height = integer(size[0], "RLE height")
    width = integer(size[1], "RLE width")
    if height <= 0 or width <= 0:
        raise AnnotationCodecError("RLE dimensions must be positive")
    return height, width


def rle_mask(value: object) -> RLEMask:
    mask = mapping(value, "segmentation")
    check_fields(
        mask,
        allowed={"size", "counts"},
        required={"size", "counts"},
        context="RLE segmentation",
    )
    height, width = rle_size(mask["size"])
    counts = mask["counts"]
    if isinstance(counts, bytes):
        try:
            counts = counts.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise AnnotationCodecError("RLE counts bytes must be UTF-8") from exc
    if not isinstance(counts, str):
        raise AnnotationCodecError("RLE counts must be a string")
    return RLEMask(size=(height, width), counts=counts)
