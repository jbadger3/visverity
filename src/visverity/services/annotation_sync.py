from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import time
from typing import Any, Callable

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtWidgets import QMainWindow

from visverity.annotation.annotation_cache import (
    AnnotationCache,
)
from visverity.annotation.shared.transform_utils import build_annotation_render_cache_from_annotations
from visverity.annotation.shared.annotation_identity import annotation_visibility_key
from visverity.state.app_state import AppState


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
    """Coordinates annotation visibility refresh and cache rebuild plumbing."""

    def __init__(
        self,
        *,
        window: QMainWindow,
        app_state: AppState,
        debug_trace: Callable[[str], None],
    ) -> None:
        self._window = window
        self._app_state = app_state
        self._render_annotation_visibility_callback: Callable[[], None] | None = None
        self._debug_trace = debug_trace
        self._state = UIRuntimeState()
        self._annotation_cache = AnnotationCache()

    def set_render_annotation_visibility_callback(
        self,
        callback: Callable[[], None],
    ) -> None:
        self._render_annotation_visibility_callback = callback

    def ensure_overlay_refresh_timer(self) -> QTimer:
        existing = self._state.overlay_refresh_timer
        if isinstance(existing, QTimer):
            return existing

        overlay_refresh_timer = QTimer(self._window)
        overlay_refresh_timer.setSingleShot(True)
        overlay_refresh_timer.setInterval(20)
        overlay_refresh_timer.timeout.connect(self.refresh_annotation_visibility)
        self._state.overlay_refresh_timer = overlay_refresh_timer
        return overlay_refresh_timer

    def request_overlay_refresh(self) -> None:
        self.ensure_overlay_refresh_timer().start()

    @property
    def state(self) -> UIRuntimeState:
        return self._state

    @property
    def annotation_cache(self) -> AnnotationCache:
        return self._annotation_cache

    def clear_annotation_render_cache(self) -> None:
        self._annotation_cache.clear()

    def _ensure_annotation_cache_bridge(self) -> _AnnotationCacheBridge:
        from visverity.services.app_services import AppServices

        app_services = AppServices()
        runtime_cache = app_services.runtime.cache
        if isinstance(runtime_cache.bridge, _AnnotationCacheBridge):
            return runtime_cache.bridge

        runtime_cache.bridge = _AnnotationCacheBridge(self._window)
        return runtime_cache.bridge

    def _ensure_annotation_cache_executor(self) -> ThreadPoolExecutor:
        from visverity.services.app_services import AppServices

        runtime_cache = AppServices().runtime.cache
        if isinstance(runtime_cache.executor, ThreadPoolExecutor):
            return runtime_cache.executor

        runtime_cache.executor = ThreadPoolExecutor(max_workers=1)
        return runtime_cache.executor

    def queue_annotation_render_cache_rebuild(self) -> None:
        from visverity.services.app_services import AppServices

        runtime_cache = AppServices().runtime.cache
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
        from visverity.services.app_services import AppServices

        runtime_cache = AppServices().runtime.cache
        if request_id != runtime_cache.request_id:
            return
        if not isinstance(entries, list) or not isinstance(index_map, dict):
            return

        self._annotation_cache.set(entries, index_map)
        self.refresh_annotation_visibility()

    def shutdown_annotation_cache_executor(self) -> None:
        from visverity.services.app_services import AppServices

        runtime_cache = AppServices().runtime.cache
        if isinstance(runtime_cache.executor, ThreadPoolExecutor):
            try:
                runtime_cache.executor.shutdown(wait=False, cancel_futures=True)
            except Exception:
                pass
            runtime_cache.executor = None

    def set_annotation_visibility(self, annotation_key: str, visible: bool) -> None:
        annotation_visibility = self._app_state.project.annotation_visibility or {}
        annotation_visibility[annotation_key] = visible
        self._app_state.project.annotation_visibility = annotation_visibility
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

    def refresh_annotation_visibility(self) -> None:
        if self._state.refresh_annotation_visibility_in_progress:
            self._debug_trace(
                "_refresh_annotation_visibility reentrant -> mark pending"
            )
            self._state.refresh_annotation_visibility_pending = True
            return

        refresh_start = time.perf_counter()
        self._state.refresh_annotation_visibility_pending = False
        self._state.refresh_annotation_visibility_in_progress = True
        self._debug_trace(
            "_refresh_annotation_visibility start "
            f"selected_image={self._app_state.selection.selected_image_path!s} "
            f"selected_annotation={self._app_state.selection.selected_annotation_key!s}"
        )
        try:
            callback = self._render_annotation_visibility_callback
            if callback is None:
                raise RuntimeError("Annotation render callback must be initialized before refreshing visibility")
            callback_start = time.perf_counter()
            callback()
            self._debug_trace(
                "timing refresh_annotation_visibility_callback_ms="
                f"{(time.perf_counter() - callback_start) * 1000.0:.3f}"
            )
        finally:
            self._state.refresh_annotation_visibility_in_progress = False
            self._debug_trace(
                "_refresh_annotation_visibility end "
                f"total_ms={(time.perf_counter() - refresh_start) * 1000.0:.3f}"
            )

        if self._state.refresh_annotation_visibility_pending:
            self._debug_trace(
                "_refresh_annotation_visibility scheduling pending refresh"
            )
            self._state.refresh_annotation_visibility_pending = False
            QTimer.singleShot(0, self.refresh_annotation_visibility)

