from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from visverity.state.app_state import AppState
from visverity.services.annotation_sync import AnnotationSyncService


@dataclass
class _FakeWorkflowController:
    refresh_calls: int = 0

    def refresh_annotation_visibility(self) -> None:
        self.refresh_calls += 1


class _FakeAnnotationView:
    def __init__(self, *, brush_drag_active: bool) -> None:
        self._brush_drag_active = brush_drag_active
        self.flush_calls = 0
        self.prepare_calls: list[str | None] = []

    def is_brush_drag_active(self) -> bool:
        return self._brush_drag_active

    def flush_brush_session(self) -> None:
        self.flush_calls += 1

    def prepare_brush_session(self, annotation_key: str | None) -> None:
        self.prepare_calls.append(annotation_key)


class _FakeWindow:
    def __init__(self, annotation_view: _FakeAnnotationView | None = None) -> None:
        self._annotation_view = annotation_view

    def findChild(self, _child_type: Any, object_name: str) -> _FakeAnnotationView | None:
        if object_name == "annotationView":
            return self._annotation_view
        return None


def _build_service(
    app_state: AppState,
    *,
    annotation_view: _FakeAnnotationView | None = None,
) -> tuple[AnnotationSyncService, _FakeWorkflowController, dict[str, int], list[str]]:
    traces: list[str] = []
    counters = {"button_updates": 0}
    service = AnnotationSyncService(
        window=_FakeWindow(annotation_view=annotation_view),
        app_state=app_state,
        debug_trace=traces.append,
        update_change_annotation_category_button_state=lambda: counters.__setitem__(
            "button_updates", counters["button_updates"] + 1
        ),
    )
    workflow = _FakeWorkflowController()
    service.wire_runtime(
        workflow_controller=workflow,
        sam_manager=None,
        view_controller=annotation_view,
    )
    return service, workflow, counters, traces


def test_handle_annotation_selected_flushes_and_prepares_brush_session() -> None:
    app_state = AppState()
    app_state.tool.current_tool_mode = "brush"
    app_state.selection.selected_annotation_key = "id:1"
    annotation_view = _FakeAnnotationView(brush_drag_active=False)
    service, workflow, counters, _traces = _build_service(app_state, annotation_view=annotation_view)

    service.handle_annotation_selected("id:2")

    assert app_state.selection.selected_annotation_key == "id:2"
    assert annotation_view.flush_calls == 1
    assert annotation_view.prepare_calls == ["id:2"]
    assert workflow.refresh_calls == 1
    assert counters["button_updates"] == 1


def test_handle_annotation_selected_skips_flush_during_active_brush_drag() -> None:
    app_state = AppState()
    app_state.tool.current_tool_mode = "brush"
    app_state.selection.selected_annotation_key = "id:1"
    annotation_view = _FakeAnnotationView(brush_drag_active=True)
    service, workflow, counters, _traces = _build_service(app_state, annotation_view=annotation_view)

    service.handle_annotation_selected("id:2")

    assert annotation_view.flush_calls == 0
    assert annotation_view.prepare_calls == ["id:2"]
    assert workflow.refresh_calls == 1
    assert counters["button_updates"] == 1


def test_set_modality_visibility_updates_state_and_refreshes() -> None:
    app_state = AppState()
    service, workflow, _counters, _traces = _build_service(app_state)

    service.set_modality_visibility("Bounding Box", False)

    assert app_state.project.modality_visibility == {"Bounding Box": False}
    assert workflow.refresh_calls == 1


def test_set_all_annotations_visibility_updates_each_annotation_and_refreshes() -> None:
    app_state = AppState()
    app_state.project.selected_image_annotations = [
        {"id": 1},
        {"id": "abc"},
        {"label": "fallback"},
        "ignore non-dict",
    ]
    app_state.project.annotation_visibility = {"keep": True}
    service, workflow, _counters, _traces = _build_service(app_state)

    service.set_all_annotations_visibility(False)

    assert app_state.project.annotation_visibility == {
        "keep": True,
        "id:1": False,
        "id:abc": False,
        "row:3": False,
    }
    assert workflow.refresh_calls == 1
