from __future__ import annotations

import sys
from functools import partial
from pathlib import Path
from typing import Any

import numpy as np
from PySide6.QtCore import (
    QTimer,
)
from PySide6.QtWidgets import (
    QApplication,
    QMainWindow,
    QMenu,
)

from simplylabel.app_context import AppContext
from simplylabel.annotation_cache_service import (
    _shutdown_annotation_cache_executor,
)
from simplylabel.controllers import annotation_controller as annotation_controller_module
from simplylabel.controllers import category_controller as category_controller_module
from simplylabel.controllers import project_controller as project_controller_module
from simplylabel.ui.annotation_view import AnnotationView
from simplylabel.ui.dialogs import NewProjectDialog
from simplylabel.ui.list_controllers import (
    AnnotationListController,
    CategoryListController,
    ImageListController,
    ModalityListController,
)
from simplylabel.ui import ui_initialization as ui_initialization_module
from simplylabel.ui import settings_binding as settings_binding_module
from simplylabel.ui import toolbars as ui_toolbars_module
from simplylabel.project import Project
from simplylabel.recent_projects import RecentProjectsManager
import simplylabel.resources_rc  # noqa: F401  registers bundled Qt resources
from simplylabel.state import AppState
from simplylabel.undo_manager import UndoManager


IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".bmp", ".tif", ".tiff", ".webp"}

SETTINGS_SHOW_CATEGORY_NAMES = "display/show_category_names"
SETTINGS_SHOW_ANNOTATION_IDS = "display/show_annotation_ids"
SETTINGS_MARKER_OPACITY = "display/marker_opacity"
SETTINGS_WINDOW_WIDTH = "window/width"
SETTINGS_WINDOW_HEIGHT = "window/height"
SETTINGS_BRUSH_SIZE = "tools/brush_size"
SETTINGS_ERASER_SIZE = "tools/eraser_size"
SETTINGS_SAM_MODEL = "tools/sam_model"
SETTINGS_SAM_INPUT_MODE = "tools/sam_input_mode"
SETTINGS_SAM_PROMPT = "tools/sam_prompt"

SAM_MODEL_OPTIONS = ("SAM 2", "SAM 2.1", "SAM 3")




def _update_selected_image(window: QMainWindow, app_state: AppState, image_path: Path | None) -> None:
    annotation_controller_module._update_selected_image(
        window,
        app_state,
        image_path,
        refresh_annotation_visibility=_refresh_annotation_visibility,
    )


def _render_selected_image(window: QMainWindow, image_path: Path | None) -> None:
    annotation_controller_module._render_selected_image(window, image_path)


def _ensure_image_list_controller(window: QMainWindow, app_state: AppState) -> ImageListController:
    return ui_initialization_module.ensure_image_list_controller(
        window,
        app_state,
        on_selection_changed=partial(_update_selected_image, window, app_state),
    )


def _ensure_categories_list_controller(window: QMainWindow, app_state: AppState) -> CategoryListController:
    return ui_initialization_module.ensure_categories_list_controller(
        window,
        app_state,
        on_visibility_changed=partial(_on_category_visibility_changed, window, app_state),
        on_name_changed=partial(_on_category_name_changed, window, app_state),
        on_color_changed=partial(_on_category_color_changed, window, app_state),
    )


def _ensure_modalities_list_controller(window: QMainWindow, app_state: AppState) -> ModalityListController:
    return ui_initialization_module.ensure_modalities_list_controller(
        window,
        app_state,
        on_visibility_changed=partial(_on_modality_visibility_changed, window, app_state),
    )


def _ensure_annotations_list_controller(window: QMainWindow) -> AnnotationListController:
    app_state = getattr(window, "app_state", None)
    return ui_initialization_module.ensure_annotations_list_controller(
        window,
        AppState,
        on_visibility_changed=partial(_on_annotation_visibility_changed, window, app_state),
        on_selection_changed=partial(_on_annotation_selected, window, app_state),
    )


def _apply_categories_and_refresh(
    window: QMainWindow,
    app_state: AppState,
    categories: list[dict[str, Any]],
) -> None:
    category_controller_module._apply_categories_and_refresh(
        window,
        app_state,
        categories,
        set_categories_in_state=_set_categories_in_state,
        refresh_annotation_visibility=_refresh_annotation_visibility,
    )


