"""Behavioral tests for AnnotationWorkflowController.

These tests protect the workflow-level contracts that must survive refactors:
- class changes only create undoable commands when a real change is accepted
- SAM preview commits only create annotations from valid preview state
- SAM commit side effects clear transient preview state after persistence
- bulk delete behavior computes removed rows and selected-row updates correctly

This suite is intentionally not an app wiring or startup suite. Its purpose is to
lock down the controller's decision logic and the command payloads it hands to the
undo stack so that composition changes in app.py and app_services.py do not alter
annotation workflow behavior.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from pathlib import Path
import sqlite3
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

from visverity.annotation.image_loader import ImageLoadResult
from visverity.annotation import annotation_workflow_controller as workflow_module
from visverity.annotation.annotation_cache import (
    AnnotationCache,
)
from visverity.annotation.annotation_workflow_controller import (
    AnnotationWorkflowController,
)
from visverity.annotation.types import (
    Annotation,
    BBoxAnnotation,
    CaptionAnnotation,
    ImageClassAnnotation,
    MaskAnnotation,
    PolygonAnnotation,
    RLEMask,
)
from visverity.projects.index_models import MediaRecord
from visverity.projects.project import AnnotationLoadResult, Project
from visverity.projects.external_mutation import ExternalMutationLease
from visverity.dataset.project_workspace_dataset_provider import (
    ProjectWorkspaceDatasetProvider,
)
from visverity.dataset.project_workspace_dataset_writer import (
    ProjectWorkspaceDatasetWriter,
)
from visverity.dataset.workspace_dataset_view import WorkspaceDatasetView
from visverity.sam.model_registry import MODEL_REGISTRY
from visverity.state.sam_preview_masks import CroppedPreviewMasks
from visverity.state.app_state import AppState, app_state
from visverity.services.undo.undo_commands import (
    DeleteImageAnnotationsCommand,
    ReplaceImageAnnotationsCommand,
    UpdateAnnotationBBoxCommand,
    UpdateAnnotationMaskCommand,
    UpdateAnnotationPolygonCommand,
)
from visverity.services.undo.undo_manager import UndoManager


class _FakeWindow:
    def __init__(self, annotation_view: Any | None = None) -> None:
        self._annotation_view = annotation_view
        self.status_messages: list[tuple[str, int]] = []
        self.overlay_clicks = 0

    def findChild(self, _child_type: Any, object_name: str) -> Any | None:
        if object_name == "annotationView":
            return self._annotation_view
        return None

    def statusBar(self) -> "_FakeWindow":
        return self

    def showMessage(self, message: str, timeout: int) -> None:
        self.status_messages.append((message, timeout))

    def on_overlay_annotation_clicked(self) -> None:
        self.overlay_clicks += 1


def _typed_project_stub(path: Path) -> Project:
    return SimpleNamespace(path=path)  # type: ignore[return-value]


def _media_record(media_id: int) -> MediaRecord:
    return MediaRecord(
        id=media_id, rel_path=None, width=None, height=None, media_type="image"
    )


def _bbox_annotation(annotation_id: int, class_id: int = 1) -> BBoxAnnotation:
    return BBoxAnnotation(
        id=annotation_id, class_id=class_id, bbox=(0.0, 0.0, 10.0, 10.0)
    )


def _caption_annotation(annotation_id: int, caption: str) -> CaptionAnnotation:
    return CaptionAnnotation(id=annotation_id, caption=caption)


def _image_class_annotation(
    annotation_id: int, class_id: int = 1
) -> ImageClassAnnotation:
    return ImageClassAnnotation(id=annotation_id, class_id=class_id)


class _FakeSignal:
    def __init__(self) -> None:
        self._callbacks: list[Any] = []

    def connect(self, callback: Any) -> None:
        self._callbacks.append(callback)

    def emit(self, *args: Any, **kwargs: Any) -> None:
        for callback in list(self._callbacks):
            callback(*args, **kwargs)


class _FakeAnnotationView:
    def __init__(self) -> None:
        self.cleared = 0
        self.images: list[Any] = []
        self.sam_prompts: list[Any] = []

    def clear_image(self) -> None:
        self.cleared += 1

    def set_image(self, pixmap: Any) -> None:
        self.images.append(pixmap)

    def set_sam_prompt_overlays(self, sam_prompts: list[Any]) -> None:
        self.sam_prompts = list(sam_prompts)


class _FakeAnnotationViewController:
    def __init__(self, annotation_view: _FakeAnnotationView) -> None:
        self.annotation_view = annotation_view
        self.request_add_bbox = _FakeSignal()
        self.request_add_polygon = _FakeSignal()
        self.request_overlay_selected = _FakeSignal()
        self.request_update_bbox_geometry = _FakeSignal()
        self.request_update_polygon_geometry = _FakeSignal()
        self.request_add_sam_point = _FakeSignal()
        self.request_add_sam_box = _FakeSignal()
        self.request_reset_sam_preview = _FakeSignal()
        self.tool_modes: list[str] = []
        self.flush_brush_calls = 0
        self.prepare_brush_calls: list[Any] = []
        self.polygon_draw_start_guard: Any = None
        self.mask_edit_handlers: dict[str, Any] = {}
        self.bbox_overlays: list[Any] = []
        self.polygon_overlays: list[Any] = []
        self.mask_overlays: list[Any] = []
        self.point_overlays: list[Any] = []

    def clear_image(self) -> None:
        self.annotation_view.clear_image()

    def set_image(self, pixmap: Any) -> None:
        self.annotation_view.set_image(pixmap)

    def set_tool_mode(self, mode_name: str) -> None:
        self.tool_modes.append(mode_name)

    def flush_brush_session(self) -> None:
        self.flush_brush_calls += 1

    def prepare_brush_session(self, selected_annotation_key: Any) -> None:
        self.prepare_brush_calls.append(selected_annotation_key)

    def set_polygon_draw_start_guard(self, callback: Any) -> None:
        self.polygon_draw_start_guard = callback

    def set_mask_edit_handlers(self, **handlers: Any) -> None:
        self.mask_edit_handlers = dict(handlers)

    def clear_overlays(self) -> None:
        self.bbox_overlays = []
        self.polygon_overlays = []
        self.mask_overlays = []
        self.point_overlays = []

    def set_bbox_overlays(self, overlays: list[Any]) -> None:
        self.bbox_overlays = list(overlays)

    def set_segmentation_overlays(
        self, polygon_overlays: list[Any], mask_overlays: list[Any]
    ) -> None:
        self.polygon_overlays = list(polygon_overlays)
        self.mask_overlays = list(mask_overlays)

    def set_point_overlays(self, point_overlays: list[Any]) -> None:
        self.point_overlays = list(point_overlays)


@dataclass
class _FakeUndoManager:
    commands: list[Any] = field(default_factory=list)
    blocked: bool = False

    def set_annotation_guard(self, guard: Any) -> None:
        pass

    def set_blocked(self, blocked: bool) -> None:
        self.blocked = blocked

    def push_command(self, command: Any) -> None:
        if not self.blocked:
            self.commands.append(command)


@dataclass
class _FakeRuntime:
    sam_controller: Any = None


@dataclass
class _FakeAnnotationSyncState:
    last_tool_mode: str = ""


@dataclass
class _FakeAnnotationSyncService:
    annotation_cache: AnnotationCache
    state: _FakeAnnotationSyncState = field(default_factory=_FakeAnnotationSyncState)
    render_annotation_visibility_callback: Any = None

    def set_render_annotation_visibility_callback(self, callback: Any) -> None:
        self.render_annotation_visibility_callback = callback

    def refresh_annotation_visibility(self) -> None:
        return None


class _FakeSAMManager:
    def __init__(self, runtime: _FakeRuntime) -> None:
        self._runtime = runtime
        self.point_prompts: list[tuple[float, float, str]] = []
        self.box_prompts: list[tuple[float, float, float, float, str]] = []

    def clear_prompts(self) -> None:
        controller = self._runtime.sam_controller
        if hasattr(controller, "clear_prompts"):
            controller.clear_prompts()

    def reset_pending_preview(self) -> bool:
        return False

    def add_point_prompt(self, x: float, y: float, label: str) -> None:
        self.point_prompts.append((x, y, label))

    def add_box_prompt(
        self, x0: float, y0: float, x1: float, y1: float, label: str
    ) -> None:
        self.box_prompts.append((x0, y0, x1, y1, label))


@dataclass
class _FakeWorkspaceDatasetView:
    media_load_result_by_path: dict[Path | None, Any] = field(default_factory=dict)
    resolved_media_by_path: dict[Path, Any] = field(default_factory=dict)
    snapshot_by_media_id: dict[int, Any] = field(default_factory=dict)
    load_media_calls: list[tuple[int | None, Path | str | None]] = field(
        default_factory=list
    )
    resolve_calls: list[tuple[int | None, Path | str | None]] = field(
        default_factory=list
    )
    select_calls: list[int | None] = field(default_factory=list)
    replace_calls: list[tuple[int | None, list[Annotation], str]] = field(
        default_factory=list
    )
    update_calls: list[tuple[int | None, str, Annotation]] = field(default_factory=list)
    delete_calls: list[tuple[int | None, list[str], str]] = field(default_factory=list)
    replace_ok: bool = True
    update_ok: bool = True
    delete_ok: bool = True
    replace_error: str | None = None
    replace_published: bool = False
    replace_load_failed: bool = False
    update_error: str | None = None
    delete_error: str | None = None

    def resolve_media(
        self,
        *,
        media_id: int | None = None,
        media_path: Path | str | None = None,
    ) -> Any:
        self.resolve_calls.append((media_id, media_path))
        if media_path is None:
            return None
        return self.resolved_media_by_path.get(Path(media_path))

    def select_media(self, media_id: int | None, *, reload: bool = False) -> Any:
        self.select_calls.append(media_id)
        if media_id is None:
            return None
        return self.snapshot_by_media_id.get(int(media_id))

    def load_media(
        self,
        *,
        media_id: int | None = None,
        media_path: Path | str | None = None,
    ) -> ImageLoadResult:
        self.load_media_calls.append((media_id, media_path))
        if media_id is not None:
            media_item = next(
                (
                    item
                    for item in self.resolved_media_by_path.values()
                    if getattr(item, "media_id", None) == int(media_id)
                ),
                None,
            )
            resolved_path = getattr(media_item, "absolute_path", None)
            return self.media_load_result_by_path.get(
                Path(resolved_path) if isinstance(resolved_path, (str, Path)) else None,
                SimpleNamespace(image_path=resolved_path, pixmap=None, error=None),
            )
        lookup_path = None if media_path is None else Path(media_path)
        return self.media_load_result_by_path.get(
            lookup_path,
            SimpleNamespace(image_path=lookup_path, pixmap=None, error=None),
        )

    def replace_annotations(
        self,
        *,
        media_id: int | None,
        annotations: list[Annotation],
        reason: str,
    ) -> Any:
        self.replace_calls.append((media_id, list(annotations), reason))
        return SimpleNamespace(
            ok=self.replace_ok,
            error=self.replace_error,
            published=self.replace_published,
            load_failed=self.replace_load_failed,
        )

    def update_annotation(
        self,
        *,
        media_id: int | None,
        annotation_key: str,
        annotation: Annotation,
    ) -> Any:
        self.update_calls.append((media_id, annotation_key, annotation))
        return SimpleNamespace(ok=self.update_ok, error=self.update_error)

    def delete_annotations(
        self,
        *,
        media_id: int | None,
        annotation_keys: list[str],
        reason: str,
    ) -> Any:
        self.delete_calls.append((media_id, list(annotation_keys), reason))
        return SimpleNamespace(ok=self.delete_ok, error=self.delete_error)


@dataclass
class _FakeServices:
    undo_manager: _FakeUndoManager
    runtime: _FakeRuntime
    annotation_cache: AnnotationCache
    annotation_sync: _FakeAnnotationSyncService
    sam_manager: _FakeSAMManager
    annotation_io: Any
    workspace_dataset_view: _FakeWorkspaceDatasetView


class _FakeClassesListController:
    def __init__(self, selected_class_id: int | None) -> None:
        self._selected_class_id = selected_class_id

    def selected_class_id(self) -> int | None:
        return self._selected_class_id


class _FakeAnnotationsListController:
    def __init__(self, selected_keys: list[Any]) -> None:
        self._selected_keys = selected_keys
        self.rows: list[Any] = []
        self.last_selected_keys: list[Any] = []

    def selected_annotation_keys(self) -> list[Any]:
        return list(self._selected_keys)

    def clear(self) -> None:
        self.rows = []
        self.last_selected_keys = []

    def set_annotations(self, rows: list[Any], selected_keys: list[Any]) -> None:
        self.rows = list(rows)
        self.last_selected_keys = list(selected_keys)


def _build_controller(
    app_state: AppState,
    *,
    classes_selected_id: int | None = 1,
    selected_keys: list[Any] | None = None,
    window: _FakeWindow | None = None,
    workspace_dataset_view: _FakeWorkspaceDatasetView | None = None,
    view_controller: Any | None = None,
) -> tuple[
    AnnotationWorkflowController,
    _FakeServices,
]:
    def _classes_list_controller() -> _FakeClassesListController:
        return _FakeClassesListController(classes_selected_id)

    def _annotations_list_controller() -> _FakeAnnotationsListController:
        return _FakeAnnotationsListController(selected_keys or [])

    runtime = _FakeRuntime(sam_controller=None)
    annotation_cache = AnnotationCache()
    services = _FakeServices(
        undo_manager=_FakeUndoManager(),
        runtime=runtime,
        annotation_cache=annotation_cache,
        annotation_sync=_FakeAnnotationSyncService(annotation_cache=annotation_cache),
        sam_manager=_FakeSAMManager(runtime),
        annotation_io=object(),
        workspace_dataset_view=workspace_dataset_view or _FakeWorkspaceDatasetView(),
    )
    app_state.workspace_dataset_view = services.workspace_dataset_view  # type: ignore[assignment]

    target_window = window or _FakeWindow()
    target_view_controller = view_controller or _FakeAnnotationViewController(
        _FakeAnnotationView()
    )

    controller = AnnotationWorkflowController(
        target_window,  # type: ignore
        app_state,
        app_services=services,  # type: ignore
        selected_class_id=_classes_list_controller().selected_class_id,  # type: ignore
        annotations_tableview_controller=_annotations_list_controller(),  # type: ignore
        annotation_view_controller=target_view_controller,  # type: ignore
    )
    return controller, services


# -----------------------------------------------------------------------------
# Class change workflow
# These tests document the guardrails around class changes so refactors do not
# accidentally push undo commands for invalid selection state, cancelled dialogs,
# or no-op class choices.
# -----------------------------------------------------------------------------


def test_preview_render_uses_request_id_only_for_matching_masks(monkeypatch) -> None:
    from visverity.app_support import performance_trace as perf

    monkeypatch.setenv("VISVERITY_PERFORMANCE_TRACE", "1")
    state = AppState()
    state.selection.selected_image_path = Path("/project/media/image.png")
    masks = np.ones((1, 2, 2), dtype=np.uint8)
    state.sam.sam_current_masks = masks
    controller, services = _build_controller(state)
    monkeypatch.setattr(controller, "_ensure_annotation_cache", lambda **kwargs: [])
    monkeypatch.setattr(
        services.sam_manager,
        "trace_preview_request_id",
        lambda value: 42 if value is masks else None,
        raising=False,
    )
    observed = []
    monkeypatch.setattr(
        controller._annotation_view_controller,
        "set_segmentation_overlays",
        lambda *args: observed.append(perf.current_request_id()),
    )
    controller.render_annotation_visibility()
    state.sam.sam_current_masks = masks.copy()
    controller.render_annotation_visibility()
    assert observed == [42, None]
    assert perf.current_request_id() is None


def test_annotation_table_update_trace_preserves_rows_and_load_context(
    monkeypatch, caplog
) -> None:
    import logging

    from visverity.annotation.shared.transform_utils import (
        build_annotation_render_entry,
    )
    from visverity.app_support import performance_trace as perf

    monkeypatch.setenv("VISVERITY_PERFORMANCE_TRACE", "1")
    caplog.set_level(logging.INFO, logger="visverity.performance")
    state = AppState()
    state.selection.selected_image_path = Path("/project/media/image.png")
    annotation = BBoxAnnotation(id=1, class_id=1, bbox=(0.0, 0.0, 5.0, 5.0))
    state.project.selected_image_annotations = [annotation]
    controller, _services = _build_controller(state)
    monkeypatch.setattr(
        controller,
        "_ensure_annotation_cache",
        lambda **kwargs: [build_annotation_render_entry(annotation, 1)],
    )
    with perf.annotation_load_context(77):
        controller.render_annotation_visibility()

    records = [
        record.fields
        for record in caplog.records
        if record.name == "visverity.performance"
        and record.fields["event"] == "render.annotation_table_update"
    ]
    assert len(records) == 1
    assert records[0]["row_count"] == 1
    assert records[0]["annotation_load_id"] == 77
    assert records[0]["duration_ms"] >= 0
    assert controller._annotations_tableview_controller.rows[0][0] == "id:1"


def test_sam_preview_overlays_crop_losslessly_and_preserve_review_state(
    monkeypatch,
) -> None:
    from visverity.ui.main_window.annotation_view.annotation_overlay_renderer import (
        build_mask_rgba,
    )

    state = AppState()
    state.selection.selected_image_path = Path("/project/media/image.png")
    masks = np.zeros((4, 9, 11), dtype=np.uint8)
    masks[1, 1:3, 1:3] = 1
    masks[2, 2:7, 3:8] = 1
    masks[2, 4, 5] = 0
    masks[2, 7, 8] = 1
    masks[3, 0, 10] = 1
    original_masks = masks.copy()
    state.sam.sam_current_masks = masks
    state.sam.sam_review_selection = [False, True, True]
    state.sam.sam_review_active_mask_index = 2
    controller, _services = _build_controller(state)
    monkeypatch.setattr(controller, "_ensure_annotation_cache", lambda **kwargs: [])

    controller.render_annotation_visibility()

    overlays = controller._annotation_view_controller.mask_overlays
    assert [overlay[5].annotation_key for overlay in overlays] == [
        "sam_preview:2",
        "sam_preview:3",
    ]
    assert overlays[0][1].shape == (6, 6)
    assert overlays[0][4] == (3.0, 2.0)
    assert overlays[1][1].shape == (1, 1)
    assert overlays[1][4] == (10.0, 0.0)
    assert np.shares_memory(overlays[0][1], masks)
    assert np.shares_memory(overlays[1][1], masks)
    assert overlays[0][5].selected
    assert not overlays[1][5].selected
    for overlay, index in zip(overlays, (2, 3)):
        _, cropped, anchor, id_anchor, (x, y), _ = overlay
        ys, xs = np.nonzero(masks[index])
        assert anchor == id_anchor == (float(xs.mean()), float(ys.mean()))
        reconstructed = np.zeros_like(masks[index])
        reconstructed[
            int(y) : int(y) + cropped.shape[0], int(x) : int(x) + cropped.shape[1]
        ] = cropped
        np.testing.assert_array_equal(reconstructed, masks[index])
        for show_border in (False, True):
            full_rgba = build_mask_rgba(
                masks[index], (12, 34, 56, 80), show_border=show_border
            )
            cropped_rgba = build_mask_rgba(
                cropped, (12, 34, 56, 80), show_border=show_border
            )
            rebuilt_rgba = np.zeros_like(full_rgba)
            rebuilt_rgba[
                int(y) : int(y) + cropped.shape[0],
                int(x) : int(x) + cropped.shape[1],
            ] = cropped_rgba
            np.testing.assert_array_equal(rebuilt_rgba, full_rgba)
    assert state.sam.sam_current_masks is masks
    np.testing.assert_array_equal(masks, original_masks)


def test_sam_preview_review_skips_empty_and_negative_only_masks(monkeypatch) -> None:
    state = AppState()
    state.selection.selected_image_path = Path("/project/media/image.png")
    masks = np.zeros((4, 3, 3), dtype=np.int16)
    masks[0, 0, 0] = -1
    masks[1, 1, 1] = 1
    masks[3, 0, 0] = -1
    masks[3, 2, 2] = 1
    state.sam.sam_current_masks = masks
    state.sam.sam_review_selection = [False, True]
    controller, _services = _build_controller(state)
    monkeypatch.setattr(controller, "_ensure_annotation_cache", lambda **kwargs: [])

    controller.render_annotation_visibility()

    overlays = controller._annotation_view_controller.mask_overlays
    assert [overlay[5].annotation_key for overlay in overlays] == ["sam_preview:3"]
    assert overlays[0][4] == (0.0, 0.0)
    assert overlays[0][2] == (1.0, 1.0)
    np.testing.assert_array_equal(overlays[0][1], masks[3].astype(np.uint8))


def test_compact_sam_preview_renders_and_commits_in_image_coordinates(
    monkeypatch,
) -> None:
    from pycocotools import mask as coco_mask

    state = AppState()
    state.selection.selected_image_path = Path("/project/media/image.png")
    state.project.selected_image_info = _media_record(42)
    state.sam.sam_current_masks = CroppedPreviewMasks(
        (8, 10),
        (np.empty((0, 0), dtype=np.uint8), np.array([[1, 0], [1, 1]], dtype=np.uint8)),
        ((0, 0), (4, 3)),
    )
    state.sam.sam_current_scores = [0.2, 0.8]
    state.sam.sam_review_selection = [True]
    controller, services = _build_controller(state)
    monkeypatch.setattr(controller, "_ensure_annotation_cache", lambda **kwargs: [])

    controller.render_annotation_visibility()
    overlay = controller._annotation_view_controller.mask_overlays[0]
    assert overlay[4] == (4.0, 3.0)
    assert overlay[5].annotation_key == "sam_preview:1"
    np.testing.assert_array_equal(overlay[1], [[1, 0], [1, 1]])

    controller.commit_sam_preview_annotations()
    annotation = services.undo_manager.commands[0].new_annotations[-1]
    decoded = coco_mask.decode(
        {
            "size": list(annotation.segmentation.size),
            "counts": annotation.segmentation.counts,
        }
    )
    expected = np.zeros((8, 10), dtype=np.uint8)
    expected[3:5, 4:6] = [[1, 0], [1, 1]]
    np.testing.assert_array_equal(decoded, expected)
    assert annotation.score == 0.8


def test_render_sam_boxes_keeps_positive_and_negative_prompts(monkeypatch) -> None:
    state = AppState()
    state.selection.selected_image_path = Path("/project/media/image.png")
    controller, _services = _build_controller(state)
    monkeypatch.setattr(controller, "_ensure_annotation_cache", lambda **kwargs: [])
    state.sam.sam_box_prompts = [
        (1.0, 2.0, 11.0, 22.0, "pos"),
        (20.0, 30.0, 25.0, 40.0, "neg"),
    ]

    controller.render_annotation_visibility()

    view = controller._annotation_view_controller
    assert len(view.bbox_overlays) == 2
    assert [overlay[1] for overlay in view.bbox_overlays] == [
        (1.0, 2.0, 10.0, 20.0),
        (20.0, 30.0, 5.0, 10.0),
    ]
    presentations = [overlay[2] for overlay in view.bbox_overlays]
    assert [item.annotation_key for item in presentations] == [
        "sam_box_prompt:0",
        "sam_box_prompt:1",
    ]
    assert [item.label for item in presentations] == ["SAM +", "SAM -"]
    assert [item.color.name() for item in presentations] == ["#00ff00", "#ff4040"]


def test_failed_annotation_save_retains_snapshot_until_retry_succeeds() -> None:
    state = AppState()
    state.project.current_project = SimpleNamespace(path=Path("/project"))
    state.project.selected_image_info = SimpleNamespace(id=7)
    state.selection.selected_image_path = Path("/project/media/a.png")
    state.project.selected_image_annotations = [
        BBoxAnnotation(id=1, class_id=1, bbox=(1, 2, 3, 4))
    ]
    view = _FakeWorkspaceDatasetView(replace_ok=False, replace_error="disk full")
    controller, services = _build_controller(state, workspace_dataset_view=view)
    assert not controller._persist_annotations_replace(reason="Edit")
    assert controller.has_pending_annotation_saves
    current = state.project.selected_image_annotations[0]
    assert isinstance(current, BBoxAnnotation)
    state.project.selected_image_annotations[0] = replace(
        current, bbox=(99.0, 2.0, 3.0, 4.0)
    )

    errors = controller.save_pending_annotation_changes()
    assert errors and "disk full" in errors[0]
    assert controller.has_pending_annotation_saves
    view.replace_ok = True
    assert controller.save_pending_annotation_changes() == []
    assert not controller.has_pending_annotation_saves
    assert view.replace_calls[-1][1] == [
        BBoxAnnotation(id=1, class_id=1, bbox=(1, 2, 3, 4))
    ]


def test_pending_annotation_patch_retries_the_complete_file() -> None:
    state = AppState()
    state.project.current_project = SimpleNamespace(path=Path("/project"))
    state.project.selected_image_info = SimpleNamespace(id=7)
    state.selection.selected_image_path = Path("/project/media/a.png")
    state.project.selected_image_annotations = [
        CaptionAnnotation(id=1, caption="first edit")
    ]
    view = _FakeWorkspaceDatasetView(update_ok=False, update_error="disk full")
    controller, services = _build_controller(state, workspace_dataset_view=view)
    assert not controller._persist_annotation_patch(
        annotation_key="id:1",
        annotation=CaptionAnnotation(id=1, caption="first edit"),
    )
    state.project.selected_image_annotations.append(
        CaptionAnnotation(id=2, caption="second edit")
    )
    assert controller._persist_annotation_patch(
        annotation_key="id:2",
        annotation=CaptionAnnotation(id=2, caption="second edit"),
    )
    assert len(view.update_calls) == 1
    assert view.replace_calls[-1][1] == state.project.selected_image_annotations
    assert not controller.has_pending_annotation_saves


def test_pending_annotation_saves_keep_each_image_snapshot() -> None:
    state = AppState()
    state.project.current_project = SimpleNamespace(path=Path("/project"))
    view = _FakeWorkspaceDatasetView(replace_ok=False, replace_error="disk full")
    controller, services = _build_controller(state, workspace_dataset_view=view)
    for media_id, name in [(7, "a"), (12, "b")]:
        state.project.selected_image_info = SimpleNamespace(id=media_id)
        state.selection.selected_image_path = Path(f"/project/media/{name}.png")
        state.project.selected_image_annotations = [_caption_annotation(media_id, name)]
        assert not controller._persist_annotations_replace(reason="Edit")
    view.replace_ok = True
    assert controller.save_pending_annotation_changes() == []
    assert view.replace_calls[-2][0:2] == (7, [CaptionAnnotation(id=7, caption="a")])
    assert view.replace_calls[-1][0:2] == (12, [CaptionAnnotation(id=12, caption="b")])
    assert not controller.has_pending_annotation_saves


def test_reloading_an_image_preserves_its_failed_edits() -> None:
    state = AppState()
    image_path = Path("/project/media/a.png")
    state.project.current_project = SimpleNamespace(path=Path("/project"))
    state.project.selected_image_info = SimpleNamespace(id=7)
    state.selection.selected_image_path = image_path
    state.project.selected_image_annotations = [
        CaptionAnnotation(id=1, caption="unsaved")
    ]
    view = _FakeWorkspaceDatasetView(
        replace_ok=False,
        replace_error="disk full",
        resolved_media_by_path={image_path: SimpleNamespace(media_id=7)},
        snapshot_by_media_id={
            7: SimpleNamespace(
                annotation_path=Path("/project/annotations/a.jsonl"),
                annotations=[CaptionAnnotation(id=1, caption="saved")],
                image_info=SimpleNamespace(id=7),
            )
        },
    )
    controller, services = _build_controller(state, workspace_dataset_view=view)
    assert not controller._persist_annotations_replace(reason="Edit")
    state.project.selected_image_annotations = []
    controller.load_selected_image_data(image_path)
    assert state.project.selected_image_annotations == [
        CaptionAnnotation(id=1, caption="unsaved")
    ]
    assert controller.has_pending_annotation_saves


def test_load_failure_blocks_edits_and_preserves_pending_until_reload() -> None:
    state = AppState()
    image_path = Path("/project/media/a.png")
    annotation_path = Path("/project/annotations/a.png.jsonl")
    state.project.current_project = SimpleNamespace(path=Path("/project"))
    state.project.selected_image_info = SimpleNamespace(id=7)
    state.selection.selected_image_path = image_path
    pending = CaptionAnnotation(id=1, caption="unsaved")
    state.project.selected_image_annotations = [pending]
    view = _FakeWorkspaceDatasetView(
        replace_ok=False,
        replace_error="disk full",
        resolved_media_by_path={image_path: SimpleNamespace(media_id=7)},
    )
    controller, services = _build_controller(state, workspace_dataset_view=view)
    assert not controller._persist_annotations_replace(reason="Edit")

    def failed_load(media_id: int | None, *, reload: bool = False) -> Any:
        raise ValueError(f"Unable to load annotations: {annotation_path}")

    view.select_media = failed_load  # type: ignore[method-assign]
    controller.load_selected_image_data(image_path)
    assert services.undo_manager.blocked
    assert str(annotation_path) in controller._window.status_messages[-1][0]
    assert state.project.selected_image_annotations == [pending]
    controller.replace_annotations([CaptionAnnotation(id=2, caption="new")])
    controller.on_request_add_bbox(0, 0, 10, 10)
    assert services.undo_manager.commands == []
    assert controller.save_pending_annotation_changes()
    assert controller.has_pending_annotation_saves

    view.select_media = lambda media_id, **kwargs: SimpleNamespace(  # type: ignore[method-assign]
        annotation_path=annotation_path,
        image_info=SimpleNamespace(id=7),
        annotations=[],
    )
    controller.load_selected_image_data(image_path)
    assert not services.undo_manager.blocked
    assert state.project.selected_image_annotations == [pending]
    view.replace_ok = True
    assert controller.save_pending_annotation_changes() == []
    assert not controller.has_pending_annotation_saves


@pytest.mark.parametrize("failure_point", ["resolve", "select"])
def test_sqlite_load_failure_preserves_pending_until_reload(
    failure_point: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    state = AppState()
    image_path = Path("/project/media/a.png")
    state.project.current_project = SimpleNamespace(path=Path("/project"))
    state.project.selected_image_info = SimpleNamespace(id=7)
    state.selection.selected_image_path = image_path
    pending = CaptionAnnotation(id=1, caption="unsaved")
    state.project.selected_image_annotations = [pending]
    snapshot = SimpleNamespace(
        annotation_path=Path("/project/annotations/a.png.jsonl"),
        image_info=SimpleNamespace(id=7),
        annotations=[],
    )
    view = _FakeWorkspaceDatasetView(
        replace_ok=False,
        replace_error="disk full",
        resolved_media_by_path={image_path: SimpleNamespace(media_id=7)},
        snapshot_by_media_id={7: snapshot},
    )
    controller, services = _build_controller(state, workspace_dataset_view=view)
    assert not controller._persist_annotations_replace(reason="Edit")

    def fail(*args: Any, **kwargs: Any) -> Any:
        raise sqlite3.OperationalError("database unavailable")

    with monkeypatch.context() as patch:
        if failure_point == "resolve":
            patch.setattr(view, "resolve_media", fail)
        else:
            patch.setattr(view, "select_media", fail)
        controller.load_selected_image_data(image_path)
    assert services.undo_manager.blocked
    assert "database unavailable" in controller._window.status_messages[-1][0]
    assert state.project.selected_image_annotations == [pending]
    assert controller.has_pending_annotation_saves
    assert controller.save_pending_annotation_changes()

    controller.load_selected_image_data(image_path)
    assert not services.undo_manager.blocked
    assert state.project.selected_image_annotations == [pending]
    view.replace_ok = True
    assert controller.save_pending_annotation_changes() == []


def test_published_coco_import_failure_blocks_stale_edits_until_reload(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, qapp: Any
) -> None:
    import orjson

    from visverity.importers.coco import CocoImportWorker
    from visverity.importers.import_wizard import ImportWizard
    from visverity.projects.project_index import ProjectIndex
    from visverity.ui.main_window.main_window_controller import MainWindowController

    project = Project.create(tmp_path / "project")
    images = tmp_path / "images"
    images.mkdir()
    (images / "a.png").write_bytes(b"image")
    image_path = project.media_dir / "images" / "a.png"
    image_path.parent.mkdir()
    image_path.write_bytes(b"image")
    coco_path = tmp_path / "coco.json"
    coco_path.write_bytes(
        orjson.dumps(
            {
                "images": [{"id": 1, "file_name": "a.png"}],
                "categories": [{"id": 1, "name": "class"}],
                "annotations": [
                    {"image_id": 1, "category_id": 1, "bbox": [0, 0, 10, 10]}
                ],
            }
        )
    )
    index = project.get_index()
    try:
        index.upsert_media(rel_path="media/images/a.png")
    finally:
        index.close()
    writer = ProjectWorkspaceDatasetWriter(project=project)
    view = WorkspaceDatasetView(
        provider=ProjectWorkspaceDatasetProvider(project=project), writer=writer
    )
    state = AppState()
    state.project.current_project = project
    state.selection.selected_image_path = image_path
    controller, services = _build_controller(state)
    manager = UndoManager()
    manager.set_annotation_guard(controller._annotation_command_guard)
    services.undo_manager = manager  # type: ignore[assignment]
    state.workspace_dataset_view = view
    controller.load_selected_image_data(image_path)
    assert view.annotations_snapshot is not None
    snapshot_changes: list[object] = []
    view.annotationsSnapshotChanged.connect(snapshot_changes.append)
    pending = CaptionAnnotation(id=1, caption="unsaved")
    original_replace = writer.replace_annotations
    monkeypatch.setattr(
        writer,
        "replace_annotations",
        lambda **kwargs: SimpleNamespace(
            ok=False, error="disk full", published=False, load_failed=False
        ),
    )
    controller.replace_annotations([pending])
    monkeypatch.setattr(writer, "replace_annotations", original_replace)
    original_reconcile = ProjectIndex.reconcile_annotation_counts

    def fail_reconcile(*args: Any, **kwargs: Any) -> None:
        raise sqlite3.OperationalError("index unavailable")

    monkeypatch.setattr(ProjectIndex, "reconcile_annotation_counts", fail_reconcile)
    worker = CocoImportWorker(project.path, coco_path, images)
    wizard = ImportWizard(controller._window, object())  # type: ignore[arg-type]
    handler = SimpleNamespace(
        _app_state=state, annotation_workflow_controller=controller
    )
    wizard.importPublishedFailure.connect(
        lambda payload: MainWindowController._handle_published_import_failure(
            handler, payload
        )
    )
    failures: list[str] = []
    wizard.importFailed.connect(failures.append)
    worker.failed.connect(
        lambda message: wizard._on_coco_job_failed(worker, project.path, message)
    )
    worker.run()
    assert failures and "index unavailable" in failures[0]
    assert worker.published_media_paths == [image_path]
    assert view.annotations_snapshot is None
    assert view.select_media(view.selected_media_id) is None
    assert snapshot_changes[-1] is None
    published = project.annotation_path_for_image(image_path).read_bytes()
    assert published
    assert controller._editing_blocked
    assert controller.has_pending_annotation_saves
    assert state.project.selected_image_annotations == [pending]
    before_history = (manager.index(), manager.count())
    controller.replace_annotations([CaptionAnnotation(id=2, caption="stale")])
    manager.undo()
    assert (manager.index(), manager.count()) == before_history
    assert controller.save_pending_annotation_changes()
    assert project.annotation_path_for_image(image_path).read_bytes() == published
    monkeypatch.setattr(ProjectIndex, "reconcile_annotation_counts", original_reconcile)
    controller.load_selected_image_data(image_path)
    assert not controller._editing_blocked
    assert state.project.selected_image_annotations == [pending]
    assert controller.has_pending_annotation_saves


@pytest.mark.parametrize("operation", ["push", "undo", "redo"])
@pytest.mark.parametrize("failure", ["malformed", "unreadable"])
@pytest.mark.parametrize("timing", ["preflight", "writer_read", "save_read"])
def test_annotation_history_load_preflight_preserves_redo_and_snapshot(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    operation: str,
    failure: str,
    timing: str,
) -> None:
    project = Project.create(tmp_path / "project")
    image_path = project.media_dir / "a.png"
    index = project.get_index()
    try:
        index.upsert_media(rel_path="media/a.png")
    finally:
        index.close()
    view = WorkspaceDatasetView(
        provider=ProjectWorkspaceDatasetProvider(project=project),
        writer=ProjectWorkspaceDatasetWriter(project=project),
    )
    state = AppState()
    state.project.current_project = project
    state.selection.selected_image_path = image_path
    controller, services = _build_controller(state)
    manager = UndoManager()
    manager.set_annotation_guard(controller._annotation_command_guard)
    services.undo_manager = manager  # type: ignore[assignment]
    state.workspace_dataset_view = view
    controller.load_selected_image_data(image_path)

    first = CaptionAnnotation(id=1, caption="first")
    second = CaptionAnnotation(id=2, caption="second")
    attempted = CaptionAnnotation(id=3, caption="attempted")
    controller.replace_annotations([first])
    controller.replace_annotations([first, second])
    manager.undo()
    assert (manager.index(), manager.count()) == (1, 2)
    assert manager.can_undo() and manager.can_redo()
    before_annotations = list(state.project.selected_image_annotations)
    before_selection = list(state.selection.selected_annotation_keys)
    annotation_path = project.annotation_path_for_image(image_path)
    original = annotation_path.read_bytes()

    def corrupt() -> None:
        if failure == "malformed":
            annotation_path.write_bytes(b'{"broken":\n')
        else:
            annotation_path.unlink()
            annotation_path.mkdir()

    original_load = project.load_annotations_for_image
    if timing == "preflight":
        corrupt()
    else:
        reads = 0

        def load_then_corrupt(*args: Any, **kwargs: Any) -> Any:
            nonlocal reads
            result = original_load(*args, **kwargs)
            reads += 1
            if reads == (1 if timing == "writer_read" else 2):
                monkeypatch.setattr(
                    project, "load_annotations_for_image", original_load
                )
                corrupt()
            return result

        monkeypatch.setattr(project, "load_annotations_for_image", load_then_corrupt)

    def run_operation() -> None:
        if operation == "push":
            controller.replace_annotations([attempted])
        elif operation == "undo":
            manager.undo()
        else:
            manager.redo()

    run_operation()
    assert (manager.index(), manager.count()) == (1, 2)
    assert state.project.selected_image_annotations == before_annotations
    assert state.selection.selected_annotation_keys == before_selection
    assert str(annotation_path) in controller._window.status_messages[-1][0]
    assert not manager.can_undo() and not manager.can_redo()
    if failure == "unreadable":
        annotation_path.rmdir()
    annotation_path.write_bytes(original)
    run_operation()
    assert (manager.index(), manager.count()) == (1, 2)
    assert state.project.selected_image_annotations == before_annotations

    controller.load_selected_image_data(image_path)
    assert manager.can_undo() and manager.can_redo()
    run_operation()
    assert manager.index() == (0 if operation == "undo" else 2)
    assert state.project.selected_image_annotations == (
        []
        if operation == "undo"
        else [first, second]
        if operation == "redo"
        else [attempted]
    )


@pytest.mark.parametrize("timing", ["preflight", "later_read"])
def test_load_preflight_preserves_existing_pending_edits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, timing: str
) -> None:
    project = Project.create(tmp_path / "project")
    image_path = project.media_dir / "a.png"
    index = project.get_index()
    try:
        index.upsert_media(rel_path="media/a.png")
    finally:
        index.close()
    writer = ProjectWorkspaceDatasetWriter(project=project)
    view = WorkspaceDatasetView(
        provider=ProjectWorkspaceDatasetProvider(project=project),
        writer=writer,
    )
    state = AppState()
    state.project.current_project = project
    state.selection.selected_image_path = image_path
    controller, services = _build_controller(state)
    manager = UndoManager()
    manager.set_annotation_guard(controller._annotation_command_guard)
    services.undo_manager = manager  # type: ignore[assignment]
    state.workspace_dataset_view = view
    controller.load_selected_image_data(image_path)
    pending = CaptionAnnotation(id=1, caption="unsaved")
    original_replace = writer.replace_annotations
    monkeypatch.setattr(
        writer,
        "replace_annotations",
        lambda **kwargs: SimpleNamespace(
            ok=False, error="disk full", published=False, load_failed=False
        ),
    )
    controller.replace_annotations([pending])
    assert (manager.index(), manager.count()) == (1, 1)
    monkeypatch.setattr(writer, "replace_annotations", original_replace)
    annotation_path = project.annotation_path_for_image(image_path)
    if timing == "preflight":
        annotation_path.write_bytes(b"invalid json\n")
    else:
        original_load = project.load_annotations_for_image

        def load_then_corrupt(*args: Any, **kwargs: Any) -> Any:
            result = original_load(*args, **kwargs)
            monkeypatch.setattr(project, "load_annotations_for_image", original_load)
            annotation_path.write_bytes(b"invalid json\n")
            return result

        monkeypatch.setattr(project, "load_annotations_for_image", load_then_corrupt)

    controller.replace_annotations([CaptionAnnotation(id=2, caption="new")])
    assert (manager.index(), manager.count()) == (1, 1)
    assert state.project.selected_image_annotations == [pending]
    assert controller.has_pending_annotation_saves
    assert controller.save_pending_annotation_changes()

    annotation_path.write_bytes(b"")
    controller.load_selected_image_data(image_path)
    assert state.project.selected_image_annotations == [pending]
    assert controller.has_pending_annotation_saves
    assert controller.save_pending_annotation_changes() == []
    assert project.load_annotations_for_image(image_path).annotations == [pending]


@pytest.mark.parametrize("operation", ["push", "undo", "redo"])
def test_published_load_failure_keeps_history_transition(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, operation: str
) -> None:
    project = Project.create(tmp_path / "project")
    image_path = project.media_dir / "a.png"
    index = project.get_index()
    try:
        media_id = index.upsert_media(rel_path="media/a.png")
    finally:
        index.close()
    view = WorkspaceDatasetView(
        provider=ProjectWorkspaceDatasetProvider(project=project),
        writer=ProjectWorkspaceDatasetWriter(project=project),
    )
    state = AppState()
    state.project.current_project = project
    state.selection.selected_image_path = image_path
    controller, services = _build_controller(state)
    manager = UndoManager()
    manager.set_annotation_guard(controller._annotation_command_guard)
    services.undo_manager = manager  # type: ignore[assignment]
    state.workspace_dataset_view = view
    controller.load_selected_image_data(image_path)
    first = CaptionAnnotation(id=1, caption="first")
    second = CaptionAnnotation(id=2, caption="second")
    attempted = CaptionAnnotation(id=3, caption="attempted")
    controller.replace_annotations([first])
    controller.replace_annotations([first, second])
    manager.undo()

    original_save = project.save_annotations
    original_read = project._read_annotations

    def fail_read_after_save(*args: Any, **kwargs: Any) -> Any:
        result = original_save(*args, **kwargs)
        monkeypatch.setattr(
            project,
            "_read_annotations",
            lambda *args, **kwargs: AnnotationLoadResult(
                annotation_path=project.annotation_path_for_image(image_path),
                error="Unable to reload published annotations",
            ),
        )
        return result

    monkeypatch.setattr(project, "save_annotations", fail_read_after_save)
    if operation == "push":
        controller.replace_annotations([attempted])
        expected = [attempted]
    elif operation == "undo":
        manager.undo()
        expected = []
    else:
        manager.redo()
        expected = [first, second]
    assert (manager.index(), manager.count()) == (
        (0, 2) if operation == "undo" else (2, 2)
    )
    assert state.project.selected_image_annotations == expected
    assert controller.has_pending_annotation_saves
    assert not manager.can_undo() and not manager.can_redo()
    with sqlite3.connect(project.index_path) as connection:
        assert connection.execute(
            "SELECT 1 FROM pending_annotation_reconciliation WHERE media_id = ?",
            (media_id,),
        ).fetchone()

    monkeypatch.setattr(project, "save_annotations", original_save)
    monkeypatch.setattr(project, "_read_annotations", original_read)
    controller.load_selected_image_data(image_path)
    assert state.project.selected_image_annotations == expected
    assert controller.save_pending_annotation_changes() == []
    assert project.load_annotations_for_image(image_path).annotations == expected


def test_late_load_failure_restores_bbox_patch_and_redo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = Project.create(tmp_path / "project")
    image_path = project.media_dir / "a.png"
    index = project.get_index()
    try:
        index.upsert_media(rel_path="media/a.png")
        index.upsert_class(class_id=1, name="object", color=None)
    finally:
        index.close()
    view = WorkspaceDatasetView(
        provider=ProjectWorkspaceDatasetProvider(project=project),
        writer=ProjectWorkspaceDatasetWriter(project=project),
    )
    state = AppState()
    state.project.current_project = project
    state.selection.selected_image_path = image_path
    controller, services = _build_controller(state)
    manager = UndoManager()
    manager.set_annotation_guard(controller._annotation_command_guard)
    services.undo_manager = manager  # type: ignore[assignment]
    state.workspace_dataset_view = view
    controller.load_selected_image_data(image_path)
    original = _bbox_annotation(1)
    controller.replace_annotations([original])
    controller.replace_annotations([original, CaptionAnnotation(id=2, caption="redo")])
    manager.undo()
    annotation_path = project.annotation_path_for_image(image_path)
    payload = annotation_path.read_bytes()
    original_load = project.load_annotations_for_image

    def load_then_corrupt(*args: Any, **kwargs: Any) -> Any:
        result = original_load(*args, **kwargs)
        monkeypatch.setattr(project, "load_annotations_for_image", original_load)
        annotation_path.write_bytes(b"invalid json\n")
        return result

    monkeypatch.setattr(project, "load_annotations_for_image", load_then_corrupt)
    controller.on_request_update_bbox_geometry(
        "id:1", original.bbox, (1.0, 2.0, 3.0, 4.0)
    )
    assert (manager.index(), manager.count()) == (1, 2)
    assert state.project.selected_image_annotations == [original]
    assert not controller.has_pending_annotation_saves
    annotation_path.write_bytes(payload)
    controller.load_selected_image_data(image_path)
    assert manager.can_redo()
    controller.on_request_update_bbox_geometry(
        "id:1", original.bbox, (1.0, 2.0, 3.0, 4.0)
    )
    assert state.project.selected_image_annotations == [
        replace(original, bbox=(1.0, 2.0, 3.0, 4.0))
    ]


@pytest.mark.parametrize("failure", ["pending_jsonl", "external_mutation"])
def test_resolution_error_blocks_edits_and_recovers_after_reload(
    tmp_path: Path, failure: str
) -> None:
    project = Project.create(tmp_path / "project")
    image_path = project.media_dir / "a.png"
    index = project.get_index()
    try:
        media_id = index.upsert_media(rel_path="media/a.png")
    finally:
        index.close()
    annotation_path = project.annotation_path_for_image(image_path)
    annotation_path.write_bytes(b"")
    view = WorkspaceDatasetView(
        provider=ProjectWorkspaceDatasetProvider(project=project)
    )
    view.select_media(media_id)
    state = AppState()
    state.project.current_project = project
    state.selection.selected_image_path = image_path
    state.project.selected_image_info = _media_record(media_id)
    pending = CaptionAnnotation(id=1, caption="unsaved")
    state.project.selected_image_annotations = [pending]
    controller, services = _build_controller(state)
    state.workspace_dataset_view = view
    assert not controller._record_annotation_save_result(False, "disk full")

    lease = ExternalMutationLease(project.path)
    if failure == "pending_jsonl":
        index = project.get_index()
        try:
            index.mark_annotation_pending(media_id)
        finally:
            index.close()
        annotation_path.write_bytes(b"invalid json\n")
    else:
        lease.begin()
    try:
        controller.load_selected_image_data(image_path)
        assert services.undo_manager.blocked
        message = controller._window.status_messages[-1][0]
        assert (
            str(annotation_path if failure == "pending_jsonl" else project.path)
            in message
        )
        assert "Editing is disabled" in message
        assert view.annotations_snapshot is None
        assert view.selected_media_id is None
        assert state.project.selected_image_annotations == [pending]
        assert controller.has_pending_annotation_saves
        controller.replace_annotations([])
        controller.on_request_add_bbox(0, 0, 10, 10)
        assert services.undo_manager.commands == []
        assert controller.save_pending_annotation_changes()
    finally:
        lease.end()

    annotation_path.write_bytes(b"")
    controller.load_selected_image_data(image_path)
    assert not services.undo_manager.blocked
    assert state.project.selected_image_annotations == [pending]
    assert controller.has_pending_annotation_saves


def test_external_mutation_during_snapshot_load_blocks_editing() -> None:
    from visverity.projects.external_mutation import ExternalMutationInProgress

    image_path = Path("/project/media/a.png")
    state = AppState()
    state.project.current_project = _typed_project_stub(Path("/project"))
    state.selection.selected_image_path = image_path
    view = _FakeWorkspaceDatasetView(
        resolved_media_by_path={image_path: SimpleNamespace(media_id=7)}
    )
    controller, services = _build_controller(state, workspace_dataset_view=view)

    def failed_load(media_id: int | None, *, reload: bool = False) -> Any:
        raise ExternalMutationInProgress("Project is being modified: /project")

    view.select_media = failed_load  # type: ignore[method-assign]
    controller.load_selected_image_data(image_path)
    assert services.undo_manager.blocked
    assert "/project" in controller._window.status_messages[-1][0]
    controller.replace_annotations([CaptionAnnotation(id=1, caption="new")])
    assert not services.undo_manager.commands


def test_write_load_failure_blocks_further_edits_and_preserves_pending() -> None:
    state = AppState()
    image_path = Path("/project/media/a.png")
    state.project.current_project = SimpleNamespace(path=Path("/project"))
    state.project.selected_image_info = SimpleNamespace(id=7)
    state.selection.selected_image_path = image_path
    state.project.selected_image_annotations = [CaptionAnnotation(id=1, caption="new")]
    view = _FakeWorkspaceDatasetView(
        replace_ok=False,
        replace_error="Unable to load annotations: /project/annotations/a.png.jsonl",
        replace_load_failed=True,
    )
    controller, services = _build_controller(state, workspace_dataset_view=view)
    assert not controller._persist_annotations_replace(reason="Edit")
    assert services.undo_manager.blocked
    assert controller.has_pending_annotation_saves
    assert controller.save_pending_annotation_changes()
    assert len(view.replace_calls) == 1


def test_published_failure_reloads_and_retains_pending_changes() -> None:
    state = AppState()
    image_path = Path("/project/media/a.png")
    state.project.current_project = SimpleNamespace(path=Path("/project"))
    state.project.selected_image_info = SimpleNamespace(id=7)
    state.selection.selected_image_path = image_path
    pending = CaptionAnnotation(id=1, caption="new")
    published = CaptionAnnotation(id=1, caption="published")
    state.project.selected_image_annotations = [pending]
    view = _FakeWorkspaceDatasetView(
        replace_ok=False,
        replace_error="index write failed",
        replace_published=True,
        resolved_media_by_path={image_path: SimpleNamespace(media_id=7)},
        snapshot_by_media_id={
            7: SimpleNamespace(
                annotation_path=Path("/project/annotations/a.png.jsonl"),
                annotations=[published],
                image_info=SimpleNamespace(id=7),
            )
        },
    )
    controller, _ = _build_controller(state, workspace_dataset_view=view)
    assert not controller._persist_annotations_replace(reason="Edit")
    assert view.select_calls == [7]
    assert state.project.selected_image_annotations == [published]
    assert controller.has_pending_annotation_saves
    assert controller._pending_annotation_saves[
        (Path("/project"), image_path)
    ].annotations == [pending]


def test_retry_after_project_switch_uses_original_project(monkeypatch) -> None:
    state = AppState()
    original_project = SimpleNamespace(path=Path("/original"))
    state.project.current_project = original_project
    state.project.selected_image_info = SimpleNamespace(id=7)
    state.selection.selected_image_path = Path("/original/media/a.png")
    state.project.selected_image_annotations = [
        CaptionAnnotation(id=1, caption="unsaved")
    ]
    view = _FakeWorkspaceDatasetView(replace_ok=False, replace_error="disk full")
    controller, services = _build_controller(state, workspace_dataset_view=view)
    assert not controller._persist_annotations_replace(reason="Edit")
    state.project.current_project = SimpleNamespace(path=Path("/other"))
    writes = []

    def writer(*, project):
        assert project is original_project
        return SimpleNamespace(
            replace_annotations=lambda **kwargs: (
                writes.append(kwargs) or SimpleNamespace(ok=True, error=None)
            )
        )

    monkeypatch.setattr(workflow_module, "ProjectWorkspaceDatasetWriter", writer)
    assert controller.save_pending_annotation_changes() == []
    assert writes[0]["media_id"] == 7
    assert writes[0]["annotations"] == [CaptionAnnotation(id=1, caption="unsaved")]
    assert len(view.replace_calls) == 1


def test_failed_annotation_file_is_saved_when_retry_succeeds(
    monkeypatch, tmp_path
) -> None:
    from visverity.dataset.project_workspace_dataset_provider import (
        ProjectWorkspaceDatasetProvider,
    )
    from visverity.dataset.project_workspace_dataset_writer import (
        ProjectWorkspaceDatasetWriter,
    )
    from visverity.dataset.workspace_dataset_view import WorkspaceDatasetView
    from visverity.projects.project import Project, SaveResult

    project = Project(tmp_path)
    index = project.get_index()
    media_id = index.upsert_media(rel_path="media/a.png")
    info = index.get_media(media_id)
    index.close()
    writer = ProjectWorkspaceDatasetWriter(project=project)
    assert writer.replace_annotations(
        media_id=media_id,
        annotations=[CaptionAnnotation(id=1, caption="saved")],
        reason="Initial",
    ).ok
    original_save = project.save_annotations
    monkeypatch.setattr(
        project,
        "save_annotations",
        lambda path, annotations: SaveResult(path, error="disk full"),
    )
    state = AppState()
    state.project.current_project = project
    state.project.selected_image_info = info
    state.selection.selected_image_path = project.media_dir / "a.png"
    state.project.selected_image_annotations = [
        CaptionAnnotation(id=1, caption="unsaved")
    ]
    view = WorkspaceDatasetView(
        provider=ProjectWorkspaceDatasetProvider(project=project), writer=writer
    )
    controller, services = _build_controller(state, workspace_dataset_view=view)

    assert not controller._persist_annotations_replace(reason="Edit")
    assert project.load_annotations_for_image(
        state.selection.selected_image_path
    ).annotations == [CaptionAnnotation(id=1, caption="saved")]
    monkeypatch.setattr(project, "save_annotations", original_save)
    assert controller.save_pending_annotation_changes() == []
    assert project.load_annotations_for_image(
        state.selection.selected_image_path
    ).annotations == [CaptionAnnotation(id=1, caption="unsaved")]
    assert not controller.has_pending_annotation_saves


def test_change_class_returns_when_selection_key_invalid(monkeypatch) -> None:
    app_state.selection.selected_annotation_keys = []
    controller, services = _build_controller(app_state)

    controller.change_selected_annotation_class()

    assert services.undo_manager.commands == []


def test_change_class_shows_message_when_no_classes(monkeypatch) -> None:
    app_state.selection.selected_annotation_keys = ["id:1"]
    app_state.project.classes = []
    controller, services = _build_controller(app_state, selected_keys=["id:1"])
    info_calls: list[tuple[Any, str, str]] = []

    monkeypatch.setattr(
        workflow_module.QMessageBox,
        "information",
        lambda window, title, message: info_calls.append((window, title, message)),
    )

    controller.change_selected_annotation_class()

    assert info_calls == [
        (_FakeWindow, "Change Class", "No classes are available.")
    ] or (
        len(info_calls) == 1
        and info_calls[0][1:] == ("Change Class", "No classes are available.")
    )
    assert services.undo_manager.commands == []


def test_on_request_add_sam_point_ignored_for_sam3_model() -> None:
    state = AppState()
    sam3_model = next(
        model for model in MODEL_REGISTRY if model.architecture_id == "sam3"
    )
    state.sam.sam_model_id = sam3_model.model_id
    state.sam.sam_variant_id = sam3_model.variants[0].variant_id
    controller, services = _build_controller(state)

    controller.on_request_add_sam_point(10.0, 20.0, "pos")

    assert services.sam_manager.point_prompts == []


def test_change_class_returns_when_selected_annotation_missing(monkeypatch) -> None:
    app_state.selection.selected_annotation_keys = ["id:1"]
    app_state.project.classes = [{"id": 1, "name": "Cat"}]
    controller, services = _build_controller(app_state, selected_keys=["id:1"])

    controller.change_selected_annotation_class()

    assert services.undo_manager.commands == []


def test_change_class_returns_when_selected_key_not_found() -> None:
    app_state.selection.selected_annotation_keys = ["id:1"]
    app_state.project.classes = [{"id": 1, "name": "Cat"}]
    app_state.project.selected_image_annotations = [
        ImageClassAnnotation(id=1, class_id=1)
    ]
    app_state.selection.selected_annotation_keys = ["id:2"]
    controller, services = _build_controller(app_state, selected_keys=["id:2"])

    controller.change_selected_annotation_class()

    assert services.undo_manager.commands == []


def test_change_class_returns_when_dialog_cancelled(monkeypatch) -> None:
    app_state.selection.selected_annotation_keys = ["id:1"]
    app_state.project.classes = [{"id": 1, "name": "Cat"}, {"id": 2, "name": "Dog"}]
    app_state.project.selected_image_annotations = [
        ImageClassAnnotation(id=1, class_id=1)
    ]
    controller, services = _build_controller(app_state, selected_keys=["id:1"])

    monkeypatch.setattr(
        workflow_module.QInputDialog,
        "getItem",
        lambda *_args, **_kwargs: ("2: Dog", False),
    )

    controller.change_selected_annotation_class()

    assert services.undo_manager.commands == []


def test_change_class_returns_when_same_class_selected(monkeypatch) -> None:
    app_state.selection.selected_annotation_keys = ["id:1"]
    app_state.project.classes = [{"id": 1, "name": "Cat"}, {"id": 2, "name": "Dog"}]
    app_state.project.selected_image_annotations = [
        ImageClassAnnotation(id=1, class_id=1)
    ]
    controller, services = _build_controller(app_state, selected_keys=["id:1"])

    monkeypatch.setattr(
        workflow_module.QInputDialog,
        "getItem",
        lambda *_args, **_kwargs: ("1: Cat", True),
    )

    controller.change_selected_annotation_class()

    assert services.undo_manager.commands == []


def test_change_class_pushes_replace_command_on_valid_selection(monkeypatch) -> None:
    app_state.selection.selected_annotation_keys = ["id:1"]
    app_state.project.classes = [{"id": 1, "name": "Cat"}, {"id": 2, "name": "Dog"}]
    app_state.project.selected_image_annotations = [
        ImageClassAnnotation(id=1, class_id=1)
    ]
    controller, services = _build_controller(app_state, selected_keys=["id:1"])

    monkeypatch.setattr(
        workflow_module.QInputDialog,
        "getItem",
        lambda *_args, **_kwargs: ("2: Dog", True),
    )

    controller.change_selected_annotation_class()

    assert len(services.undo_manager.commands) == 1
    command = services.undo_manager.commands[0]
    assert isinstance(command, ReplaceImageAnnotationsCommand)
    assert command.text() == "Change Annotation Class"
    assert command.old_selected_keys == ["id:1"]
    assert command.new_selected_keys == ["id:1"]
    assert command.old_annotations[0].class_id == 1
    assert command.new_annotations[0].class_id == 2


def test_change_class_uses_table_selection_when_state_key_missing(monkeypatch) -> None:
    app_state.selection.selected_annotation_keys = []
    app_state.project.classes = [{"id": 1, "name": "Cat"}, {"id": 2, "name": "Dog"}]
    app_state.project.selected_image_annotations = [
        ImageClassAnnotation(id=1, class_id=1)
    ]
    controller, services = _build_controller(app_state, selected_keys=["id:1"])

    monkeypatch.setattr(
        workflow_module.QInputDialog,
        "getItem",
        lambda *_args, **_kwargs: ("2: Dog", True),
    )

    controller.change_selected_annotation_class()

    assert len(services.undo_manager.commands) == 1
    command = services.undo_manager.commands[0]
    assert isinstance(command, ReplaceImageAnnotationsCommand)
    assert command.old_selected_keys == []
    assert command.new_selected_keys == []


def test_on_request_add_bbox_shows_message_when_class_missing(monkeypatch) -> None:
    app_state.selection.selected_image_path = Path("/tmp/image.png")
    controller, services = _build_controller(app_state, classes_selected_id=None)
    info_calls: list[tuple[str, str]] = []

    monkeypatch.setattr(
        workflow_module.QMessageBox,
        "information",
        lambda _window, title, message: info_calls.append((title, message)),
    )

    controller.on_request_add_bbox(10.0, 20.0, 30.0, 45.0)

    assert info_calls == [
        ("Bounding Box", "Please select a class for this annotation.")
    ]
    assert services.undo_manager.commands == []


def test_on_request_add_bbox_pushes_replace_command_for_valid_box() -> None:
    app_state.selection.selected_image_path = Path("/tmp/image.png")
    app_state.selection.selected_annotation_keys = ["id:1"]
    app_state.project.selected_image_info = _media_record(99)
    app_state.project.selected_image_annotations = [
        ImageClassAnnotation(id=1, class_id=1)
    ]
    controller, services = _build_controller(app_state, classes_selected_id=5)

    controller.on_request_add_bbox(10.0, 20.0, 30.0, 50.0)

    assert len(services.undo_manager.commands) == 1
    command = services.undo_manager.commands[0]
    assert isinstance(command, ReplaceImageAnnotationsCommand)
    assert command.text() == "Add Bounding Box"
    assert command.old_selected_keys == ["id:1"]
    assert command.new_selected_keys == ["id:2"]
    new_annotation = command.new_annotations[-1]
    assert new_annotation.class_id == 5
    assert isinstance(new_annotation, BBoxAnnotation)
    assert new_annotation.bbox == (10.0, 20.0, 20.0, 30.0)
    assert new_annotation.area == 600.0
    assert new_annotation.image_id == 99


def test_on_request_start_polygon_draw_returns_false_and_shows_message_when_class_missing(
    monkeypatch,
) -> None:
    app_state.selection.selected_image_path = Path("/tmp/image.png")
    controller, _ = _build_controller(app_state, classes_selected_id=None)
    info_calls: list[tuple[str, str]] = []

    monkeypatch.setattr(
        workflow_module.QMessageBox,
        "information",
        lambda _window, title, message: info_calls.append((title, message)),
    )

    can_start = controller.on_request_start_polygon_draw()

    assert can_start is False
    assert info_calls == [("Polygon", "Please select a class for this annotation.")]


def test_on_request_add_polygon_pushes_replace_command_for_valid_polygon() -> None:
    app_state.selection.selected_image_path = Path("/tmp/image.png")
    app_state.selection.selected_annotation_keys = ["id:1"]
    app_state.project.selected_image_info = _media_record(7)
    app_state.project.selected_image_annotations = [
        ImageClassAnnotation(id=1, class_id=1)
    ]
    controller, services = _build_controller(app_state, classes_selected_id=4)

    controller.on_request_add_polygon([(0.0, 0.0), (10.0, 0.0), (10.0, 5.0)])

    assert len(services.undo_manager.commands) == 1
    command = services.undo_manager.commands[0]
    assert isinstance(command, ReplaceImageAnnotationsCommand)
    assert command.text() == "Add Polygon"
    assert command.old_selected_keys == ["id:1"]
    assert command.new_selected_keys == ["id:2"]
    new_annotation = command.new_annotations[-1]
    assert new_annotation.class_id == 4
    assert isinstance(new_annotation, PolygonAnnotation)
    assert new_annotation.bbox == (0.0, 0.0, 10.0, 5.0)
    assert new_annotation.area == 25.0
    assert new_annotation.image_id == 7
    assert new_annotation.segmentation == (((0.0, 0.0), (10.0, 0.0), (10.0, 5.0)),)


def test_on_request_update_bbox_geometry_pushes_mergeable_command_with_context_token() -> (
    None
):
    app_state.project.current_project = _typed_project_stub(Path("/tmp/project.slproj"))
    app_state.selection.selected_image_path = Path("/tmp/image.png")
    controller, services = _build_controller(app_state)

    controller.on_request_update_bbox_geometry(
        "id:3",
        (10.0, 20.0, 30.0, 40.0),
        (11.0, 20.0, 30.0, 40.0),
    )

    assert len(services.undo_manager.commands) == 1
    command = services.undo_manager.commands[0]
    assert isinstance(command, UpdateAnnotationBBoxCommand)
    assert command.merge_context == ("/tmp/project.slproj", "/tmp/image.png", "id:3")


def test_on_request_update_polygon_geometry_pushes_mergeable_command_with_context_token() -> (
    None
):
    app_state.project.current_project = _typed_project_stub(Path("/tmp/project.slproj"))
    app_state.selection.selected_image_path = Path("/tmp/image.png")
    controller, services = _build_controller(app_state)

    controller.on_request_update_polygon_geometry(
        "id:4",
        [[(0.0, 0.0), (1.0, 0.0), (1.0, 1.0)]],
        [[(0.0, 0.0), (2.0, 0.0), (2.0, 1.0)]],
    )

    assert len(services.undo_manager.commands) == 1
    command = services.undo_manager.commands[0]
    assert isinstance(command, UpdateAnnotationPolygonCommand)
    assert command.merge_context == ("/tmp/project.slproj", "/tmp/image.png", "id:4")


def test_on_request_apply_mask_erase_commits_when_selection_changed() -> None:
    app_state.selection.selected_annotation_keys = ["id:other"]
    controller, _services = _build_controller(app_state)

    before_mask = np.array([[1, 1], [0, 0]], dtype=np.uint8)
    after_mask = np.array([[1, 0], [0, 0]], dtype=np.uint8)
    committed: list[tuple[str, np.ndarray]] = []

    controller.allow_mask_tool_action = lambda _show_popup=False: True  # type: ignore[method-assign]
    controller.commit_mask_edit = (  # type: ignore[method-assign]
        lambda annotation_key, mask: committed.append(
            (annotation_key, np.array(mask, copy=True))
        )
    )

    controller.on_request_apply_mask_erase("id:1", before_mask, after_mask)

    assert len(committed) == 1
    assert committed[0][0] == "id:1"
    assert np.array_equal(committed[0][1], after_mask)


def test_on_request_apply_mask_brush_commits_existing_annotation_when_guard_blocks() -> (
    None
):
    app_state.selection.selected_annotation_keys = ["id:other"]
    controller, _services = _build_controller(app_state)

    before_mask = np.array([[1, 0], [0, 0]], dtype=np.uint8)
    after_mask = np.array([[1, 1], [0, 0]], dtype=np.uint8)
    committed: list[tuple[str, np.ndarray]] = []

    controller.allow_mask_tool_action = lambda _show_popup=False: False  # type: ignore[method-assign]
    controller.commit_mask_edit = (  # type: ignore[method-assign]
        lambda annotation_key, mask: committed.append(
            (annotation_key, np.array(mask, copy=True))
        )
    )

    result_key = controller.on_request_apply_mask_brush("id:1", before_mask, after_mask)

    assert result_key == "id:1"
    assert len(committed) == 1
    assert committed[0][0] == "id:1"
    assert np.array_equal(committed[0][1], after_mask)


def test_render_selected_image_sets_loaded_pixmap() -> None:
    annotation_view = _FakeAnnotationView()
    window = _FakeWindow(annotation_view=annotation_view)
    view_controller = _FakeAnnotationViewController(annotation_view)
    workspace_dataset_view = _FakeWorkspaceDatasetView(
        media_load_result_by_path={
            Path("/tmp/example.png"): SimpleNamespace(
                image_path=Path("/tmp/example.png"),
                pixmap="pixmap-1",
                error=None,
            )
        }
    )
    controller, _ = _build_controller(
        app_state,
        window=window,
        workspace_dataset_view=workspace_dataset_view,
        view_controller=view_controller,
    )

    image_path = Path("/tmp/example.png")
    controller.render_selected_image(image_path)

    assert workspace_dataset_view.load_media_calls == [(None, image_path)]
    assert annotation_view.images == ["pixmap-1"]
    assert annotation_view.cleared == 0
    assert window.status_messages == []


def test_render_selected_image_clears_view_and_shows_load_error() -> None:
    annotation_view = _FakeAnnotationView()
    window = _FakeWindow(annotation_view=annotation_view)
    view_controller = _FakeAnnotationViewController(annotation_view)
    workspace_dataset_view = _FakeWorkspaceDatasetView(
        media_load_result_by_path={
            Path("/tmp/broken.png"): SimpleNamespace(
                image_path=Path("/tmp/broken.png"),
                pixmap=None,
                error="Unable to load image: /tmp/broken.png",
            )
        }
    )
    controller, _ = _build_controller(
        app_state,
        window=window,
        workspace_dataset_view=workspace_dataset_view,
        view_controller=view_controller,
    )

    controller.render_selected_image(Path("/tmp/broken.png"))

    assert annotation_view.images == []
    assert annotation_view.cleared == 1
    assert window.status_messages == [("Unable to load image: /tmp/broken.png", 5000)]


def test_render_selected_image_clears_view_for_none_selection() -> None:
    annotation_view = _FakeAnnotationView()
    window = _FakeWindow(annotation_view=annotation_view)
    view_controller = _FakeAnnotationViewController(annotation_view)
    workspace_dataset_view = _FakeWorkspaceDatasetView(
        media_load_result_by_path={
            None: SimpleNamespace(image_path=None, pixmap=None, error=None)
        }
    )
    controller, _ = _build_controller(
        app_state,
        window=window,
        workspace_dataset_view=workspace_dataset_view,
        view_controller=view_controller,
    )

    controller.render_selected_image(None)

    assert workspace_dataset_view.load_media_calls == [(None, None)]
    assert annotation_view.images == []
    assert annotation_view.cleared == 1
    assert window.status_messages == []


def test_load_selected_image_data_populates_state_from_workspace_snapshot() -> None:
    app_state.project.current_project = _typed_project_stub(Path("/tmp/project.slproj"))
    image_path = Path("/tmp/frame.png")
    workspace_dataset_view = _FakeWorkspaceDatasetView(
        resolved_media_by_path={
            image_path: SimpleNamespace(media_id=42),
        },
        snapshot_by_media_id={
            42: SimpleNamespace(
                annotation_path=Path("/tmp/frame.png.json"),
                annotations=(
                    ImageClassAnnotation(id=1, class_id=1),
                    ImageClassAnnotation(id=2, class_id=1),
                ),
                image_info=_media_record(42),
            )
        },
    )
    window = _FakeWindow()
    controller, _ = _build_controller(
        app_state,
        window=window,
        workspace_dataset_view=workspace_dataset_view,
    )

    controller.load_selected_image_data(image_path)

    assert workspace_dataset_view.resolve_calls == [(None, image_path)]
    assert workspace_dataset_view.select_calls == [42]
    assert app_state.project.selected_annotation_path == Path("/tmp/frame.png.json")
    assert app_state.project.selected_image_annotations == [
        ImageClassAnnotation(id=1, class_id=1),
        ImageClassAnnotation(id=2, class_id=1),
    ]
    assert app_state.project.selected_image_info == _media_record(42)
    assert window.status_messages == []


def test_load_selected_image_data_prefers_workspace_snapshot_when_available() -> None:
    app_state.project.current_project = _typed_project_stub(Path("/tmp/project.slproj"))
    image_path = Path("/tmp/frame.png")
    workspace_dataset_view = _FakeWorkspaceDatasetView(
        resolved_media_by_path={
            image_path: SimpleNamespace(media_id=55),
        },
        snapshot_by_media_id={
            55: SimpleNamespace(
                annotation_path=Path("/tmp/frame.png.json"),
                annotations=(
                    ImageClassAnnotation(id=10, class_id=1),
                    ImageClassAnnotation(id=11, class_id=1),
                ),
                image_info=_media_record(55),
            )
        },
    )
    controller, _ = _build_controller(
        app_state,
        workspace_dataset_view=workspace_dataset_view,
    )

    controller.load_selected_image_data(image_path)

    assert workspace_dataset_view.resolve_calls == [(None, image_path)]
    assert workspace_dataset_view.select_calls == [55]
    assert app_state.project.selected_annotation_path == Path("/tmp/frame.png.json")
    assert app_state.project.selected_image_annotations == [
        ImageClassAnnotation(id=10, class_id=1),
        ImageClassAnnotation(id=11, class_id=1),
    ]
    assert app_state.project.selected_image_info == _media_record(55)


def test_load_selected_image_data_returns_when_workspace_has_no_media_match() -> None:
    app_state.project.current_project = _typed_project_stub(Path("/tmp/project.slproj"))
    image_path = Path("/tmp/frame.png")
    workspace_dataset_view = _FakeWorkspaceDatasetView()
    controller, _ = _build_controller(
        app_state,
        workspace_dataset_view=workspace_dataset_view,
    )

    controller.load_selected_image_data(image_path)

    assert workspace_dataset_view.resolve_calls == [(None, image_path)]
    assert workspace_dataset_view.select_calls == []
    assert app_state.project.selected_annotation_path is None
    assert app_state.project.selected_image_annotations == []
    assert app_state.project.selected_image_info is None


def test_load_selected_image_data_with_no_workspace_snapshot_keeps_empty_state() -> (
    None
):
    app_state.project.current_project = _typed_project_stub(Path("/tmp/project.slproj"))
    workspace_dataset_view = _FakeWorkspaceDatasetView()
    window = _FakeWindow()
    controller, _ = _build_controller(
        app_state,
        window=window,
        workspace_dataset_view=workspace_dataset_view,
    )

    controller.load_selected_image_data(Path("/tmp/broken.png"))

    assert workspace_dataset_view.resolve_calls == [(None, Path("/tmp/broken.png"))]
    assert workspace_dataset_view.select_calls == []
    assert app_state.project.selected_annotation_path is None
    assert app_state.project.selected_image_annotations == []
    assert app_state.project.selected_image_info is None
    assert window.status_messages == []


def test_load_selected_image_data_returns_early_without_selection_or_project() -> None:
    app_state.project.selected_annotation_path = Path("/tmp/old.json")
    app_state.project.selected_image_info = _media_record(9)
    app_state.project.selected_image_annotations = [
        ImageClassAnnotation(id=9, class_id=1)
    ]
    controller, _ = _build_controller(app_state)

    controller.load_selected_image_data(None)

    assert app_state.project.selected_annotation_path is None
    assert app_state.project.selected_image_info is None
    assert app_state.project.selected_image_annotations == []


def test_empty_project_clears_active_block_but_preserves_load_errors() -> None:
    state = AppState()
    old_project = Path("/old-project")
    image_path = Path("/old-project/media/a.png")
    state.project.current_project = _typed_project_stub(old_project)
    state.selection.selected_image_path = image_path
    controller, services = _build_controller(state)
    key = (old_project, image_path)
    controller._block_after_annotation_load_failure(key, "Unable to load annotations")
    state.project.current_project = _typed_project_stub(Path("/new-project"))
    state.selection.selected_image_path = None

    controller.load_selected_image_data(None)

    assert not controller._editing_blocked
    assert not services.undo_manager.blocked
    assert controller._annotation_load_errors[key] == "Unable to load annotations"


def test_annotation_history_does_not_run_without_selected_image() -> None:
    state = AppState()
    state.project.current_project = _typed_project_stub(Path("/project"))
    state.selection.selected_image_path = Path("/project/media/a.png")
    state.project.selected_image_info = _media_record(1)
    state.project.selected_image_annotations = [CaptionAnnotation(id=1, caption="old")]
    controller, services = _build_controller(state)
    manager = UndoManager()
    manager.set_annotation_guard(controller._annotation_command_guard)
    services.undo_manager = manager  # type: ignore[assignment]
    controller.replace_annotations([CaptionAnnotation(id=2, caption="new")])
    assert manager.index() == 1

    state.selection.selected_image_path = None
    controller.load_selected_image_data(None)
    manager.undo()
    assert manager.index() == 1
    assert state.project.selected_image_annotations == []
    assert not controller.has_pending_annotation_saves


def test_update_selected_image_resets_state_and_calls_render_refresh_load_and_queue() -> (
    None
):
    app_state.project.current_project = _typed_project_stub(Path("/tmp/project.slproj"))
    app_state.selection.selected_annotation_keys = ["id:old"]
    app_state.project.selected_annotation_path = Path("/tmp/old.json")
    app_state.project.selected_image_info = _media_record(99)
    app_state.project.selected_image_annotations = [
        ImageClassAnnotation(id=9, class_id=1)
    ]
    app_state.project.annotation_visibility = {"id:9": True}
    app_state.sam.sam_point_prompts = [(1.0, 2.0, "pos")]
    app_state.sam.sam_box_prompt = (0.0, 0.0, 1.0, 1.0)
    app_state.sam.sam_current_masks = np.array([[[1]]], dtype=np.uint8)
    app_state.sam.sam_current_scores = [0.5]
    app_state.sam.sam_review_selection = [True]

    image_path = Path("/tmp/frame.png")
    workspace_dataset_view = _FakeWorkspaceDatasetView(
        media_load_result_by_path={
            image_path: SimpleNamespace(
                image_path=image_path,
                pixmap="pixmap-1",
                error=None,
            )
        },
        resolved_media_by_path={
            image_path: SimpleNamespace(media_id=42),
        },
        snapshot_by_media_id={
            42: SimpleNamespace(
                annotation_path=Path("/tmp/frame.png.json"),
                annotations=(ImageClassAnnotation(id=1, class_id=1),),
                image_info=_media_record(42),
            )
        },
    )
    annotation_view = _FakeAnnotationView()
    window = _FakeWindow(annotation_view=annotation_view)
    view_controller = _FakeAnnotationViewController(annotation_view)
    refresh_calls: list[str] = []
    queue_calls: list[str] = []

    controller, services = _build_controller(
        app_state,
        window=window,
        workspace_dataset_view=workspace_dataset_view,
        view_controller=view_controller,
    )
    services.annotation_cache.set(
        [{"annotation_key": "id:9"}],
        {"id:9": 0},
    )

    controller.update_selected_image(
        image_path,
        refresh_annotation_visibility=lambda: refresh_calls.append("refresh"),
        queue_render_cache_rebuild=lambda: queue_calls.append("queue"),
    )

    assert app_state.selection.selected_image_path == image_path
    assert app_state.selection.selected_annotation_keys == []
    assert app_state.project.selected_annotation_path == Path("/tmp/frame.png.json")
    assert app_state.project.selected_image_info == _media_record(42)
    assert app_state.project.selected_image_annotations == [
        ImageClassAnnotation(id=1, class_id=1)
    ]
    assert app_state.project.annotation_visibility == {}
    assert workspace_dataset_view.load_media_calls == [(None, image_path)]
    assert workspace_dataset_view.resolve_calls == [(None, image_path)]
    assert workspace_dataset_view.select_calls == [42]
    cached_entries, cached_index_map = services.annotation_cache.snapshot()
    assert cached_entries is None
    assert cached_index_map is None
    assert app_state.sam.sam_point_prompts == []
    assert app_state.sam.sam_box_prompt is None
    assert app_state.sam.sam_current_masks is None
    assert app_state.sam.sam_current_scores == []
    assert app_state.sam.sam_review_selection == []
    assert app_state.sam.sam_review_active_mask_index is None
    assert annotation_view.images == ["pixmap-1"]
    assert refresh_calls == ["refresh"]
    assert queue_calls == ["queue"]


def test_update_selected_image_clears_view_for_none_path_and_still_runs_callbacks() -> (
    None
):
    annotation_view = _FakeAnnotationView()
    window = _FakeWindow(annotation_view=annotation_view)
    view_controller = _FakeAnnotationViewController(annotation_view)
    refresh_calls: list[str] = []
    queue_calls: list[str] = []

    workspace_dataset_view = _FakeWorkspaceDatasetView(
        media_load_result_by_path={
            None: SimpleNamespace(image_path=None, pixmap=None, error=None)
        }
    )
    controller, _ = _build_controller(
        app_state,
        window=window,
        workspace_dataset_view=workspace_dataset_view,
        view_controller=view_controller,
    )

    controller.update_selected_image(
        None,
        refresh_annotation_visibility=lambda: refresh_calls.append("refresh"),
        queue_render_cache_rebuild=lambda: queue_calls.append("queue"),
    )

    assert annotation_view.cleared == 1
    assert workspace_dataset_view.load_media_calls == [(None, None)]
    assert refresh_calls == ["refresh"]
    assert queue_calls == ["queue"]


def test_apply_annotation_bbox_change_uses_workspace_dataset_view_update_writer() -> (
    None
):
    app_state.selection.selected_image_path = Path("/tmp/frame.png")
    app_state.project.selected_image_info = _media_record(42)
    app_state.project.selected_image_annotations = [
        BBoxAnnotation(id=1, class_id=1, bbox=(0.0, 0.0, 10.0, 10.0))
    ]
    workspace_dataset_view = _FakeWorkspaceDatasetView()
    controller, _services = _build_controller(
        app_state,
        workspace_dataset_view=workspace_dataset_view,
    )

    saved = controller.apply_annotation_bbox_change("id:1", (1.0, 2.0, 9.0, 8.0))

    assert saved is True
    assert workspace_dataset_view.update_calls == [
        (42, "id:1", BBoxAnnotation(id=1, class_id=1, bbox=(1.0, 2.0, 9.0, 8.0)))
    ]


def test_apply_annotation_bbox_change_uses_none_media_id_when_asset_missing() -> None:
    app_state.selection.selected_image_path = Path("/tmp/frame.png")
    app_state.project.selected_image_info = None
    app_state.project.selected_image_annotations = [
        BBoxAnnotation(id=1, class_id=1, bbox=(0.0, 0.0, 10.0, 10.0))
    ]
    workspace_dataset_view = _FakeWorkspaceDatasetView()
    controller, _services = _build_controller(
        app_state,
        workspace_dataset_view=workspace_dataset_view,
    )

    saved = controller.apply_annotation_bbox_change("id:1", (1.0, 2.0, 9.0, 8.0))

    assert saved is True
    assert workspace_dataset_view.update_calls == [
        (None, "id:1", BBoxAnnotation(id=1, class_id=1, bbox=(1.0, 2.0, 9.0, 8.0)))
    ]


def test_apply_annotation_polygon_change_uses_workspace_dataset_view_update_writer() -> (
    None
):
    app_state.selection.selected_image_path = Path("/tmp/frame.png")
    app_state.project.selected_image_info = _media_record(21)
    app_state.project.selected_image_annotations = [
        PolygonAnnotation(
            id=1,
            class_id=1,
            segmentation=(((0.0, 0.0), (4.0, 0.0), (4.0, 3.0)),),
            bbox=(0.0, 0.0, 4.0, 3.0),
            area=6.0,
        ),
    ]
    workspace_dataset_view = _FakeWorkspaceDatasetView()
    controller, _services = _build_controller(
        app_state,
        workspace_dataset_view=workspace_dataset_view,
    )

    saved = controller.apply_annotation_polygon_change(
        "id:1",
        [[(1.0, 1.0), (5.0, 1.0), (5.0, 4.0)]],
    )

    assert saved is True
    assert workspace_dataset_view.update_calls == [
        (
            21,
            "id:1",
            PolygonAnnotation(
                id=1,
                class_id=1,
                segmentation=(((1.0, 1.0), (5.0, 1.0), (5.0, 4.0)),),
                bbox=(1.0, 1.0, 4.0, 3.0),
                area=6.0,
            ),
        )
    ]


def test_apply_annotation_polygon_change_reports_workspace_write_error() -> None:
    app_state.selection.selected_image_path = Path("/tmp/frame.png")
    app_state.project.selected_image_info = _media_record(21)
    app_state.project.selected_image_annotations = [
        PolygonAnnotation(
            id=1,
            class_id=1,
            segmentation=(((0.0, 0.0), (4.0, 0.0), (4.0, 3.0)),),
            bbox=(0.0, 0.0, 4.0, 3.0),
            area=6.0,
        ),
    ]
    workspace_dataset_view = _FakeWorkspaceDatasetView(
        update_ok=False,
        update_error="polygon rejected",
    )
    window = _FakeWindow()
    controller, _services = _build_controller(
        app_state,
        window=window,
        workspace_dataset_view=workspace_dataset_view,
    )

    saved = controller.apply_annotation_polygon_change(
        "id:1",
        [[(1.0, 1.0), (5.0, 1.0), (5.0, 4.0)]],
    )

    assert saved is False
    assert workspace_dataset_view.update_calls == [
        (
            21,
            "id:1",
            PolygonAnnotation(
                id=1,
                class_id=1,
                segmentation=(((1.0, 1.0), (5.0, 1.0), (5.0, 4.0)),),
                bbox=(1.0, 1.0, 4.0, 3.0),
                area=6.0,
            ),
        )
    ]
    assert window.status_messages == [("polygon rejected", 5000)]


def test_apply_annotation_mask_change_uses_workspace_dataset_view_update_writer(
    monkeypatch,
) -> None:
    app_state.selection.selected_image_path = Path("/tmp/frame.png")
    app_state.project.selected_image_info = _media_record(64)
    app_state.project.selected_image_annotations = [
        MaskAnnotation(
            id=1,
            class_id=1,
            segmentation=RLEMask(size=(2, 2), counts="old"),
            bbox=(0.0, 0.0, 2.0, 2.0),
            area=4.0,
        ),
    ]
    workspace_dataset_view = _FakeWorkspaceDatasetView()
    controller, _services = _build_controller(
        app_state,
        workspace_dataset_view=workspace_dataset_view,
    )

    monkeypatch.setattr(
        workflow_module.coco_mask, "toBbox", lambda _seg: np.array([1.0, 2.0, 3.0, 4.0])
    )
    monkeypatch.setattr(
        workflow_module.coco_mask, "area", lambda _seg: np.array([12.0])
    )

    saved = controller.apply_annotation_mask_change(
        "id:1",
        RLEMask(size=(2, 2), counts="new"),
    )

    assert saved is True
    assert workspace_dataset_view.update_calls == [
        (
            64,
            "id:1",
            MaskAnnotation(
                id=1,
                class_id=1,
                segmentation=RLEMask(size=(2, 2), counts="new"),
                bbox=(1.0, 2.0, 3.0, 4.0),
                area=12.0,
            ),
        )
    ]


def test_apply_annotation_mask_change_reports_workspace_write_error(
    monkeypatch,
) -> None:
    app_state.selection.selected_image_path = Path("/tmp/frame.png")
    app_state.project.selected_image_info = _media_record(64)
    app_state.project.selected_image_annotations = [
        MaskAnnotation(
            id=1,
            class_id=1,
            segmentation=RLEMask(size=(2, 2), counts="old"),
            bbox=(0.0, 0.0, 2.0, 2.0),
            area=4.0,
        ),
    ]
    workspace_dataset_view = _FakeWorkspaceDatasetView(
        update_ok=False,
        update_error="mask rejected",
    )
    window = _FakeWindow()
    controller, _services = _build_controller(
        app_state,
        window=window,
        workspace_dataset_view=workspace_dataset_view,
    )

    monkeypatch.setattr(
        workflow_module.coco_mask, "toBbox", lambda _seg: np.array([1.0, 2.0, 3.0, 4.0])
    )
    monkeypatch.setattr(
        workflow_module.coco_mask, "area", lambda _seg: np.array([12.0])
    )

    saved = controller.apply_annotation_mask_change(
        "id:1",
        RLEMask(size=(2, 2), counts="new"),
    )

    assert saved is False
    assert workspace_dataset_view.update_calls == [
        (
            64,
            "id:1",
            MaskAnnotation(
                id=1,
                class_id=1,
                segmentation=RLEMask(size=(2, 2), counts="new"),
                bbox=(1.0, 2.0, 3.0, 4.0),
                area=12.0,
            ),
        )
    ]
    assert window.status_messages == [("mask rejected", 5000)]


def test_apply_annotations_snapshot_uses_none_media_id_when_asset_missing() -> None:
    app_state.selection.selected_image_path = Path("/tmp/frame.png")
    app_state.project.selected_image_info = None
    workspace_dataset_view = _FakeWorkspaceDatasetView()
    controller, _services = _build_controller(
        app_state,
        workspace_dataset_view=workspace_dataset_view,
    )

    saved = controller._apply_annotations_snapshot(
        [ImageClassAnnotation(id=1, class_id=1)], ["id:1"]
    )

    assert saved is True
    assert workspace_dataset_view.replace_calls == [
        (None, [ImageClassAnnotation(id=1, class_id=1)], "Replace annotations")
    ]


def test_apply_annotations_snapshot_reports_workspace_write_error() -> None:
    app_state.selection.selected_image_path = Path("/tmp/frame.png")
    app_state.project.selected_image_info = _media_record(5)
    workspace_dataset_view = _FakeWorkspaceDatasetView(
        replace_ok=False,
        replace_error="disk full",
    )
    window = _FakeWindow()
    controller, _services = _build_controller(
        app_state,
        window=window,
        workspace_dataset_view=workspace_dataset_view,
    )

    saved = controller._apply_annotations_snapshot(
        [ImageClassAnnotation(id=1, class_id=1)], ["id:1"]
    )

    assert saved is False
    assert workspace_dataset_view.replace_calls == [
        (5, [ImageClassAnnotation(id=1, class_id=1)], "Replace annotations")
    ]
    assert window.status_messages == [("disk full", 5000)]


def test_apply_annotations_snapshot_reports_default_workspace_write_error_when_missing_error_text() -> (
    None
):
    app_state.selection.selected_image_path = Path("/tmp/frame.png")
    app_state.project.selected_image_info = _media_record(5)
    workspace_dataset_view = _FakeWorkspaceDatasetView(
        replace_ok=False,
    )
    window = _FakeWindow()
    controller, _services = _build_controller(
        app_state,
        window=window,
        workspace_dataset_view=workspace_dataset_view,
    )

    saved = controller._apply_annotations_snapshot(
        [ImageClassAnnotation(id=1, class_id=1)], ["id:1"]
    )

    assert saved is False
    assert window.status_messages == [("Unable to save annotation changes.", 5000)]


def test_apply_annotation_bbox_change_reports_workspace_write_error() -> None:
    app_state.selection.selected_image_path = Path("/tmp/frame.png")
    app_state.project.selected_image_info = _media_record(42)
    app_state.project.selected_image_annotations = [
        BBoxAnnotation(id=1, class_id=1, bbox=(0.0, 0.0, 10.0, 10.0))
    ]
    workspace_dataset_view = _FakeWorkspaceDatasetView(
        update_ok=False,
        update_error="write rejected",
    )
    window = _FakeWindow()
    controller, _services = _build_controller(
        app_state,
        window=window,
        workspace_dataset_view=workspace_dataset_view,
    )

    saved = controller.apply_annotation_bbox_change("id:1", (1.0, 2.0, 9.0, 8.0))

    assert saved is False
    assert workspace_dataset_view.update_calls == [
        (42, "id:1", BBoxAnnotation(id=1, class_id=1, bbox=(1.0, 2.0, 9.0, 8.0)))
    ]
    assert window.status_messages == [("write rejected", 5000)]


def test_apply_annotation_bbox_change_reports_default_workspace_write_error_when_missing_error_text() -> (
    None
):
    app_state.selection.selected_image_path = Path("/tmp/frame.png")
    app_state.project.selected_image_info = _media_record(42)
    app_state.project.selected_image_annotations = [
        BBoxAnnotation(id=1, class_id=1, bbox=(0.0, 0.0, 10.0, 10.0))
    ]
    workspace_dataset_view = _FakeWorkspaceDatasetView(
        update_ok=False,
    )
    window = _FakeWindow()
    controller, _services = _build_controller(
        app_state,
        window=window,
        workspace_dataset_view=workspace_dataset_view,
    )

    saved = controller.apply_annotation_bbox_change("id:1", (1.0, 2.0, 9.0, 8.0))

    assert saved is False
    assert window.status_messages == [("Unable to save annotation changes.", 5000)]


def test_apply_deleted_annotations_reports_workspace_write_error() -> None:
    app_state.selection.selected_image_path = Path("/tmp/frame.png")
    app_state.project.selected_image_info = _media_record(7)
    app_state.project.selected_image_annotations = [
        ImageClassAnnotation(id=1, class_id=1),
        ImageClassAnnotation(id=2, class_id=1),
    ]
    workspace_dataset_view = _FakeWorkspaceDatasetView(
        replace_ok=False,
        replace_error="delete failed",
    )
    window = _FakeWindow()
    controller, _services = _build_controller(
        app_state,
        window=window,
        workspace_dataset_view=workspace_dataset_view,
    )

    saved = controller._apply_deleted_annotations(
        removed_entries=[(0, ImageClassAnnotation(id=1, class_id=1))],
        selected_annotation_keys=[],
        restore=False,
    )

    assert saved is False
    assert workspace_dataset_view.replace_calls == [
        (7, [ImageClassAnnotation(id=2, class_id=1)], "Delete annotations")
    ]
    assert window.status_messages == [("delete failed", 5000)]


def test_apply_deleted_annotations_reports_default_workspace_write_error_when_missing_error_text() -> (
    None
):
    app_state.selection.selected_image_path = Path("/tmp/frame.png")
    app_state.project.selected_image_info = _media_record(7)
    app_state.project.selected_image_annotations = [
        ImageClassAnnotation(id=1, class_id=1),
        ImageClassAnnotation(id=2, class_id=1),
    ]
    workspace_dataset_view = _FakeWorkspaceDatasetView(
        replace_ok=False,
    )
    window = _FakeWindow()
    controller, _services = _build_controller(
        app_state,
        window=window,
        workspace_dataset_view=workspace_dataset_view,
    )

    saved = controller._apply_deleted_annotations(
        removed_entries=[(0, ImageClassAnnotation(id=1, class_id=1))],
        selected_annotation_keys=[],
        restore=False,
    )

    assert saved is False
    assert window.status_messages == [("Unable to save annotation changes.", 5000)]


# -----------------------------------------------------------------------------
# SAM preview commit workflow
# These tests lock down the rules for when a SAM preview can be persisted, what
# metadata is written into the new annotation, and which transient SAM fields are
# reset after a successful commit.
# -----------------------------------------------------------------------------


def test_commit_sam_preview_returns_for_invalid_mask_shapes(monkeypatch) -> None:
    controller, services = _build_controller(app_state)

    app_state.sam.sam_current_masks = None
    controller.commit_sam_preview_annotations()

    app_state.sam.sam_current_masks = np.zeros((2, 2, 1), dtype=np.uint8)
    controller.commit_sam_preview_annotations()

    app_state.sam.sam_current_masks = np.zeros((2, 2), dtype=np.uint8)
    controller.commit_sam_preview_annotations()

    assert services.undo_manager.commands == []


def test_commit_sam_preview_shows_message_when_class_missing(monkeypatch) -> None:
    app_state.sam.sam_current_masks = np.array([[[0, 1], [1, 1]]], dtype=np.uint8)
    app_state.sam.sam_current_scores = [0.85]
    app_state.sam.sam_review_selection = [True]
    controller, services = _build_controller(app_state, classes_selected_id=None)
    info_calls: list[tuple[str, str]] = []

    monkeypatch.setattr(
        workflow_module.QMessageBox,
        "information",
        lambda _window, title, message: info_calls.append((title, message)),
    )

    controller.commit_sam_preview_annotations()

    assert info_calls == [("SAM", "Please select a class for this annotation.")]
    assert services.undo_manager.commands == []
    assert isinstance(app_state.sam.sam_current_masks, np.ndarray)


def test_commit_sam_preview_pushes_replace_command_and_resets_state(
    monkeypatch,
) -> None:
    app_state.sam.sam_model_id = "sam2.1"
    app_state.sam.sam_variant_id = "small"
    app_state.selection.selected_annotation_keys = ["id:existing"]
    app_state.project.selected_image_annotations = [
        ImageClassAnnotation(id=7, class_id=1)
    ]
    app_state.project.selected_image_info = _media_record(42)
    app_state.sam.sam_current_masks = np.array([[[0, 1], [1, 1]]], dtype=np.uint8)
    app_state.sam.sam_current_scores = [0.75]
    app_state.sam.sam_review_selection = [True]
    app_state.sam.sam_point_prompts = [(1.0, 2.0, "pos")]
    app_state.sam.sam_box_prompt = (0.0, 0.0, 1.0, 1.0)

    class _FakeSAM2Controller:
        def __init__(self) -> None:
            self.clear_prompts_calls = 0

        def clear_prompts(self) -> None:
            self.clear_prompts_calls += 1

    fake_controller = _FakeSAM2Controller()
    monkeypatch.setattr(workflow_module, "SAM2Controller", _FakeSAM2Controller)

    controller, services = _build_controller(app_state, classes_selected_id=3)
    services.runtime.sam_controller = fake_controller

    controller.commit_sam_preview_annotations()

    assert fake_controller.clear_prompts_calls == 1
    assert app_state.sam.sam_point_prompts == []
    assert app_state.sam.sam_box_prompt is None
    assert app_state.sam.sam_current_masks is None
    assert app_state.sam.sam_current_scores == []
    assert app_state.sam.sam_review_selection == []
    assert app_state.sam.sam_review_active_mask_index is None

    assert len(services.undo_manager.commands) == 1
    command = services.undo_manager.commands[0]
    assert isinstance(command, ReplaceImageAnnotationsCommand)
    assert command.text() == "Add SAM Annotation"
    assert command.old_selected_keys == ["id:existing"]
    assert command.new_selected_keys == ["id:8"]
    assert len(command.new_annotations) == 2
    new_annotation = command.new_annotations[-1]
    assert new_annotation.id == 8
    assert isinstance(new_annotation, MaskAnnotation)
    assert new_annotation.class_id == 3
    assert new_annotation.image_id == 42
    assert new_annotation.source_type == "sam_annotation"
    assert new_annotation.origin is not None
    assert new_annotation.origin.kind == "model"
    assert new_annotation.origin.id == "sam2.1"
    assert new_annotation.origin.version == "small"
    assert new_annotation.origin.run_id is None
    assert new_annotation.bbox is not None
    assert len(new_annotation.bbox) == 4
    assert isinstance(new_annotation.segmentation, RLEMask)


def test_commit_sam_preview_commits_all_selected_annotations(monkeypatch) -> None:
    app_state.project.selected_image_annotations = [
        ImageClassAnnotation(id=2, class_id=1)
    ]
    app_state.sam.sam_current_masks = np.array(
        [
            [[0, 1], [1, 1]],
            [[1, 0], [0, 0]],
            [[0, 0], [1, 0]],
        ],
        dtype=np.uint8,
    )
    app_state.sam.sam_current_scores = [0.9, 0.1, 0.7]
    app_state.sam.sam_review_selection = [True, False, True]

    controller, services = _build_controller(app_state, classes_selected_id=5)
    services.runtime.sam_controller = object()

    controller.commit_sam_preview_annotations()

    assert len(services.undo_manager.commands) == 1
    command = services.undo_manager.commands[0]
    assert isinstance(command, ReplaceImageAnnotationsCommand)
    assert len(command.new_annotations) == 3
    added_annotations = command.new_annotations[-2:]
    assert all(annotation.class_id == 5 for annotation in added_annotations)
    assert [annotation.score for annotation in added_annotations] == [0.9, 0.7]


def test_commit_sam_preview_handles_bbox_and_area_failures(monkeypatch) -> None:
    app_state.project.selected_image_annotations = []
    app_state.sam.sam_current_masks = np.array([[[0, 1], [1, 1]]], dtype=np.uint8)
    app_state.sam.sam_current_scores = [0.25]
    app_state.sam.sam_review_selection = [True]

    monkeypatch.setattr(
        workflow_module.coco_mask,
        "toBbox",
        lambda _seg: (_ for _ in ()).throw(ValueError()),
    )
    monkeypatch.setattr(
        workflow_module.coco_mask,
        "area",
        lambda _seg: (_ for _ in ()).throw(ValueError()),
    )

    controller, services = _build_controller(app_state, classes_selected_id=5)
    services.runtime.sam_controller = object()

    controller.commit_sam_preview_annotations()

    assert len(services.undo_manager.commands) == 1
    command = services.undo_manager.commands[0]
    assert isinstance(command, ReplaceImageAnnotationsCommand)
    new_annotation = command.new_annotations[-1]
    assert isinstance(new_annotation, MaskAnnotation)
    assert new_annotation.bbox is None
    assert new_annotation.area == 0.0


def test_commit_sam_preview_warns_and_aborts_when_selection_out_of_sync(
    monkeypatch,
) -> None:
    app_state.project.selected_image_annotations = [
        ImageClassAnnotation(id=2, class_id=1)
    ]
    app_state.sam.sam_current_masks = np.array(
        [
            [[0, 1], [1, 1]],
            [[1, 0], [0, 0]],
        ],
        dtype=np.uint8,
    )
    app_state.sam.sam_current_scores = [0.9, 0.1]
    app_state.sam.sam_review_selection = [True]

    controller, services = _build_controller(app_state, classes_selected_id=5)
    services.runtime.sam_controller = object()
    info_calls: list[tuple[str, str]] = []

    monkeypatch.setattr(
        workflow_module.QMessageBox,
        "information",
        lambda _window, title, message: info_calls.append((title, message)),
    )

    controller.commit_sam_preview_annotations()

    assert info_calls == [
        (
            "SAM",
            "SAM review selection is out of sync. Please review selections and try again.",
        )
    ]
    assert services.undo_manager.commands == []
    assert isinstance(app_state.sam.sam_current_masks, np.ndarray)


# -----------------------------------------------------------------------------
# Annotation delete workflow
# These tests ensure delete operations remain stable: only matched rows are
# removed, command descriptions reflect singular vs plural deletes, and selected
# annotation state is preserved or cleared consistently.
# -----------------------------------------------------------------------------


def test_delete_selected_annotations_returns_when_no_selected_keys(monkeypatch) -> None:
    app_state.project.selected_image_annotations = [
        ImageClassAnnotation(id=1, class_id=1),
        ImageClassAnnotation(id=2, class_id=1),
    ]
    controller, services = _build_controller(app_state, selected_keys=[])

    controller.delete_selected_annotations()

    assert services.undo_manager.commands == []


def test_delete_selected_annotations_returns_when_no_annotations(monkeypatch) -> None:
    app_state.project.selected_image_annotations = []
    controller, services = _build_controller(app_state, selected_keys=["id:1"])

    controller.delete_selected_annotations()

    assert services.undo_manager.commands == []


def test_delete_selected_annotations_returns_when_selection_does_not_match(
    monkeypatch,
) -> None:
    app_state.project.selected_image_annotations = [
        ImageClassAnnotation(id=1, class_id=1),
        ImageClassAnnotation(id=2, class_id=1),
    ]
    app_state.selection.selected_annotation_keys = ["id:2"]
    controller, services = _build_controller(app_state, selected_keys=["id:99"])

    controller.delete_selected_annotations()

    assert services.undo_manager.commands == []


def test_delete_selected_annotations_pushes_singular_command_and_clears_selection(
    monkeypatch,
) -> None:
    app_state.project.selected_image_annotations = [
        ImageClassAnnotation(id=1, class_id=1),
        ImageClassAnnotation(id=2, class_id=1),
    ]
    app_state.selection.selected_annotation_keys = ["id:2"]
    controller, services = _build_controller(app_state, selected_keys=["id:2"])

    controller.delete_selected_annotations()

    assert len(services.undo_manager.commands) == 1
    command = services.undo_manager.commands[0]
    assert isinstance(command, DeleteImageAnnotationsCommand)
    assert command.text() == "Delete Annotation"
    assert command.old_selected_keys == ["id:2"]
    assert command.new_selected_keys == []
    assert command.removed_entries == [(1, ImageClassAnnotation(id=2, class_id=1))]


def test_delete_selected_annotations_pushes_plural_command_and_preserves_selection(
    monkeypatch,
) -> None:
    app_state.project.selected_image_annotations = [
        ImageClassAnnotation(id=1, class_id=1),
        ImageClassAnnotation(id=2, class_id=1),
        ImageClassAnnotation(id=3, class_id=1),
    ]
    app_state.selection.selected_annotation_keys = ["id:3"]
    controller, services = _build_controller(app_state, selected_keys=["id:1", "id:2"])

    controller.delete_selected_annotations()

    assert len(services.undo_manager.commands) == 1
    command = services.undo_manager.commands[0]
    assert isinstance(command, DeleteImageAnnotationsCommand)
    assert command.text() == "Delete 2 Annotations"
    assert command.old_selected_keys == ["id:3"]
    assert command.new_selected_keys == ["id:3"]
    assert command.removed_entries == [
        (0, ImageClassAnnotation(id=1, class_id=1)),
        (1, ImageClassAnnotation(id=2, class_id=1)),
    ]


def test_bbox_undo_redo_cycle_uses_workspace_dataset_view_and_restores_geometry() -> (
    None
):
    app_state.project.current_project = _typed_project_stub(Path("/tmp/project.slproj"))
    app_state.selection.selected_image_path = Path("/tmp/image.png")
    app_state.project.selected_image_info = _media_record(42)
    app_state.project.selected_image_annotations = [
        BBoxAnnotation(id=1, class_id=1, bbox=(0.0, 0.0, 10.0, 10.0))
    ]
    controller, services = _build_controller(app_state)

    controller.on_request_update_bbox_geometry(
        "id:1",
        (0.0, 0.0, 10.0, 10.0),
        (1.0, 2.0, 9.0, 8.0),
    )

    assert len(services.undo_manager.commands) == 1
    command = services.undo_manager.commands[0]
    assert isinstance(command, UpdateAnnotationBBoxCommand)

    command.redo()
    command.undo()

    assert services.workspace_dataset_view.update_calls == [
        (42, "id:1", BBoxAnnotation(id=1, class_id=1, bbox=(1.0, 2.0, 9.0, 8.0))),
        (42, "id:1", BBoxAnnotation(id=1, class_id=1, bbox=(0.0, 0.0, 10.0, 10.0))),
    ]
    assert app_state.project.selected_image_annotations == [
        BBoxAnnotation(id=1, class_id=1, bbox=(0.0, 0.0, 10.0, 10.0))
    ]


def test_polygon_undo_redo_cycle_uses_workspace_dataset_view_and_restores_geometry() -> (
    None
):
    app_state.project.current_project = _typed_project_stub(Path("/tmp/project.slproj"))
    app_state.selection.selected_image_path = Path("/tmp/image.png")
    app_state.project.selected_image_info = _media_record(21)
    app_state.project.selected_image_annotations = [
        PolygonAnnotation(
            id=1,
            class_id=1,
            segmentation=(((0.0, 0.0), (4.0, 0.0), (4.0, 3.0)),),
            bbox=(0.0, 0.0, 4.0, 3.0),
            area=6.0,
        ),
    ]
    controller, services = _build_controller(app_state)

    controller.on_request_update_polygon_geometry(
        "id:1",
        [[(0.0, 0.0), (4.0, 0.0), (4.0, 3.0)]],
        [[(1.0, 1.0), (5.0, 1.0), (5.0, 4.0)]],
    )

    assert len(services.undo_manager.commands) == 1
    command = services.undo_manager.commands[0]
    assert isinstance(command, UpdateAnnotationPolygonCommand)

    command.redo()
    command.undo()

    assert services.workspace_dataset_view.update_calls == [
        (
            21,
            "id:1",
            PolygonAnnotation(
                id=1,
                class_id=1,
                segmentation=(((1.0, 1.0), (5.0, 1.0), (5.0, 4.0)),),
                bbox=(1.0, 1.0, 4.0, 3.0),
                area=6.0,
            ),
        ),
        (
            21,
            "id:1",
            PolygonAnnotation(
                id=1,
                class_id=1,
                segmentation=(((0.0, 0.0), (4.0, 0.0), (4.0, 3.0)),),
                bbox=(0.0, 0.0, 4.0, 3.0),
                area=6.0,
            ),
        ),
    ]
    assert app_state.project.selected_image_annotations == [
        PolygonAnnotation(
            id=1,
            class_id=1,
            segmentation=(((0.0, 0.0), (4.0, 0.0), (4.0, 3.0)),),
            bbox=(0.0, 0.0, 4.0, 3.0),
            area=6.0,
        )
    ]


def test_mask_undo_redo_cycle_uses_workspace_dataset_view_and_restores_segmentation(
    monkeypatch,
) -> None:
    app_state.selection.selected_image_path = Path("/tmp/image.png")
    app_state.project.selected_image_info = _media_record(64)
    app_state.project.selected_image_annotations = [
        MaskAnnotation(
            id=1,
            class_id=1,
            segmentation=RLEMask(size=(2, 2), counts="old"),
            bbox=(0.0, 0.0, 2.0, 2.0),
            area=4.0,
        ),
    ]
    controller, services = _build_controller(app_state)

    monkeypatch.setattr(
        workflow_module,
        "mask_array_to_coco_rle",
        lambda _mask: RLEMask(size=(2, 2), counts="new"),
    )
    monkeypatch.setattr(
        workflow_module.coco_mask,
        "toBbox",
        lambda segmentation: (
            np.array([1.0, 2.0, 3.0, 4.0])
            if (
                getattr(segmentation, "counts", None)
                or (
                    segmentation.get("counts")
                    if isinstance(segmentation, dict)
                    else None
                )
            )
            == "new"
            else np.array([0.0, 0.0, 2.0, 2.0])
        ),
    )
    monkeypatch.setattr(
        workflow_module.coco_mask,
        "area",
        lambda segmentation: (
            np.array([12.0])
            if (
                getattr(segmentation, "counts", None)
                or (
                    segmentation.get("counts")
                    if isinstance(segmentation, dict)
                    else None
                )
            )
            == "new"
            else np.array([4.0])
        ),
    )

    controller.commit_mask_edit("id:1", np.array([[1, 1], [1, 0]], dtype=np.uint8))

    assert len(services.undo_manager.commands) == 1
    command = services.undo_manager.commands[0]
    assert isinstance(command, UpdateAnnotationMaskCommand)

    command.redo()
    command.undo()

    assert services.workspace_dataset_view.update_calls == [
        (
            64,
            "id:1",
            MaskAnnotation(
                id=1,
                class_id=1,
                segmentation=RLEMask(size=(2, 2), counts="new"),
                bbox=(1.0, 2.0, 3.0, 4.0),
                area=12.0,
            ),
        ),
        (
            64,
            "id:1",
            MaskAnnotation(
                id=1,
                class_id=1,
                segmentation=RLEMask(size=(2, 2), counts="old"),
                bbox=(0.0, 0.0, 2.0, 2.0),
                area=4.0,
            ),
        ),
    ]
    assert app_state.project.selected_image_annotations == [
        MaskAnnotation(
            id=1,
            class_id=1,
            segmentation=RLEMask(size=(2, 2), counts="old"),
            bbox=(0.0, 0.0, 2.0, 2.0),
            area=4.0,
        )
    ]


def test_change_class_command_redo_undo_restores_annotations_and_selection(
    monkeypatch,
) -> None:
    app_state.selection.selected_image_path = Path("/tmp/image.png")
    app_state.project.selected_image_info = _media_record(11)
    app_state.selection.selected_annotation_keys = ["id:1"]
    app_state.project.classes = [{"id": 1, "name": "A"}, {"id": 2, "name": "B"}]
    app_state.project.selected_image_annotations = [
        ImageClassAnnotation(id=1, class_id=1)
    ]
    controller, services = _build_controller(app_state, selected_keys=["id:1"])

    monkeypatch.setattr(
        workflow_module.QInputDialog,
        "getItem",
        lambda *_args, **_kwargs: ("2: B", True),
    )

    controller.change_selected_annotation_class()

    assert len(services.undo_manager.commands) == 1
    command = services.undo_manager.commands[0]
    assert isinstance(command, ReplaceImageAnnotationsCommand)
    assert command.text() == "Change Annotation Class"

    command.redo()
    command.undo()

    assert services.workspace_dataset_view.replace_calls == [
        (11, [ImageClassAnnotation(id=1, class_id=2)], "Replace annotations"),
        (11, [ImageClassAnnotation(id=1, class_id=1)], "Replace annotations"),
    ]
    assert app_state.selection.selected_annotation_keys == ["id:1"]
    assert app_state.project.selected_image_annotations == [
        ImageClassAnnotation(id=1, class_id=1)
    ]


def test_delete_annotations_command_redo_undo_restores_selection_and_rows() -> None:
    app_state.selection.selected_image_path = Path("/tmp/image.png")
    app_state.project.selected_image_info = _media_record(7)
    app_state.project.selected_image_annotations = [
        ImageClassAnnotation(id=1, class_id=1),
        ImageClassAnnotation(id=2, class_id=1),
    ]
    app_state.selection.selected_annotation_keys = ["id:2"]
    controller, services = _build_controller(app_state, selected_keys=["id:2"])

    controller.delete_selected_annotations()

    assert len(services.undo_manager.commands) == 1
    command = services.undo_manager.commands[0]
    assert isinstance(command, DeleteImageAnnotationsCommand)

    command.redo()
    assert app_state.selection.selected_annotation_keys == []
    assert app_state.project.selected_image_annotations == [
        ImageClassAnnotation(id=1, class_id=1)
    ]

    command.undo()
    assert services.workspace_dataset_view.replace_calls == [
        (7, [ImageClassAnnotation(id=1, class_id=1)], "Delete annotations"),
        (
            7,
            [
                ImageClassAnnotation(id=1, class_id=1),
                ImageClassAnnotation(id=2, class_id=1),
            ],
            "Delete annotations",
        ),
    ]
    assert app_state.selection.selected_annotation_keys == ["id:2"]
    assert app_state.project.selected_image_annotations == [
        ImageClassAnnotation(id=1, class_id=1),
        ImageClassAnnotation(id=2, class_id=1),
    ]


def test_sam_command_redo_undo_restores_selection_and_annotations(monkeypatch) -> None:
    app_state.selection.selected_image_path = Path("/tmp/image.png")
    app_state.project.selected_image_info = _media_record(42)
    app_state.selection.selected_annotation_keys = ["id:existing"]
    app_state.project.selected_image_annotations = [
        ImageClassAnnotation(id=7, class_id=1)
    ]
    app_state.sam.sam_current_masks = np.array([[[0, 1], [1, 1]]], dtype=np.uint8)
    app_state.sam.sam_current_scores = [0.75]
    app_state.sam.sam_review_selection = [True]

    monkeypatch.setattr(workflow_module, "SAM2Controller", object)
    controller, services = _build_controller(app_state, classes_selected_id=3)
    services.runtime.sam_controller = object()

    controller.commit_sam_preview_annotations()

    assert len(services.undo_manager.commands) == 1
    command = services.undo_manager.commands[0]
    assert isinstance(command, ReplaceImageAnnotationsCommand)
    assert command.text() == "Add SAM Annotation"

    command.redo()
    assert app_state.selection.selected_annotation_keys == ["id:8"]
    assert len(app_state.project.selected_image_annotations) == 2

    command.undo()
    assert services.workspace_dataset_view.replace_calls == [
        (42, command.new_annotations, "Replace annotations"),
        (42, [ImageClassAnnotation(id=7, class_id=1)], "Replace annotations"),
    ]
    assert app_state.selection.selected_annotation_keys == ["id:existing"]
    assert app_state.project.selected_image_annotations == [
        ImageClassAnnotation(id=7, class_id=1)
    ]
