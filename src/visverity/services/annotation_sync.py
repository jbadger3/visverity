from __future__ import annotations

from dataclasses import dataclass
import logging
from time import perf_counter_ns
from typing import Any, Callable

from PySide6.QtCore import QObject, QTimer, Signal
from shiboken6 import isValid

from visverity.annotation.annotation_cache import (
    AnnotationCache,
)
from visverity.annotation.types import Annotation
from visverity.annotation.shared.transform_utils import (
    build_annotation_render_cache_from_annotations,
)
from visverity.annotation.shared.annotation_identity import annotation_visibility_key
from visverity.services.runtime_jobs import (
    AnnotationCacheRuntime,
    BaseWorker,
    RuntimeJobsService,
)
from visverity.state.dataset_state import DatasetState
from visverity.app_support import performance_trace as perf

_logger = logging.getLogger(__name__)


@dataclass(slots=True)
class UIRuntimeState:
    """Ephemeral UI coordination state that should not live on QMainWindow."""

    image_update_generation: int = 0
    refresh_annotation_visibility_in_progress: bool = False
    refresh_annotation_visibility_pending: bool = False
    last_tool_mode: str = "pan_zoom"
    overlay_refresh_timer: Any | None = None


class _AnnotationCacheBridge(QObject):
    cache_ready = Signal(int, object, object, object, bool)


class _AnnotationCacheBuildWorker(BaseWorker):
    def __init__(
        self,
        annotations: list[Annotation],
        *,
        cache_generation: int,
        annotation_load_id: int | None,
    ) -> None:
        super().__init__()
        self._annotations = list(annotations)
        self._cache_generation = cache_generation
        self._annotation_load_id = annotation_load_id
        self._queued_ns = perf_counter_ns() if perf.enabled() else 0

    def run(self) -> None:
        try:
            self.check_interruption_points()
            with perf.annotation_load_context(self._annotation_load_id):
                if self._queued_ns:
                    perf.event(
                        "annotation_cache.started",
                        cache_generation=self._cache_generation,
                        queue_ms=(perf_counter_ns() - self._queued_ns) / 1_000_000,
                    )
                with perf.span(
                    "annotation_cache.async_rebuild",
                    cache_generation=self._cache_generation,
                    annotation_count=len(self._annotations),
                ):
                    built_entries, built_index_map = (
                        build_annotation_render_cache_from_annotations(
                            self._annotations
                        )
                    )
            self.check_interruption_points()
            self.finished.emit(
                {
                    "entries": built_entries,
                    "index_map": built_index_map,
                }
            )
        except InterruptedError:
            self.finished.emit({"entries": [], "index_map": {}})
        except Exception as exc:
            _logger.exception(
                "Annotation cache build failed", extra={"fields": self.log_fields}
            )
            self.failed.emit(str(exc))