def _set_categories_in_state(
    window: QMainWindow,
    app_state: AppState,
    categories: list[dict[str, Any]],
) -> None:
    category_controller_module._set_categories_in_state(
        window,
        app_state,
        categories,
        ensure_categories_list_controller=_ensure_categories_list_controller,
        update_remove_category_button_state=_update_remove_category_button_state,
    )


def _next_category_id(categories: list[dict[str, Any]]) -> int:
    return category_controller_module._next_category_id(categories)


def _visible_annotations_for_selected_image(app_state: AppState) -> list[tuple[str, dict[str, Any]]]:
    return annotation_controller_module._visible_annotations_for_selected_image(app_state)


def _refresh_annotation_visibility(window: QMainWindow, app_state: AppState) -> None:
    annotation_controller_module._refresh_annotation_visibility(
        window,
        app_state,
        ensure_annotations_list_controller=_ensure_annotations_list_controller,
    )


def _on_category_visibility_changed(
    window: QMainWindow,
    app_state: AppState,
    category_id: int,
    visible: bool,
) -> None:
    category_controller_module._on_category_visibility_changed(
        window,
        app_state,
        category_id,
        visible,
        refresh_annotation_visibility=_refresh_annotation_visibility,
    )


def _on_category_color_changed(
    window: QMainWindow,
    app_state: AppState,
    category_id: int,
    color_hex: str,
) -> None:
    category_controller_module._on_category_color_changed(
        window,
        app_state,
        category_id,
        color_hex,
        refresh_annotation_visibility=_refresh_annotation_visibility,
    )


def _on_category_name_changed(
    window: QMainWindow,
    app_state: AppState,
    category_id: int,
    name: str,
) -> None:
    category_controller_module._on_category_name_changed(
        window,
        app_state,
        category_id,
        name,
        refresh_annotation_visibility=_refresh_annotation_visibility,
    )


def _on_annotation_visibility_changed(
    window: QMainWindow,
    app_state: AppState,
    annotation_key: str,
    visible: bool,
) -> None:
    annotation_controller_module._on_annotation_visibility_changed(
        window,
        app_state,
        annotation_key,
        visible,
        refresh_annotation_visibility=_refresh_annotation_visibility,
    )


def _set_modalities_in_state(
    window: QMainWindow,
    app_state: AppState,
    modalities: list[str],
) -> None:
    annotation_controller_module._set_modalities_in_state(
        window,
        app_state,
        modalities,
        ensure_modalities_list_controller=_ensure_modalities_list_controller,
    )


def _on_modality_visibility_changed(
    window: QMainWindow,
    app_state: AppState,
    modality: str,
    visible: bool,
) -> None:
    annotation_controller_module._on_modality_visibility_changed(
        window,
        app_state,
        modality,
        visible,
        refresh_annotation_visibility=_refresh_annotation_visibility,
    )


def _on_annotation_selected(
    window: QMainWindow,
    app_state: AppState,
    annotation_key: str | None,
) -> None:
    annotation_controller_module._on_annotation_selected(
        window,
        app_state,
        annotation_key,
        refresh_annotation_visibility=_refresh_annotation_visibility,
    )


def _allow_mask_tool_action(window: QMainWindow, show_popup: bool = True) -> bool:
    return annotation_controller_module._allow_mask_tool_action(
        window,
        ensure_annotations_list_controller=_ensure_annotations_list_controller,
        show_popup=show_popup,
    )


def _find_selected_annotation_index(
    app_state: AppState,
    annotation_key: str,
) -> int | None:
    return annotation_controller_module._find_selected_annotation_index(app_state, annotation_key)


def _save_selected_image_annotations(app_state: AppState) -> bool:
    return annotation_controller_module._save_selected_image_annotations(app_state)


def _apply_annotation_bbox_change(
    window: QMainWindow,
    app_state: AppState,
    annotation_key: str,
    bbox: tuple[float, float, float, float],
) -> bool:
    return annotation_controller_module._apply_annotation_bbox_change(
        window,
        app_state,
        annotation_key,
        bbox,
        refresh_annotation_visibility=_refresh_annotation_visibility,
    )


