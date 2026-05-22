from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

import numpy as np
from PySide6.QtWidgets import QMainWindow

from visverity.projects.recent_projects_controller import RecentProjectsController
from visverity.app_state import AppState


@dataclass(slots=True)
class AppContext:
    """Shared wiring container for app-level dependencies and callbacks."""

    window: QMainWindow
    app_state: AppState
    recent_projects: RecentProjectsController
    new_project_dialog_factory: Callable[[QMainWindow], Any]

    render_selected_image: Callable[[Path | None], None]
    update_selected_image: Callable[[Path | None], None]
    refresh_annotation_visibility: Callable[[], None]
    refresh_category_hotkeys: Callable[[], None]
    image_list_controller: Callable[[], Any]
    categories_list_controller: Callable[[], Any]
    modalities_list_controller: Callable[[], Any]
    annotations_list_controller: Callable[[], Any]
    set_categories_in_state: Callable[[list[dict[str, Any]]], None]
    set_modalities_in_state: Callable[[list[str]], None]
    on_annotation_selected: Callable[[str | None], None]
    on_bbox_geometry_changed: Callable[
        [str, tuple[float, float, float, float], tuple[float, float, float, float]],
        None,
    ]
    can_edit_mask: Callable[[], bool]
    on_mask_brushed: Callable[[str | None, np.ndarray | None, np.ndarray], str | None]
    on_mask_erased: Callable[[str, np.ndarray, np.ndarray], None]
    clear_undo_history: Callable[[], None]
    save_window_settings: Callable[[], None]
    shutdown_annotation_cache_executor: Callable[[], None]
    apply_default_splitter_sizes: Callable[[], None]