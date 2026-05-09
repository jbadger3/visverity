from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from typing import Callable

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QMainWindow

from visverity.annotation.annotation import _build_annotation_render_cache_from_annotations
from visverity.app_state import AppState


class _AnnotationCacheBridge(QObject):
    cache_ready = Signal(int, object, object)


def _ensure_annotation_cache_bridge(window: QMainWindow) -> _AnnotationCacheBridge:
    bridge = getattr(window, "_annotation_cache_bridge", None)
    if isinstance(bridge, _AnnotationCacheBridge):
        return bridge

    bridge = _AnnotationCacheBridge(window)
    window._annotation_cache_bridge = bridge
    return bridge


def _ensure_annotation_cache_executor(window: QMainWindow) -> ThreadPoolExecutor:
    executor = getattr(window, "_annotation_cache_executor", None)
    if isinstance(executor, ThreadPoolExecutor):
        return executor

    executor = ThreadPoolExecutor(max_workers=1)
    window._annotation_cache_executor = executor
    return executor


def _apply_annotation_cache_result(
    window: QMainWindow,
    app_state: AppState,
    request_id: int,
    entries: object,
    index_map: object,
    refresh_annotation_visibility: Callable[[QMainWindow, AppState], None],
) -> None:
    current_request_id = int(getattr(window, "_annotation_cache_request_id", 0))
    if request_id != current_request_id:
        return
    if not isinstance(entries, list) or not isinstance(index_map, dict):
        return

    app_state.annotation_render_entries = entries
    app_state.annotation_render_index_by_key = index_map
    refresh_annotation_visibility(window, app_state)


def _queue_annotation_render_cache_rebuild(
    window: QMainWindow,
    app_state: AppState,
    refresh_annotation_visibility: Callable[[QMainWindow, AppState], None],
) -> None:
    request_id = int(getattr(window, "_annotation_cache_request_id", 0)) + 1
    window._annotation_cache_request_id = request_id

    annotations = [annotation for annotation in (app_state.selected_image_annotations or []) if isinstance(annotation, dict)]
    if not annotations:
        app_state.annotation_render_entries = []
        app_state.annotation_render_index_by_key = {}
        refresh_annotation_visibility(window, app_state)
        return

    bridge = _ensure_annotation_cache_bridge(window)
    if not bool(getattr(window, "_annotation_cache_bridge_connected", False)):
        bridge.cache_ready.connect(
            lambda ready_id, ready_entries, ready_index_map: _apply_annotation_cache_result(
                window,
                app_state,
                int(ready_id),
                ready_entries,
                ready_index_map,
                refresh_annotation_visibility,
            )
        )
        window._annotation_cache_bridge_connected = True

    executor = _ensure_annotation_cache_executor(window)
    future = executor.submit(_build_annotation_render_cache_from_annotations, annotations)
    window._annotation_cache_future = future

    def _emit_cache_ready(result_future, current_id: int = request_id) -> None:
        try:
            built_entries, built_index_map = result_future.result()
        except Exception:
            built_entries, built_index_map = [], {}
        bridge.cache_ready.emit(current_id, built_entries, built_index_map)

    future.add_done_callback(_emit_cache_ready)


def _shutdown_annotation_cache_executor(window: QMainWindow) -> None:
    executor = getattr(window, "_annotation_cache_executor", None)
    if isinstance(executor, ThreadPoolExecutor):
        try:
            executor.shutdown(wait=False, cancel_futures=True)
        except Exception:
            pass
        window._annotation_cache_executor = None