def _apply_annotation_mask_change(
    window: QMainWindow,
    app_state: AppState,
    annotation_key: str,
    segmentation_rle: dict[str, Any],
) -> bool:
    return annotation_controller_module._apply_annotation_mask_change(
        window,
        app_state,
        annotation_key,
        segmentation_rle,
        refresh_annotation_visibility=_refresh_annotation_visibility,
    )


def _apply_annotations_snapshot(
    window: QMainWindow,
    app_state: AppState,
    annotations: list[dict[str, Any]],
    selected_annotation_key: str | None,
) -> bool:
    return annotation_controller_module._apply_annotations_snapshot(
        window,
        app_state,
        annotations,
        selected_annotation_key,
        refresh_annotation_visibility=_refresh_annotation_visibility,
    )


def _commit_mask_edit(
    window: QMainWindow,
    app_state: AppState,
    annotation_key: str,
    after_mask: np.ndarray,
) -> None:
    annotation_controller_module._commit_mask_edit(
        window,
        app_state,
        annotation_key,
        after_mask,
        apply_annotation_mask_change=_apply_annotation_mask_change,
    )


def _on_bbox_geometry_changed(
    window: QMainWindow,
    app_state: AppState,
    annotation_key: str,
    old_bbox: tuple[float, float, float, float],
    new_bbox: tuple[float, float, float, float],
) -> None:
    annotation_controller_module._on_bbox_geometry_changed(
        window,
        app_state,
        annotation_key,
        old_bbox,
        new_bbox,
        apply_annotation_bbox_change=_apply_annotation_bbox_change,
    )


def _on_mask_erased(
    window: QMainWindow,
    app_state: AppState,
    annotation_key: str,
    before_mask: np.ndarray,
    after_mask: np.ndarray,
) -> None:
    annotation_controller_module._on_mask_erased(
        window,
        app_state,
        annotation_key,
        before_mask,
        after_mask,
        allow_mask_tool_action=_allow_mask_tool_action,
        commit_mask_edit=_commit_mask_edit,
    )


def _on_mask_brushed(
    window: QMainWindow,
    app_state: AppState,
    annotation_key: str | None,
    before_mask: np.ndarray | None,
    after_mask: np.ndarray,
) -> str | None:
    return annotation_controller_module._on_mask_brushed(
        window,
        app_state,
        annotation_key,
        before_mask,
        after_mask,
        allow_mask_tool_action=_allow_mask_tool_action,
        commit_mask_edit=_commit_mask_edit,
        ensure_categories_list_controller=_ensure_categories_list_controller,
        apply_annotations_snapshot=_apply_annotations_snapshot,
    )


def _add_category(window: QMainWindow, app_state: AppState) -> None:
    category_controller_module._add_category(
        window,
        app_state,
        apply_categories_and_refresh=_apply_categories_and_refresh,
    )


def _remove_selected_category(window: QMainWindow, app_state: AppState) -> None:
    category_controller_module._remove_selected_category(
        window,
        app_state,
        ensure_categories_list_controller=_ensure_categories_list_controller,
        apply_categories_and_refresh=_apply_categories_and_refresh,
    )


def _update_remove_category_button_state(window: QMainWindow, app_state: AppState) -> None:
    category_controller_module._update_remove_category_button_state(
        window,
        app_state,
        ensure_categories_list_controller=_ensure_categories_list_controller,
    )


def _wire_category_buttons(window: QMainWindow, app_state: AppState) -> None:
    category_controller_module._wire_category_buttons(
        window,
        app_state,
        add_category=_add_category,
        remove_selected_category=_remove_selected_category,
        update_remove_category_button_state=_update_remove_category_button_state,
    )


def _apply_default_splitter_sizes(window: QMainWindow) -> None:
    ui_initialization_module.apply_default_splitter_sizes(window)


def _set_active_project(context: AppContext, project: Project) -> None:
    project_controller_module._set_active_project(
        context,
        project,
        render_selected_image=_render_selected_image,
        set_categories_in_state=_set_categories_in_state,
        set_modalities_in_state=_set_modalities_in_state,
        ensure_annotations_list_controller=_ensure_annotations_list_controller,
        ensure_image_list_controller=_ensure_image_list_controller,
    )