class AnnotationSyncService:
    """Coordinates annotation visibility refresh and cache rebuild plumbing."""

    def __init__(
        self,
        *,
        parent: QObject,
        dataset_state: DatasetState,
        runtime_cache: AnnotationCacheRuntime,
        runtime_jobs: RuntimeJobsService | None = None,
    ) -> None:
        self._parent = parent
        self._dataset_state = dataset_state
        self._runtime_cache = runtime_cache
        self._runtime_jobs = runtime_jobs or RuntimeJobsService()
        self._render_annotation_visibility_callback: Callable[[], None] | None = None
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

        overlay_refresh_timer = QTimer(self._parent)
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
        runtime_cache = self._runtime_cache
        if isinstance(runtime_cache.bridge, _AnnotationCacheBridge):
            return runtime_cache.bridge

        runtime_cache.bridge = _AnnotationCacheBridge(self._parent)
        return runtime_cache.bridge

    def queue_annotation_render_cache_rebuild(self) -> None:
        runtime_cache = self._runtime_cache
        runtime_cache.request_id += 1
        current_request_id = runtime_cache.request_id
        annotation_load_id = perf.current_annotation_load_id()

        annotations = list(self._dataset_state.selected_image_annotations or [])
        perf.event(
            "annotation_cache.queued",
            cache_generation=current_request_id,
            annotation_count=len(annotations),
        )
        if not annotations:
            self._annotation_cache.set([], {})
            self.refresh_annotation_visibility()
            return

        bridge = self._ensure_annotation_cache_bridge()
        if not runtime_cache.bridge_connected:
            bridge.cache_ready.connect(self._apply_annotation_cache_result)
            runtime_cache.bridge_connected = True

        active_job_id = runtime_cache.cache_job_id
        if isinstance(active_job_id, str) and active_job_id:
            self._runtime_jobs.cancel_job(active_job_id)

        worker = _AnnotationCacheBuildWorker(
            annotations,
            cache_generation=current_request_id,
            annotation_load_id=annotation_load_id,
        )

        def _emit_cache_ready(
            payload: dict[str, Any], current_id: int = current_request_id
        ) -> None:
            if current_id != runtime_cache.request_id or not isValid(bridge):
                return
            entries = payload.get("entries", [])
            index_map = payload.get("index_map", {})
            bridge.cache_ready.emit(
                current_id, entries, index_map, annotation_load_id, True
            )

        def _emit_cache_failed(
            _message: str, current_id: int = current_request_id
        ) -> None:
            if current_id != runtime_cache.request_id or not isValid(bridge):
                return
            bridge.cache_ready.emit(current_id, [], {}, annotation_load_id, False)

        runtime_cache.cache_job_id = self._runtime_jobs.submit_worker(
            worker=worker,
            category="annotation_cache",
            on_finished=_emit_cache_ready,
            on_failed=_emit_cache_failed,
        )

    def _apply_annotation_cache_result(
        self,
        request_id: int,
        entries: object,
        index_map: object,
        annotation_load_id: object,
        succeeded: bool,
    ) -> None:
        runtime_cache = self._runtime_cache
        load_id = annotation_load_id if isinstance(annotation_load_id, int) else None
        with perf.annotation_load_context(load_id):
            accepted = (
                request_id == runtime_cache.request_id
                and isinstance(entries, list)
                and isinstance(index_map, dict)
            )
            perf.event(
                "annotation_cache.result",
                cache_generation=request_id,
                accepted=accepted,
                succeeded=succeeded,
                entry_count=len(entries) if isinstance(entries, list) else 0,
            )
            if (
                not accepted
                or not isinstance(entries, list)
                or not isinstance(index_map, dict)
            ):
                return

            self._annotation_cache.set(entries, index_map)
            self.refresh_annotation_visibility()

    def shutdown_annotation_cache_jobs(self) -> None:
        runtime_cache = self._runtime_cache
        runtime_cache.request_id += 1
        active_job_id = runtime_cache.cache_job_id
        if isinstance(active_job_id, str) and active_job_id:
            self._runtime_jobs.cancel_job(active_job_id)
        runtime_cache.cache_job_id = None

    def set_annotation_visibility(self, annotation_key: str, visible: bool) -> None:
        annotation_visibility = self._dataset_state.annotation_visibility or {}
        annotation_visibility[annotation_key] = visible
        self._dataset_state.annotation_visibility = annotation_visibility
        self.refresh_annotation_visibility()

    def set_all_annotations_visibility(self, visible: bool) -> None:
        annotations = list(self._dataset_state.selected_image_annotations or [])
        annotation_visibility = self._dataset_state.annotation_visibility or {}
        for index, annotation in enumerate(annotations, start=1):
            annotation_key = annotation_visibility_key(annotation, index)
            annotation_visibility[annotation_key] = visible
        self._dataset_state.annotation_visibility = annotation_visibility
        self.refresh_annotation_visibility()

    def refresh_annotation_visibility(self) -> None:
        with perf.span("render.overlay_refresh"):
            if self._state.refresh_annotation_visibility_in_progress:
                _logger.debug(
                    "_refresh_annotation_visibility reentrant -> mark pending"
                )
                self._state.refresh_annotation_visibility_pending = True
                return

            self._state.refresh_annotation_visibility_pending = False
            self._state.refresh_annotation_visibility_in_progress = True
            _logger.debug("_refresh_annotation_visibility start ")
            try:
                callback = self._render_annotation_visibility_callback
                if callback is None:
                    raise RuntimeError(
                        "Annotation render callback must be initialized before refreshing visibility"
                    )
                callback()
            finally:
                self._state.refresh_annotation_visibility_in_progress = False
                _logger.debug("_refresh_annotation_visibility end")

            if self._state.refresh_annotation_visibility_pending:
                _logger.debug(
                    "_refresh_annotation_visibility scheduling pending refresh"
                )
                self._state.refresh_annotation_visibility_pending = False
                QTimer.singleShot(0, self.refresh_annotation_visibility)
