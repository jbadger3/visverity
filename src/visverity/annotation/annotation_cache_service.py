from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QMainWindow

from visverity.annotation.shared.transform_utils import (
    build_annotation_render_cache_from_annotations,
    build_annotation_render_entry,
)
from visverity.app_state import AppState


def rebuild_annotation_render_cache(app_state: AppState) -> list[dict[str, Any]]:
    annotations = app_state.project.selected_image_annotations or []
    entries, entry_by_key = build_annotation_render_cache_from_annotations(annotations)

    app_state.project.annotation_render_entries = entries
    app_state.project.annotation_render_index_by_key = entry_by_key
    return entries


def ensure_annotation_render_cache(
    app_state: AppState,
    allow_rebuild: bool = True,
) -> list[dict[str, Any]]:
    if app_state.project.annotation_render_entries is None or app_state.project.annotation_render_index_by_key is None:
        if not allow_rebuild:
            return []
        return rebuild_annotation_render_cache(app_state)
    return app_state.project.annotation_render_entries


def update_cached_annotation_entry(
    app_state: AppState,
    annotation_key: str,
    annotation: dict[str, Any],
    index_1based: int,
) -> None:
    entries = ensure_annotation_render_cache(app_state)
    index_map = app_state.project.annotation_render_index_by_key or {}
    cache_index = index_map.get(annotation_key)
    if cache_index is None or cache_index < 0 or cache_index >= len(entries):
        rebuild_annotation_render_cache(app_state)
        return

    entries[cache_index] = build_annotation_render_entry(annotation, index_1based)
    # Key can change if annotation id changed; keep lookup map in sync.
    app_state.project.annotation_render_index_by_key = {
        entry["annotation_key"]: idx
        for idx, entry in enumerate(entries)
    }


class _AnnotationCacheBridge(QObject):
    cache_ready = Signal(int, object, object)


def _ensure_annotation_cache_bridge(window: QMainWindow) -> _AnnotationCacheBridge:
    from visverity.services.app_services import app_runtime

    runtime_cache = app_runtime(window).cache
    if isinstance(runtime_cache.bridge, _AnnotationCacheBridge):
        return runtime_cache.bridge

    runtime_cache.bridge = _AnnotationCacheBridge(window)
    return runtime_cache.bridge


def _ensure_annotation_cache_executor(window: QMainWindow) -> ThreadPoolExecutor:
    from visverity.services.app_services import app_runtime

    runtime_cache = app_runtime(window).cache
    if isinstance(runtime_cache.executor, ThreadPoolExecutor):
        return runtime_cache.executor

    runtime_cache.executor = ThreadPoolExecutor(max_workers=1)
    return runtime_cache.executor


def _apply_annotation_cache_result(
    window: QMainWindow,
    app_state: AppState,
    request_id: int,
    entries: object,
    index_map: object,
    refresh_annotation_visibility: Callable[[QMainWindow, AppState], None],
) -> None:
    from visverity.services.app_services import app_runtime

    runtime_cache = app_runtime(window).cache
    if request_id != runtime_cache.request_id:
        return
    if not isinstance(entries, list) or not isinstance(index_map, dict):
        return

    app_state.project.annotation_render_entries = entries
    app_state.project.annotation_render_index_by_key = index_map
    refresh_annotation_visibility(window, app_state)


def queue_annotation_render_cache_rebuild(
    window: QMainWindow,
    app_state: AppState,
    refresh_annotation_visibility: Callable[[QMainWindow, AppState], None],
) -> None:
    from visverity.services.app_services import app_runtime

    runtime_cache = app_runtime(window).cache
    runtime_cache.request_id += 1

    annotations = [annotation for annotation in (app_state.project.selected_image_annotations or []) if isinstance(annotation, dict)]
    if not annotations:
        app_state.project.annotation_render_entries = []
        app_state.project.annotation_render_index_by_key = {}
        refresh_annotation_visibility(window, app_state)
        return

    bridge = _ensure_annotation_cache_bridge(window)
    if not runtime_cache.bridge_connected:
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
        runtime_cache.bridge_connected = True

    executor = _ensure_annotation_cache_executor(window)
    runtime_cache.future = executor.submit(build_annotation_render_cache_from_annotations, annotations)

    def _emit_cache_ready(result_future, current_id: int = runtime_cache.request_id) -> None:
        try:
            built_entries, built_index_map = result_future.result()
        except Exception:
            built_entries, built_index_map = [], {}
        bridge.cache_ready.emit(current_id, built_entries, built_index_map)

    runtime_cache.future.add_done_callback(_emit_cache_ready)


def _shutdown_annotation_cache_executor(window: QMainWindow) -> None:
    from visverity.services.app_services import app_runtime

    runtime_cache = app_runtime(window).cache
    if isinstance(runtime_cache.executor, ThreadPoolExecutor):
        try:
            runtime_cache.executor.shutdown(wait=False, cancel_futures=True)
        except Exception:
            pass
        runtime_cache.executor = None