def _populate_open_recent_menu(
    menu: QMenu,
    context: AppContext,
) -> None:
    project_controller_module._populate_open_recent_menu(
        menu,
        context,
        open_project_path=_open_project_path,
    )


def _clear_recent_and_repopulate(
    menu: QMenu,
    recent_projects: RecentProjectsManager,
) -> None:
    project_controller_module._clear_recent_and_repopulate(menu, recent_projects)


def _open_project_path(
    context: AppContext,
    project_path: Path,
) -> None:
    project_controller_module._open_project_path(
        context,
        project_path,
        set_active_project=_set_active_project,
    )


def _open_project(context: AppContext) -> None:
    project_controller_module._open_project(
        context,
        open_project_path=_open_project_path,
    )


def _create_new_project(context: AppContext) -> None:
    project_controller_module._create_new_project(
        context,
        new_project_dialog_factory=NewProjectDialog,
        set_active_project=_set_active_project,
    )


def _wire_actions(app: QApplication, context: AppContext) -> None:
    project_controller_module._wire_actions(
        context,
        app,
        open_project=_open_project,
        populate_open_recent_menu=_populate_open_recent_menu,
        create_new_project=_create_new_project,
        set_categories_in_state=_set_categories_in_state,
        set_modalities_in_state=_set_modalities_in_state,
        ensure_image_list_controller=_ensure_image_list_controller,
        update_selected_image=_update_selected_image,
        refresh_annotation_visibility=_refresh_annotation_visibility,
    )


def _wire_tool_mode_actions(window: QMainWindow, app_state: AppState) -> None:
    ui_toolbars_module._wire_tool_mode_actions(
        window,
        app_state,
        annotation_view_type=AnnotationView,
        refresh_annotation_visibility=_refresh_annotation_visibility,
    )


def _wire_eraser_size_selector(window: QMainWindow, app_state: AppState) -> None:
    ui_toolbars_module._wire_eraser_size_selector(
        window,
        app_state,
        annotation_view_type=AnnotationView,
        save_setting=_save_setting,
        settings_eraser_size=SETTINGS_ERASER_SIZE,
    )


def _wire_brush_size_selector(window: QMainWindow, app_state: AppState) -> None:
    ui_toolbars_module._wire_brush_size_selector(
        window,
        app_state,
        annotation_view_type=AnnotationView,
        save_setting=_save_setting,
        settings_brush_size=SETTINGS_BRUSH_SIZE,
    )


def _wire_sam_controls(window: QMainWindow, app_state: AppState) -> None:
    ui_toolbars_module._wire_sam_controls(
        window,
        app_state,
        save_setting=_save_setting,
        sam_model_options=SAM_MODEL_OPTIONS,
        settings_sam_model=SETTINGS_SAM_MODEL,
        settings_sam_input_mode=SETTINGS_SAM_INPUT_MODE,
        settings_sam_prompt=SETTINGS_SAM_PROMPT,
    )


def _apply_toolbar_icons(window: QMainWindow) -> None:
    ui_toolbars_module._apply_toolbar_icons(window)


def _restore_application_settings(window: QMainWindow, app_state: AppState) -> None:
    settings_binding_module._restore_application_settings(
        window,
        app_state,
        settings_window_width=SETTINGS_WINDOW_WIDTH,
        settings_window_height=SETTINGS_WINDOW_HEIGHT,
        settings_show_category_names=SETTINGS_SHOW_CATEGORY_NAMES,
        settings_show_annotation_ids=SETTINGS_SHOW_ANNOTATION_IDS,
        settings_marker_opacity=SETTINGS_MARKER_OPACITY,
        settings_eraser_size=SETTINGS_ERASER_SIZE,
        settings_brush_size=SETTINGS_BRUSH_SIZE,
        settings_sam_model=SETTINGS_SAM_MODEL,
        settings_sam_input_mode=SETTINGS_SAM_INPUT_MODE,
        settings_sam_prompt=SETTINGS_SAM_PROMPT,
    )


def _save_setting(key: str, value: Any) -> None:
    settings_binding_module._save_setting(key, value)


