from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from visverity.state.app_state import AppState, app_state
from visverity.services.annotation_sync import AnnotationSyncService


@dataclass
class _FakeWorkflowController:
    refresh_calls: int = 0

    def render_annotation_visibility(self) -> None:
        self.refresh_calls += 1


class _FakeWindow:
    def findChild(self, _child_type: Any, object_name: str) -> None:
        del _child_type, object_name
        return None


def _build_service(
    app_state: AppState,
) -> tuple[AnnotationSyncService, _FakeWorkflowController, list[str]]:
    traces: list[str] = []
    service = AnnotationSyncService(
        window=_FakeWindow(),
        app_state=app_state,
        debug_trace=traces.append,
    )
    workflow = _FakeWorkflowController()
    service.wire_runtime(
        render_annotation_visibility=workflow.render_annotation_visibility,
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
    service, workflow, _traces = _build_service(app_state)

    service.set_all_annotations_visibility(False)

    assert app_state.project.annotation_visibility == {
        "keep": True,
        "id:1": False,
        "id:abc": False,
        "row:3": False,
    }
    assert workflow.refresh_calls == 1
