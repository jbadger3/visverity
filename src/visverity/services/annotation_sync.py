from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QMainWindow

from visverity.annotation.annotation_cache_service import queue_annotation_render_cache_rebuild
from visverity.annotation.shared.annotation_identity import annotation_visibility_key
from visverity.app_state import AppState
from visverity.sam.sam_manager import SAMManager


@dataclass(slots=True)
class UIRuntimeState:
    """Ephemeral UI coordination state that should not live on QMainWindow."""

    image_update_generation: int = 0
    refresh_annotation_visibility_in_progress: bool = False
    refresh_annotation_visibility_pending: bool = False
    last_tool_mode: str = "pan_zoom"
    overlay_refresh_timer: Any | None = None


class AnnotationSyncService:
    """Coordinates annotation visibility refresh and selected image updates."""

    def __init__(
        self,
        *,
        window: QMainWindow,
        app_state: AppState,
        debug_trace: Callable[[str], None],
    ) -> None:
        self._window = window
        self._app_state = app_state
        self._annotation_workflow_controller: Any | None = None
        self._view_controller: Any | None = None
        self._runtime_sam2_controller: Any | None = None
        self._sam_manager: SAMManager | None = None
        self._update_change_annotation_category_button_state: Callable[[], None] | None = None
        self._debug_trace = debug_trace
        self._state = UIRuntimeState()

    def bind_annotation_workflow_controller(self, controller: Any | None) -> None:
        self._annotation_workflow_controller = controller

    def bind_view_controller(self, controller: Any | None) -> None:
        self._view_controller = controller

    def bind_runtime_sam2_controller(self, controller: Any | None) -> None:
        self._runtime_sam2_controller = controller

    def bind_sam_manager(self, sam_manager: SAMManager | None) -> None:
        self._sam_manager = sam_manager

    def bind_update_change_annotation_category_button_state(
        self,
        callback: Callable[[], None] | None,
    ) -> None:
        self._update_change_annotation_category_button_state = callback

    @property
    def state(self) -> UIRuntimeState:
        return self._state

    def on_tool_mode_changed(self, mode_name: str) -> None:
        """Handle tool mode transitions that affect brush sessions and SAM preview."""
        previous_mode = self._state.last_tool_mode
        self._state.last_tool_mode = mode_name

        view_controller = self._view_controller
        if view_controller is not None:
            if previous_mode == "brush" and mode_name not in {"brush", "pan_zoom"}:
                view_controller.flush_brush_session()
            elif mode_name == "brush":
                view_controller.prepare_brush_session(
                    self._app_state.selection.selected_annotation_key
                )

        if mode_name not in {"sam", "pan_zoom"}:
            sam_manager = self._sam_manager
            if sam_manager is not None:
                sam_manager.reset_pending_preview()

        self.refresh_annotation_visibility()

    def set_annotation_visibility(self, annotation_key: str, visible: bool) -> None:
        annotation_visibility = self._app_state.project.annotation_visibility or {}
        annotation_visibility[annotation_key] = visible
        self._app_state.project.annotation_visibility = annotation_visibility
        self.refresh_annotation_visibility()

    def set_modality_visibility(self, modality: str, visible: bool) -> None:
        modality_visibility = self._app_state.project.modality_visibility or {}
        modality_visibility[modality] = visible
        self._app_state.project.modality_visibility = modality_visibility
        self.refresh_annotation_visibility()

    def set_all_annotations_visibility(self, visible: bool) -> None:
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
        self.refresh_annotation_visibility()

    def handle_annotation_selected(self, annotation_key: str | None) -> None:
        self._debug_trace(
            "_on_annotation_selected start "
            f"previous={self._app_state.selection.selected_annotation_key!s} incoming={annotation_key!s}"
        )
        previous_key = self._app_state.selection.selected_annotation_key
        annotation_view = self._window.findChild(object, "annotationView")
        if annotation_view is not None and previous_key != annotation_key:
            if (
                self._app_state.tool.current_tool_mode == "brush"
                and callable(getattr(annotation_view, "is_brush_drag_active", None))
                and annotation_view.is_brush_drag_active()
            ):
                self._debug_trace("_on_annotation_selected skipping brush flush during active brush drag")
            elif callable(getattr(annotation_view, "flush_brush_session", None)):
                self._debug_trace("_on_annotation_selected flushing brush session due to selection change")
                annotation_view.flush_brush_session()

        self._app_state.selection.selected_annotation_key = annotation_key
        self.refresh_annotation_visibility()
        self._debug_trace(
            "_on_annotation_selected applied state "
            f"selected_annotation={self._app_state.selection.selected_annotation_key!s}"
        )

        if (
            annotation_view is not None
            and self._app_state.tool.current_tool_mode == "brush"
            and callable(getattr(annotation_view, "prepare_brush_session", None))
        ):
            self._debug_trace("_on_annotation_selected preparing brush session")
            annotation_view.prepare_brush_session(annotation_key)

        callback = self._update_change_annotation_category_button_state
        if callback is not None:
            callback()
        self._debug_trace("_on_annotation_selected end")

    def refresh_annotation_visibility(self) -> None:
        if self._state.refresh_annotation_visibility_in_progress:
            self._debug_trace(
                "_refresh_annotation_visibility reentrant -> mark pending"
            )
            self._state.refresh_annotation_visibility_pending = True
            return

        self._state.refresh_annotation_visibility_pending = False
        self._state.refresh_annotation_visibility_in_progress = True
        self._debug_trace(
            "_refresh_annotation_visibility start "
            f"selected_image={self._app_state.selection.selected_image_path!s} "
            f"selected_annotation={self._app_state.selection.selected_annotation_key!s}"
        )
        try:
            workflow_controller = self._annotation_workflow_controller
            if workflow_controller is None:
                raise RuntimeError("Annotation workflow controller must be initialized before refreshing visibility")
            workflow_controller.refresh_annotation_visibility()
        finally:
            self._state.refresh_annotation_visibility_in_progress = False
            self._debug_trace("_refresh_annotation_visibility end")

        if self._state.refresh_annotation_visibility_pending:
            self._debug_trace(
                "_refresh_annotation_visibility scheduling pending refresh"
            )
            self._state.refresh_annotation_visibility_pending = False
            QTimer.singleShot(0, self.refresh_annotation_visibility)

    def update_selected_image(self, image_path: Path | None) -> None:
        self._debug_trace(
            f"_update_selected_image requested image_path={image_path!s} "
            f"prev_selected={self._app_state.selection.selected_image_path!s}"
        )
        generation = self._state.image_update_generation + 1
        self._state.image_update_generation = generation
        self._debug_trace(f"_update_selected_image queued generation={generation}")

        def _apply_selected_image_update(
            expected_generation: int = generation,
            selected_path: Path | None = image_path,
        ) -> None:
            current_generation = self._state.image_update_generation
            if current_generation != expected_generation:
                self._debug_trace(
                    "_apply_selected_image_update skipped stale "
                    f"expected={expected_generation} current={current_generation}"
                )
                return

            self._debug_trace(
                "_apply_selected_image_update start "
                f"generation={expected_generation} selected_path={selected_path!s}"
            )
            view_controller = self._view_controller
            if view_controller is not None:
                self._debug_trace(
                    "_apply_selected_image_update flushing brush session"
                )
                view_controller.flush_brush_session()

            workflow_controller = self._annotation_workflow_controller
            if workflow_controller is None:
                raise RuntimeError("Annotation workflow controller must be initialized before image updates")

            self._debug_trace(
                "_apply_selected_image_update calling workflow controller update_selected_image"
            )
            workflow_controller.update_selected_image(
                selected_path,
                refresh_annotation_visibility=self.refresh_annotation_visibility,
                queue_render_cache_rebuild=lambda: queue_annotation_render_cache_rebuild(
                    self._window,
                    self._app_state,
                    self.refresh_annotation_visibility,
                ),
            )
            self._debug_trace(
                "_apply_selected_image_update finished workflow controller update_selected_image"
            )

            controller = self._runtime_sam2_controller
            clear_prompts = getattr(controller, "clear_prompts", None)
            if callable(clear_prompts):
                self._debug_trace("_apply_selected_image_update clearing SAM prompts")
                clear_prompts()

            self._debug_trace("_apply_selected_image_update done")

        QTimer.singleShot(0, _apply_selected_image_update)