def _save_window_settings(window: QMainWindow) -> None:
    settings_binding_module._save_window_settings(
        window,
        settings_window_width=SETTINGS_WINDOW_WIDTH,
        settings_window_height=SETTINGS_WINDOW_HEIGHT,
        save_setting=_save_setting,
    )


def _build_app_context(
    window: QMainWindow,
    app_state: AppState,
    recent_projects: RecentProjectsManager,
) -> AppContext:
    return AppContext(
        window=window,
        app_state=app_state,
        recent_projects=recent_projects,
        update_selected_image=partial(_update_selected_image, window, app_state),
        refresh_annotation_visibility=partial(_refresh_annotation_visibility, window, app_state),
        on_annotation_selected=partial(_on_annotation_selected, window, app_state),
        on_bbox_geometry_changed=partial(_on_bbox_geometry_changed, window, app_state),
        can_edit_mask=partial(_allow_mask_tool_action, window, show_popup=True),
        on_mask_brushed=partial(_on_mask_brushed, window, app_state),
        on_mask_erased=partial(_on_mask_erased, window, app_state),
        save_window_settings=partial(_save_window_settings, window),
        shutdown_annotation_cache_executor=partial(_shutdown_annotation_cache_executor, window),
        apply_default_splitter_sizes=partial(_apply_default_splitter_sizes, window),
    )


def _wire_display_settings_bindings(window: QMainWindow, app_state: AppState) -> None:
    settings_binding_module._wire_display_settings_bindings(
        window,
        app_state,
        refresh_annotation_visibility=_refresh_annotation_visibility,
        save_setting=_save_setting,
        settings_show_category_names=SETTINGS_SHOW_CATEGORY_NAMES,
        settings_show_annotation_ids=SETTINGS_SHOW_ANNOTATION_IDS,
        settings_marker_opacity=SETTINGS_MARKER_OPACITY,
    )


def create_main_window() -> QMainWindow:
    return ui_initialization_module.create_main_window(AnnotationView)


def main() -> int:
    app = QApplication.instance()
    if app is None:
        app = QApplication(sys.argv)

    app.setOrganizationName("DabblingBadgerLLC")
    app.setApplicationName("SimplyLabel")

    app_state = AppState()
    app_state.categories = []
    app_state.category_visibility = {}
    app_state.category_colors = {}
    app_state.selected_image_annotations = []
    app_state.annotation_visibility = {}
    app.setProperty("app_state", app_state)
    recent_projects = RecentProjectsManager()

    window = create_main_window()
    window.app_state = app_state
    context = _build_app_context(window, app_state, recent_projects)
    _restore_application_settings(window, app_state)
    
    # Initialize undo/redo management
    undo_manager = UndoManager(main_window=window, undo_limit=100)
    window.undo_manager = undo_manager
    
    _ensure_image_list_controller(window, app_state).clear()
    _ensure_categories_list_controller(window, app_state).clear()
    _ensure_modalities_list_controller(window, app_state).clear()
    _ensure_annotations_list_controller(window).clear()
    _wire_actions(app, context)
    _wire_tool_mode_actions(window, app_state)
    _wire_brush_size_selector(window, app_state)
    _wire_eraser_size_selector(window, app_state)
    _wire_sam_controls(window, app_state)
    _wire_category_buttons(window, app_state)

    image_view = window.findChild(AnnotationView, "imageView")
    if image_view is not None:
        image_view.set_brush_size(app_state.brush_size_px)
        image_view.set_eraser_size(app_state.eraser_size_px)
        image_view.set_annotation_callbacks(
            on_bbox_selected=context.on_annotation_selected,
            on_bbox_changed=context.on_bbox_geometry_changed,
            can_edit_mask=context.can_edit_mask,
            on_mask_brushed=context.on_mask_brushed,
            on_mask_erased=context.on_mask_erased,
        )

    _wire_display_settings_bindings(window, app_state)

    app.aboutToQuit.connect(context.save_window_settings)
    app.aboutToQuit.connect(context.shutdown_annotation_cache_executor)

    _apply_toolbar_icons(window)
    window.show()
    QTimer.singleShot(0, context.apply_default_splitter_sizes)
    return app.exec()
