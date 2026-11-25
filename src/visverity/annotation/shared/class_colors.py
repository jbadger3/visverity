from __future__ import annotations

from functools import lru_cache
from typing import Any, TYPE_CHECKING

import colorcet
from PySide6.QtGui import QColor

from visverity.services.settings import settings_defaults as defaults

if TYPE_CHECKING:
    from visverity.state.app_state import AppState


@lru_cache(maxsize=len(defaults.COLOR_PALETTES))
def palette_colors(palette_name: str = defaults.COLOR_PALETTE) -> tuple[str, ...]:
    if palette_name not in defaults.COLOR_PALETTES:
        raise ValueError(f"Unsupported color palette: {palette_name}")
    return tuple(
        color.upper() for color in colorcet.palette[palette_name.replace("-", "_")]
    )


def default_class_color(
    class_id: int | None,
    palette_name: str = defaults.COLOR_PALETTE,
) -> QColor:
    colors = palette_colors(palette_name)
    index = max(int(class_id or 0) - 1, 0) % len(colors)
    color = QColor(colors[index])
    color.setAlpha(220)
    return color


def normalize_class_color(
    raw_value: Any,
    class_id: int,
    palette_name: str = defaults.COLOR_PALETTE,
) -> str:
    if isinstance(raw_value, str) and raw_value.strip():
        parsed = QColor(raw_value.strip())
        if parsed.isValid():
            return parsed.name(QColor.NameFormat.HexRgb).upper()

    if isinstance(raw_value, list) and len(raw_value) in (3, 4):
        rgb_values = [
            int(value) for value in raw_value[:3] if isinstance(value, (int, float))
        ]
        if len(rgb_values) == 3 and all(0 <= value <= 255 for value in rgb_values):
            return QColor(*rgb_values).name(QColor.NameFormat.HexRgb).upper()

    return (
        default_class_color(class_id, palette_name)
        .name(QColor.NameFormat.HexRgb)
        .upper()
    )


def class_color_from_state(app_state: AppState, class_id: int | None) -> QColor:
    if class_id is not None:
        color_map = app_state.project.class_colors or {}
        raw_color = color_map.get(class_id)
        if isinstance(raw_color, str):
            parsed = QColor(raw_color)
            if parsed.isValid():
                parsed.setAlpha(220)
                return parsed
    return default_class_color(class_id, app_state.viewport.color_palette)
