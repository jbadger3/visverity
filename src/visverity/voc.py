"""Shared validation helpers for Pascal VOC detection datasets."""

from __future__ import annotations

import math
from pathlib import Path
from xml.etree import ElementTree as ET

from PIL import Image

from visverity.importers.base import IMAGE_EXTENSIONS


def safe_name(value: str, *, image: bool = False) -> str:
    if (
        not value
        or value in {".", ".."}
        or "/" in value
        or "\\" in value
        or ":" in value
        or any(ord(char) < 32 or ord(char) == 127 for char in value)
        or value.strip() != value
    ):
        raise ValueError(f"Unsafe VOC filename or identifier: {value!r}")
    if image and Path(value).suffix.lower() not in IMAGE_EXTENSIONS:
        raise ValueError(f"Unsupported image filename: {value!r}")
    return value


def xml_text(value: str) -> bool:
    return all(
        char in "\t\n\r"
        or 0x20 <= ord(char) <= 0xD7FF
        or 0xE000 <= ord(char) <= 0xFFFD
        or 0x10000 <= ord(char) <= 0x10FFFF
        for char in value
    )


def image_size(path: Path) -> tuple[int, int, int]:
    with Image.open(path) as image:
        image.load()
        width, height = image.size
        return width, height, len(image.getbands())


def voc_box(
    box: tuple[float, float, float, float],
    width: int,
    height: int,
    *,
    allow_fractional: bool = False,
) -> tuple[int, int, int, int]:
    x, y, w, h = box
    values = (x, y, w, h)
    if not all(math.isfinite(v) for v in values):
        raise ValueError("VOC boxes require finite coordinates")
    if not allow_fractional and not all(float(v).is_integer() for v in values):
        raise ValueError(
            "VOC boxes require finite integer pixel coordinates; fractional boxes cannot be exported"
        )
    if x < 0 or y < 0 or w <= 0 or h <= 0 or x + w > width or y + h > height:
        raise ValueError(f"Box {box!r} is outside image bounds {width}x{height}")
    return math.floor(x) + 1, math.floor(y) + 1, math.ceil(x + w), math.ceil(y + h)


def children(element: ET.Element, allowed: set[str], context: str) -> None:
    if element.attrib:
        raise ValueError(f"{context}: XML attributes are not supported")
    for child in element:
        if child.tag not in allowed:
            raise ValueError(f"{context}: unsupported field {child.tag!r}")


def one(element: ET.Element, name: str, *, required: bool = True) -> ET.Element | None:
    matches = element.findall(name)
    if len(matches) > 1 or (required and not matches):
        raise ValueError(f"{element.tag}: expected exactly one {name}")
    return matches[0] if matches else None


def text(element: ET.Element, name: str, *, required: bool = True) -> str | None:
    node = one(element, name, required=required)
    if node is None:
        return None
    if node.attrib or len(node) or not node.text or not node.text.strip():
        raise ValueError(f"{element.tag}: invalid {name}")
    return node.text.strip()


def integer(element: ET.Element, name: str) -> int:
    value = text(element, name)
    try:
        assert value is not None
        return int(value)
    except ValueError as exc:
        raise ValueError(f"{element.tag}: {name} must be an integer") from exc
