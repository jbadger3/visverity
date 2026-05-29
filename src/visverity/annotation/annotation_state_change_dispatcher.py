from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMainWindow

from visverity.annotation import annotation_controller as annotation_controller_module
from visverity.annotation import category_controller as category_controller_module
from visverity.annotation.annotation import annotation_visibility_key
from visverity.app_state import AppState
from visverity.ui.main_window.annotation_view.annotation_view import AnnotationView

if TYPE_CHECKING:
    from visverity.services.app_services import AppServices


class AnnotationStateChangeDispatcher:
    """Routes UI-originated state mutations to feature controllers."""

    def __init__(
        self,
        window: QMainWindow,
        app_state: AppState,
        services: AppServices,
    ) -> None:
        self._window = window
        self._app_state = app_state
        self._services = services

    def on_category_visibility_changed(self, category_id: int, visible: bool) -> None:
        category_controller_module.on_category_visibility_changed(
            self._window,
            self._app_state,
            category_id,
            visible,
        )
        self._services.refresh_annotation_visibility()

    def on_category_color_changed(self, category_id: int, color_hex: str) -> None:
        category_controller_module.on_category_color_changed(
            self._window,
            self._app_state,
            category_id,
            color_hex,
        )
        self._services.refresh_annotation_visibility()

    def on_category_name_changed(self, category_id: int, name: str) -> None:
        category_controller_module.on_category_name_changed(
            self._window,
            self._app_state,
            category_id,
            name,
        )
        self._services.refresh_annotation_visibility()

    def on_annotation_visibility_changed(self, annotation_key: str, visible: bool) -> None:
        annotation_controller_module.on_annotation_visibility_changed(
            self._window,
            self._app_state,
            annotation_key,
            visible,
        )
        self._services.refresh_annotation_visibility()

    def on_modality_visibility_changed(self, modality: str, visible: bool) -> None:
        annotation_controller_module.on_modality_visibility_changed(
            self._window,
            self._app_state,
            modality,
            visible,
        )
        self._services.refresh_annotation_visibility()

    def on_annotation_selected(self, annotation_key: str | None) -> None:
        self._services.debug_trace(
            "_on_annotation_selected start "
            f"previous={self._app_state.selection.selected_annotation_key!s} incoming={annotation_key!s}"
        )
        previous_key = self._app_state.selection.selected_annotation_key
        annotation_view = self._window.findChild(AnnotationView, "annotationView")
        if annotation_view is not None and previous_key != annotation_key:
            if self._app_state.tool.current_tool_mode == "brush" and annotation_view.is_brush_drag_active():
                self._services.debug_trace("_on_annotation_selected skipping brush flush during active brush drag")
            else:
                self._services.debug_trace("_on_annotation_selected flushing brush session due to selection change")
                annotation_view.flush_brush_session()

        annotation_controller_module.on_annotation_selected(
            self._window,
            self._app_state,
            annotation_key,
        )
        self._services.refresh_annotation_visibility()
        self._services.debug_trace(
            "_on_annotation_selected applied state "
            f"selected_annotation={self._app_state.selection.selected_annotation_key!s}"
        )

        if annotation_view is not None and self._app_state.tool.current_tool_mode == "brush":
            self._services.debug_trace("_on_annotation_selected preparing brush session")
            annotation_view.prepare_brush_session(annotation_key)
        self._services.update_change_annotation_category_button_state()
        self._services.debug_trace("_on_annotation_selected end")

    def show_all_annotations(self) -> None:
        self._set_all_annotations_visibility(True)

    def hide_all_annotations(self) -> None:
        self._set_all_annotations_visibility(False)

    def on_overlay_annotation_clicked(
        self,
        annotation_key: str | None,
        modifiers: Qt.KeyboardModifier,
    ) -> None:
        self._services.debug_trace(
            f"_on_overlay_annotation_clicked key={annotation_key!s} modifiers={modifiers!s}"
        )
        controller = self._services.annotations_list_controller()
        controller.apply_click_selection(annotation_key, modifiers)
        self._services.debug_trace("_on_overlay_annotation_clicked apply_click_selection done")

    def _set_all_annotations_visibility(self, visible: bool) -> None:
        annotations = [
            annotation
            for annotation in (self._app_state.project.selected_image_annotations or [])
            if isinstance(annotation, dict)
        ]
        annotation_visibility = self._app_state.project.annotation_visibility or {}
        for index, annotation in enumerate(annotations, start=1):
            annotation_key = annotation_visibility_key(annotation, index)
            annotation_visibility[annotation_key] = visible
        self._app_state.project.annotation_visibility = annotation_visibility
        self._services.refresh_annotation_visibility()
