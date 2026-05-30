from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QMainWindow

from visverity.annotation.annotation_cache_service import queue_annotation_render_cache_rebuild
from visverity.app_state import AppState
from visverity.sam.sam_manager import SAMManager
from visverity.ui.main_window.annotation_view.annotation_view import AnnotationView
from visverity.ui.main_window.lists.annotation_list_controller import AnnotationListController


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
        annotations_list_controller_getter: Callable[[], AnnotationListController],
        annotation_workflow_controller_getter: Callable[[], Any | None],
        runtime_sam2_controller_getter: Callable[[], Any | None],
        sam_manager_getter: Callable[[], SAMManager],
        debug_trace: Callable[[str], None],
    ) -> None:
        self._window = window
        self._app_state = app_state
        self._annotations_list_controller_getter = annotations_list_controller_getter
        self._annotation_workflow_controller_getter = annotation_workflow_controller_getter
        self._runtime_sam2_controller_getter = runtime_sam2_controller_getter
        self._sam_manager_getter = sam_manager_getter
        self._debug_trace = debug_trace
        self._state = UIRuntimeState()

    @property
    def state(self) -> UIRuntimeState:
        return self._state

    def on_tool_mode_changed(self, mode_name: str) -> None:
        """Handle tool mode transitions that affect brush sessions and SAM preview."""
        previous_mode = self._state.last_tool_mode
        self._state.last_tool_mode = mode_name

        annotation_view = self._window.findChild(AnnotationView, "annotationView")
        if annotation_view is not None:
            if previous_mode == "brush" and mode_name not in {"brush", "pan_zoom"}:
                annotation_view.flush_brush_session()
            elif mode_name == "brush":
                annotation_view.prepare_brush_session(
                    self._app_state.selection.selected_annotation_key
                )

        if mode_name not in {"sam", "pan_zoom"}:
            self._sam_manager_getter().reset_pending_preview()

        self.refresh_annotation_visibility()

    def set_annotation_visibility(self, annotation_key: str, visible: bool) -> None:
        annotation_visibility = self._app_state.project.annotation_visibility or {}
        annotation_visibility[annotation_key] = visible
        self._app_state.project.annotation_visibility = annotation_visibility
        self.refresh_annotation_visibility()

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
            workflow_controller = self._annotation_workflow_controller_getter()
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
            annotation_view = self._window.findChild(AnnotationView, "annotationView")
            if annotation_view is not None:
                self._debug_trace(
                    "_apply_selected_image_update flushing brush session"
                )
                annotation_view.flush_brush_session()

            workflow_controller = self._annotation_workflow_controller_getter()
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
                    lambda _window, _state: self.refresh_annotation_visibility(),
                ),
            )
            self._debug_trace(
                "_apply_selected_image_update finished workflow controller update_selected_image"
            )

            controller = self._runtime_sam2_controller_getter()
            clear_prompts = getattr(controller, "clear_prompts", None)
            if callable(clear_prompts):
                self._debug_trace("_apply_selected_image_update clearing SAM prompts")
                clear_prompts()

            self._debug_trace("_apply_selected_image_update done")

        QTimer.singleShot(0, _apply_selected_image_update)
