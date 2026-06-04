from __future__ import annotations

from typing import Any

from PySide6.QtGui import QColor

from visverity.state.app_state import AppState


def default_category_color(category_id: int | None) -> QColor:
    seed = int(category_id or 0)
    hue = (seed * 53) % 360
    return QColor.fromHsv(hue, 220, 255, 220)


def normalize_category_color(raw_value: Any, category_id: int) -> str:
    if isinstance(raw_value, str) and raw_value.strip():
        parsed = QColor(raw_value.strip())
        if parsed.isValid():
            return parsed.name(QColor.NameFormat.HexRgb).upper()

    if isinstance(raw_value, list) and len(raw_value) in (3, 4):
        rgb_values = [int(value) for value in raw_value[:3] if isinstance(value, (int, float))]
        if len(rgb_values) == 3 and all(0 <= value <= 255 for value in rgb_values):
            return QColor(*rgb_values).name(QColor.NameFormat.HexRgb).upper()

    return default_category_color(category_id).name(QColor.NameFormat.HexRgb).upper()


def category_color_from_state(app_state: AppState, category_id: int | None) -> QColor:
    if category_id is not None:
        color_map = app_state.project.category_colors or {}
        raw_color = color_map.get(category_id)
        if isinstance(raw_color, str):
            parsed = QColor(raw_color)
            if parsed.isValid():
                parsed.setAlpha(220)
                return parsed
    return default_category_color(category_id)
