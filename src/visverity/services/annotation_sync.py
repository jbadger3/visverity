from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtWidgets import QMainWindow

from visverity.annotation.annotation_cache import (
    AnnotationCache,
)
from visverity.annotation.shared.transform_utils import build_annotation_render_cache_from_annotations
from visverity.annotation.shared.annotation_identity import annotation_visibility_key
from visverity.state.app_state import AppState
from visverity.sam.sam_manager import SAMManager

if TYPE_CHECKING:
    from visverity.annotation.shared.annotation_view_controller import AnnotationViewController


@dataclass(slots=True)
class UIRuntimeState:
    """Ephemeral UI coordination state that should not live on QMainWindow."""

    image_update_generation: int = 0
    refresh_annotation_visibility_in_progress: bool = False
    refresh_annotation_visibility_pending: bool = False
    last_tool_mode: str = "pan_zoom"
    overlay_refresh_timer: Any | None = None


class _AnnotationCacheBridge(QObject):
    cache_ready = Signal(int, object, object)


class AnnotationSyncService:
    """Coordinates annotation visibility refresh and selected image updates."""

    def __init__(
        self,
        *,
        window: QMainWindow,
        app_state: AppState,
        debug_trace: Callable[[str], None],
        update_change_annotation_category_button_state: Callable[[], None] | None = None,
    ) -> None:
        self._window = window
        self._app_state = app_state
        self._annotation_workflow_controller: Any | None = None
        self._annotation_view_controller: AnnotationViewController | None = None
        self._runtime_sam2_controller: Any | None = None
        self._sam_manager: SAMManager | None = None
        self._update_change_annotation_category_button_state = update_change_annotation_category_button_state
        self._debug_trace = debug_trace
        self._state = UIRuntimeState()
        self._annotation_cache = AnnotationCache()

    def wire_runtime(
        self,
        *,
        workflow_controller: Any | None,
        sam_manager: SAMManager | None,
        view_controller: AnnotationViewController | None = None,
        runtime_sam2_controller: Any | None = None,
    ) -> None:
        self._annotation_workflow_controller = workflow_controller
        self._sam_manager = sam_manager
        self._annotation_view_controller = view_controller
        self._runtime_sam2_controller = runtime_sam2_controller

    @property
    def state(self) -> UIRuntimeState:
        return self._state

    @property
    def annotation_cache(self) -> AnnotationCache:
        return self._annotation_cache

    def clear_annotation_render_cache(self) -> None:
        self._annotation_cache.clear()

    def _ensure_annotation_cache_bridge(self) -> _AnnotationCacheBridge:
        from visverity.services.app_services import app_runtime

        runtime_cache = app_runtime(self._window).cache
        if isinstance(runtime_cache.bridge, _AnnotationCacheBridge):
            return runtime_cache.bridge

        runtime_cache.bridge = _AnnotationCacheBridge(self._window)
        return runtime_cache.bridge

    def _ensure_annotation_cache_executor(self) -> ThreadPoolExecutor:
        from visverity.services.app_services import app_runtime

        runtime_cache = app_runtime(self._window).cache
        if isinstance(runtime_cache.executor, ThreadPoolExecutor):
            return runtime_cache.executor

        runtime_cache.executor = ThreadPoolExecutor(max_workers=1)
        return runtime_cache.executor

    def queue_annotation_render_cache_rebuild(self) -> None:
        from visverity.services.app_services import app_runtime

        runtime_cache = app_runtime(self._window).cache
        runtime_cache.request_id += 1

        annotations = [
            annotation
            for annotation in (self._app_state.project.selected_image_annotations or [])
            if isinstance(annotation, dict)
        ]
        if not annotations:
            self._annotation_cache.set([], {})
            self.refresh_annotation_visibility()
            return

        bridge = self._ensure_annotation_cache_bridge()
        if not runtime_cache.bridge_connected:
            bridge.cache_ready.connect(self._apply_annotation_cache_result)
            runtime_cache.bridge_connected = True

        executor = self._ensure_annotation_cache_executor()
        runtime_cache.future = executor.submit(build_annotation_render_cache_from_annotations, annotations)

        def _emit_cache_ready(result_future: Any, current_id: int = runtime_cache.request_id) -> None:
            try:
                built_entries, built_index_map = result_future.result()
            except Exception:
                built_entries, built_index_map = [], {}
            bridge.cache_ready.emit(current_id, built_entries, built_index_map)

        runtime_cache.future.add_done_callback(_emit_cache_ready)

    def _apply_annotation_cache_result(
        self,
        request_id: int,
        entries: object,
        index_map: object,
    ) -> None:
        from visverity.services.app_services import app_runtime

        runtime_cache = app_runtime(self._window).cache
        if request_id != runtime_cache.request_id:
            return
        if not isinstance(entries, list) or not isinstance(index_map, dict):
            return

        self._annotation_cache.set(entries, index_map)
        self.refresh_annotation_visibility()

    def shutdown_annotation_cache_executor(self) -> None:
        from visverity.services.app_services import app_runtime

        runtime_cache = app_runtime(self._window).cache
        if isinstance(runtime_cache.executor, ThreadPoolExecutor):
            try:
                runtime_cache.executor.shutdown(wait=False, cancel_futures=True)
            except Exception:
                pass
            runtime_cache.executor = None

    def on_tool_mode_changed(self, mode_name: str) -> None:
        """Handle tool mode transitions that affect brush sessions and SAM preview."""
        previous_mode = self._state.last_tool_mode
        self._state.last_tool_mode = mode_name

        view_controller = self._annotation_view_controller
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
        annotation_view_controller = self._annotation_view_controller
        if annotation_view_controller is not None and previous_key != annotation_key:
            if (
                self._app_state.tool.current_tool_mode == "brush"
                and annotation_view_controller.is_brush_drag_active()
            ):
                self._debug_trace("_on_annotation_selected skipping brush flush during active brush drag")
            else:
                self._debug_trace("_on_annotation_selected flushing brush session due to selection change")
                annotation_view_controller.flush_brush_session()

        self._app_state.selection.selected_annotation_key = annotation_key
        self.refresh_annotation_visibility()
        self._debug_trace(
            "_on_annotation_selected applied state "
            f"selected_annotation={self._app_state.selection.selected_annotation_key!s}"
        )

        if (
            annotation_view_controller is not None
            and self._app_state.tool.current_tool_mode == "brush"
        ):
            self._debug_trace("_on_annotation_selected preparing brush session")
            annotation_view_controller.prepare_brush_session(annotation_key)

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
            view_controller = self._annotation_view_controller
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
                queue_render_cache_rebuild=self.queue_annotation_render_cache_rebuild,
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
