from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QObject

from visverity.services.runtime_jobs import AnnotationCacheRuntime
from visverity.services.annotation_sync import AnnotationSyncService
from visverity.state.app_state import app_state
from visverity.state.project_state import ProjectState


@dataclass
class _FakeWorkflowController:
    refresh_calls: int = 0

    def render_annotation_visibility(self) -> None:
        self.refresh_calls += 1


def _build_service(
    project_state: ProjectState,
) -> tuple[AnnotationSyncService, _FakeWorkflowController, list[str]]:
    traces: list[str] = []
    service = AnnotationSyncService(
        parent=QObject(),
        project_state=project_state,
        runtime_cache=AnnotationCacheRuntime(),
        debug_trace=traces.append,
    )
    workflow = _FakeWorkflowController()
    service.set_render_annotation_visibility_callback(
        workflow.render_annotation_visibility,
    )
    return service, workflow, traces


def test_set_all_annotations_visibility_updates_each_annotation_and_refreshes() -> None:
    app_state.project.selected_image_annotations = [
        {"id": 1},
        {"id": "abc"},
        {"label": "fallback"},
        "ignore non-dict",
    ]
    app_state.project.annotation_visibility = {"keep": True}
    service, workflow, _traces = _build_service(app_state.project)

    service.set_all_annotations_visibility(False)

    assert app_state.project.annotation_visibility == {
        "keep": True,
        "id:1": False,
        "id:abc": False,
        "row:3": False,
    }
    assert workflow.refresh_calls == 1
