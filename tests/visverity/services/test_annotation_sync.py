from __future__ import annotations

from dataclasses import dataclass

import pytest
from PySide6.QtCore import QObject, Signal
from shiboken6 import delete

from visverity.annotation.types import BBoxAnnotation, CaptionAnnotation
from visverity.app_support import performance_trace as perf
from visverity.services.runtime_jobs import AnnotationCacheRuntime
from visverity.services.annotation_sync import AnnotationSyncService
from visverity.state.app_state import app_state
from visverity.state.dataset_state import DatasetState


@dataclass
class _FakeWorkflowController:
    refresh_calls: int = 0

    def render_annotation_visibility(self) -> None:
        self.refresh_calls += 1


def _build_service(
    dataset_state: DatasetState,
) -> tuple[AnnotationSyncService, _FakeWorkflowController]:
    service = AnnotationSyncService(
        parent=QObject(),
        dataset_state=dataset_state,
        runtime_cache=AnnotationCacheRuntime(),
    )
    workflow = _FakeWorkflowController()
    service.set_render_annotation_visibility_callback(
        workflow.render_annotation_visibility,
    )
    return service, workflow


def test_refresh_accepts_signal_with_argument_when_performance_tracing(
    monkeypatch, caplog
) -> None:
    import logging

    class Selection(QObject):
        changed = Signal(object)

    monkeypatch.setenv("VISVERITY_PERFORMANCE_TRACE", "1")
    caplog.set_level(logging.INFO, logger="visverity.performance")
    service, workflow = _build_service(DatasetState())
    selection = Selection()
    selection.changed.connect(service.refresh_annotation_visibility)
    selection.changed.emit("image")
    assert workflow.refresh_calls == 1
    assert any(
        record.fields["event"] == "render.overlay_refresh"
        for record in caplog.records
        if record.name == "visverity.performance"
    )


def test_cache_worker_and_stale_result_keep_original_load_id(
    monkeypatch, caplog, qtbot
) -> None:
    import logging

    monkeypatch.setenv("VISVERITY_PERFORMANCE_TRACE", "1")
    caplog.set_level(logging.INFO, logger="visverity.performance")
    dataset_state = DatasetState()
    dataset_state.selected_image_annotations = [
        BBoxAnnotation(id=1, class_id=0, bbox=(0.0, 0.0, 5.0, 5.0))
    ]
    service, workflow = _build_service(dataset_state)
    with perf.annotation_load_context(31):
        service.queue_annotation_render_cache_rebuild()
    with perf.annotation_load_context(99):
        qtbot.waitUntil(lambda: workflow.refresh_calls == 1, timeout=5000)
    dataset_state.selected_image_annotations = []
    with perf.annotation_load_context(32):
        service.queue_annotation_render_cache_rebuild()
    assert workflow.refresh_calls == 2
    bridge = service._ensure_annotation_cache_bridge()
    with perf.annotation_load_context(99):
        bridge.cache_ready.emit(1, [], {}, 31, True)
    assert workflow.refresh_calls == 2

    entries = [
        record.fields
        for record in caplog.records
        if record.name == "visverity.performance"
    ]
    for event in (
        "annotation_cache.queued",
        "annotation_cache.started",
        "annotation_cache.async_rebuild",
        "annotation_cache.mask_breakdown",
    ):
        assert (
            next(entry for entry in entries if entry["event"] == event)[
                "annotation_load_id"
            ]
            == 31
        )
    results = [
        entry for entry in entries if entry["event"] == "annotation_cache.result"
    ]
    assert [entry["accepted"] for entry in results] == [True, False]
    assert all(entry["annotation_load_id"] == 31 for entry in results)


@pytest.mark.parametrize("shutdown", [False, True])
def test_cache_callbacks_ignore_destroyed_parent(shutdown: bool) -> None:
    class Jobs:
        def submit_worker(self, *, worker, category, on_finished, on_failed):
            self.on_finished = on_finished
            self.on_failed = on_failed
            return "job"

        def cancel_job(self, job_id):
            pass

    parent = QObject()
    state = DatasetState(
        selected_image_annotations=[
            BBoxAnnotation(id=1, class_id=0, bbox=(0.0, 0.0, 5.0, 5.0))
        ]
    )
    jobs = Jobs()
    service = AnnotationSyncService(
        parent=parent,
        dataset_state=state,
        runtime_cache=AnnotationCacheRuntime(),
        runtime_jobs=jobs,
    )
    service.queue_annotation_render_cache_rebuild()
    if shutdown:
        service.shutdown_annotation_cache_jobs()
    delete(parent)
    jobs.on_finished({"entries": [], "index_map": {}})
    jobs.on_failed("failed")


@pytest.mark.parametrize("visible", [False, True])
def test_set_all_annotations_visibility_updates_each_annotation_and_refreshes(
    visible: bool,
) -> None:
    app_state.dataset.selected_image_annotations = [
        BBoxAnnotation(id=1, class_id=0, bbox=(10.0, 20.0, 30.0, 40.0)),
        CaptionAnnotation(id="abc", caption="A test image"),
    ]
    app_state.dataset.annotation_visibility = {
        "keep": True,
        "id:1": not visible,
        "id:abc": not visible,
    }
    service, workflow = _build_service(app_state.dataset)

    service.set_all_annotations_visibility(visible)

    assert app_state.dataset.annotation_visibility == {
        "keep": True,
        "id:1": visible,
        "id:abc": visible,
    }
    assert workflow.refresh_calls == 1
