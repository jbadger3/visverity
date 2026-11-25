from __future__ import annotations

from dataclasses import dataclass

import pytest
from PySide6.QtCore import QObject

from visverity.annotation.types import BBoxAnnotation, CaptionAnnotation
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
) -> tuple[AnnotationSyncService, _FakeWorkflowController]:
    service = AnnotationSyncService(
        parent=QObject(),
        project_state=project_state,
        runtime_cache=AnnotationCacheRuntime(),
    )
    workflow = _FakeWorkflowController()
    service.set_render_annotation_visibility_callback(
        workflow.render_annotation_visibility,
    )
    return service, workflow


@pytest.mark.parametrize("visible", [False, True])
def test_set_all_annotations_visibility_updates_each_annotation_and_refreshes(
    visible: bool,
) -> None:
    app_state.project.selected_image_annotations = [
        BBoxAnnotation(id=1, class_id=0, bbox=(10.0, 20.0, 30.0, 40.0)),
        CaptionAnnotation(id="abc", caption="A test image"),
    ]
    app_state.project.annotation_visibility = {
        "keep": True,
        "id:1": not visible,
        "id:abc": not visible,
    }
    service, workflow = _build_service(app_state.project)

    service.set_all_annotations_visibility(visible)

    assert app_state.project.annotation_visibility == {
        "keep": True,
        "id:1": visible,
        "id:abc": visible,
    }
    assert workflow.refresh_calls == 1
