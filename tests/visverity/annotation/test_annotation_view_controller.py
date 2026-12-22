from __future__ import annotations

import logging
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest
from hotcoco import mask as coco_mask
from PySide6.QtCore import QObject, QPoint, QPointF, QSize, Qt
from PySide6.QtGui import QPixmap, QUndoStack, QWheelEvent

from visverity.annotation.shared.annotation_view_controller import (
    AnnotationViewController,
)
from visverity.annotation.shared.transform_utils import mask_array_to_coco_rle
from visverity.annotation.tool_handlers import BBoxModeHandler, BrushModeHandler
from visverity.services.undo.undo_commands import UpdateAnnotationMaskCommand
from visverity.state.dataset_state import DatasetState
from visverity.ui.main_window.annotation_view import annotation_view as view_module
from visverity.ui.main_window.annotation_view.annotation_view_keyfilter import (
    AnnotationViewKeyFilter,
)
from visverity.ui.main_window.annotation_view.annotation_view import AnnotationView


class _DummyAnnotationView(QObject):
    def __init__(self) -> None:
        super().__init__()


def test_wheel_diagnostics_record_event_without_changing_zoom(qtbot, caplog) -> None:
    view = AnnotationView()
    qtbot.addWidget(view)
    view.set_image(QPixmap(20, 20))
    initial_scale = view.transform().m11()
    event = QWheelEvent(
        QPointF(10, 10),
        QPointF(10, 10),
        QPoint(2, 5),
        QPoint(2, 0),
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
        Qt.ScrollPhase.ScrollUpdate,
        True,
    )
    with caplog.at_level(
        logging.DEBUG, logger="visverity.ui.main_window.annotation_view.annotation_view"
    ):
        view.wheelEvent(event)

    record = next(
        record
        for record in caplog.records
        if record.message == "Annotation wheel input"
    )
    assert record.fields == {
        "pixel_x": 2,
        "pixel_y": 5,
        "angle_x": 2,
        "angle_y": 0,
        "inverted": True,
        "phase": "ScrollUpdate",
        "device_type": event.device().type().name,
        "has_image": True,
        "view_scale": initial_scale,
    }
    assert view.transform().m11() == initial_scale
    assert not view._manual_zoom


@pytest.mark.parametrize(
    ("platform", "angle", "inverted", "phase", "expected_factor"),
    [
        ("linux", 120, False, Qt.ScrollPhase.NoScrollPhase, 1.25),
        ("linux", -120, False, Qt.ScrollPhase.NoScrollPhase, 0.8),
        ("linux", 120, True, Qt.ScrollPhase.NoScrollPhase, 1.25),
        ("win32", -120, True, Qt.ScrollPhase.NoScrollPhase, 0.8),
        ("linux", 240, False, Qt.ScrollPhase.NoScrollPhase, 1.25**2),
        ("linux", -30, False, Qt.ScrollPhase.NoScrollPhase, 1.25**-0.25),
        ("darwin", -30, True, Qt.ScrollPhase.ScrollUpdate, 1.25**0.25),
        ("darwin", 30, True, Qt.ScrollPhase.ScrollUpdate, 1.25**-0.25),
        ("darwin", 30, False, Qt.ScrollPhase.ScrollMomentum, 1.25**0.25),
    ],
)
def test_wheel_zoom_uses_delta_and_macos_inversion(
    qtbot, monkeypatch, platform, angle, inverted, phase, expected_factor
) -> None:
    view = AnnotationView()
    qtbot.addWidget(view)
    view.set_image(QPixmap(20, 20))
    initial_scale = view.transform().m11()
    monkeypatch.setattr(view_module, "sys", SimpleNamespace(platform=platform))
    event = QWheelEvent(
        QPointF(10, 10),
        QPointF(10, 10),
        QPoint(),
        QPoint(0, angle),
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
        phase,
        inverted,
    )

    view.wheelEvent(event)

    assert view.transform().m11() == pytest.approx(initial_scale * expected_factor)
    assert view._manual_zoom


def test_wheel_zoom_combines_small_deltas(qtbot, monkeypatch) -> None:
    view = AnnotationView()
    qtbot.addWidget(view)
    view.set_image(QPixmap(20, 20))
    initial_scale = view.transform().m11()
    monkeypatch.setattr(view_module, "sys", SimpleNamespace(platform="linux"))
    event = QWheelEvent(
        QPointF(10, 10),
        QPointF(10, 10),
        QPoint(),
        QPoint(0, 30),
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
        Qt.ScrollPhase.ScrollUpdate,
        False,
    )

    for _ in range(4):
        view.wheelEvent(event)

    assert view.transform().m11() == pytest.approx(initial_scale * 1.25)


def test_unavailable_image_placeholder_clears_on_new_image(qtbot) -> None:
    view = AnnotationView()
    qtbot.addWidget(view)
    view.resize(500, 300)
    view.show()
    view.show_unavailable_image("Image unavailable")
    assert view._unavailable_panel.isVisible()
    assert view._unavailable_message.text() == "Image unavailable"
    icon = view._unavailable_panel.findChild(
        type(view._unavailable_message), "unavailableImageIcon"
    )
    assert not icon.pixmap().isNull()
    assert icon.pixmap().deviceIndependentSize().toSize() == QSize(175, 175)
    assert view._pixmap_item is None
    view.resize(700, 400)
    qtbot.waitUntil(lambda: view._unavailable_panel.size() == view.viewport().size())
    view.set_image(QPixmap(20, 20))
    assert not view._unavailable_panel.isVisible()
    view.show_unavailable_image("Image unavailable")
    view.clear_image()
    assert not view._unavailable_panel.isVisible()


def test_unavailable_image_message_uses_available_view_width(qtbot) -> None:
    view = AnnotationView()
    qtbot.addWidget(view)
    view.resize(700, 500)
    view.show()
    view.show_unavailable_image(
        "Unable to load image! ⚠️\nThe file is missing.\n"
        + "/".join(["long-folder-name"] * 8)
    )
    qtbot.waitUntil(lambda: view._unavailable_panel.isVisible())
    message = view._unavailable_message
    assert message.width() >= view.viewport().width() - 24
    view.resize(900, 500)
    qtbot.waitUntil(lambda: message.width() >= view.viewport().width() - 24)


def test_archived_classes_are_not_available_through_number_shortcuts(qapp) -> None:
    selected = []
    classes = SimpleNamespace(
        select_class_id=lambda class_id: selected.append(class_id) or True
    )
    workflow = SimpleNamespace(get_classes_list_controller=lambda: classes)
    state = DatasetState(
        classes=[{"id": 1, "name": "Active"}, {"id": 2, "is_archived": True}]
    )
    key_filter = AnnotationViewKeyFilter(workflow, state)

    assert key_filter._select_if_exists("1")
    assert not key_filter._select_if_exists("2")
    state.classes = [{"id": 1, "name": "Active"}, {"id": 2, "is_archived": False}]
    assert key_filter._select_if_exists("2")
    assert selected == [1, 2]


def test_flush_brush_session_uses_brush_handler(monkeypatch) -> None:
    view = _DummyAnnotationView()
    controller = AnnotationViewController(view)
    brush_handler = BrushModeHandler(controller)

    called: dict[str, Any] = {}

    def _fake_flush_session(view_arg: Any) -> None:
        called["view"] = view_arg

    monkeypatch.setattr(brush_handler, "flush_session", _fake_flush_session)
    controller._mode_handlers["brush"] = brush_handler

    controller.flush_brush_session()

    assert called["view"] is view


def test_prepare_brush_session_uses_brush_handler(monkeypatch) -> None:
    view = _DummyAnnotationView()
    controller = AnnotationViewController(view)
    brush_handler = BrushModeHandler(controller)

    called: dict[str, Any] = {}

    def _fake_prepare_session(view_arg: Any, annotation_key: str | None) -> None:
        called["view"] = view_arg
        called["annotation_key"] = annotation_key

    monkeypatch.setattr(brush_handler, "prepare_session", _fake_prepare_session)
    controller._mode_handlers["brush"] = brush_handler

    controller.prepare_brush_session("anno-1")

    assert called["view"] is view
    assert called["annotation_key"] == "anno-1"


def test_is_brush_drag_active_reads_brush_handler(monkeypatch) -> None:
    controller = AnnotationViewController(_DummyAnnotationView())
    brush_handler = BrushModeHandler(controller)

    monkeypatch.setattr(brush_handler, "is_drag_active", lambda: True)
    controller._mode_handlers["brush"] = brush_handler

    assert controller.is_brush_drag_active() is True


def test_is_brush_drag_active_false_without_brush_handler() -> None:
    controller = AnnotationViewController(_DummyAnnotationView())
    controller._mode_handlers["brush"] = object()

    assert controller.is_brush_drag_active() is False


def test_bbox_creation_preview_uses_configured_border_width(qapp) -> None:
    controller = AnnotationViewController(_DummyAnnotationView())
    controller.set_bbox_border_width(0.5)
    handler = BBoxModeHandler(controller)
    view = SimpleNamespace(
        set_scene_item=lambda key, item: item,
        update_scene_item=lambda key, callback: callback(handler._preview_item),
    )
    handler._start_box_drag(view, QPointF(1.0, 1.0))
    handler._update_box_drag(view, QPointF(10.0, 10.0))
    assert handler._preview_item.pen().widthF() == 0.5


def _brush_stroke_context():
    mask = np.zeros((20, 20), dtype=np.uint8)
    mask[2, 2] = 1
    stored = {"mask": mask}
    stack = QUndoStack()
    commits = []

    def apply(key, segmentation):
        rle_payload = {
            "size": list(segmentation.size),
            "counts": segmentation.counts,
        }
        stored["mask"] = np.array(
            coco_mask.decode(rle_payload), dtype=np.uint8, copy=True
        )
        return True

    def commit(key, before, after):
        commits.append((key, np.array(before, copy=True), np.array(after, copy=True)))
        stack.push(
            UpdateAnnotationMaskCommand(
                key,
                mask_array_to_coco_rle(before),
                mask_array_to_coco_rle(after),
                apply,
                media_id=1,
                image_path=None,
            )
        )
        return key

    view = SimpleNamespace(
        _scene_mask_shape=lambda: mask.shape,
        overlay_renderer=SimpleNamespace(
            selected_mask_annotation_key="id:1",
            mask_overlay_array=lambda key: stored["mask"],
            mask_overlay_origin=lambda key: (0.0, 0.0),
        ),
        _mask_with_origin_to_canvas=lambda array, origin: np.array(array, copy=True),
        _render_mask_overlay=lambda *args, **kwargs: None,
        viewport=lambda: SimpleNamespace(update=lambda: None),
        _tool_radius_px=lambda size: 1,
        _brush_size_px=2,
        mapToScene=lambda point: QPointF(point),
    )
    controller = AnnotationViewController(_DummyAnnotationView())
    controller.set_mask_edit_handlers(
        can_edit_mask=lambda: True,
        can_create_mask=lambda: True,
        on_request_apply_mask_brush=commit,
    )
    return BrushModeHandler(controller), view, stored, stack, commits


def _brush_event(x, y, button=Qt.MouseButton.LeftButton):
    return SimpleNamespace(
        button=lambda: button,
        position=lambda: QPointF(x, y),
        accept=lambda: None,
    )


def test_brush_release_records_each_stroke_and_undo_redo_restores_masks(qapp) -> None:
    handler, view, stored, stack, commits = _brush_stroke_context()
    original = np.array(stored["mask"], copy=True)
    first = _brush_event(8, 8)
    handler.on_mouse_press(view, first)
    handler.on_mouse_move(view, _brush_event(9, 8))
    assert stack.count() == 0
    handler.on_mouse_release(view, first)
    first_mask = np.array(stored["mask"], copy=True)
    assert stack.count() == 1
    assert not handler.is_drag_active()

    second = _brush_event(14, 14)
    handler.on_mouse_press(view, second)
    handler.on_mouse_release(view, second)
    second_mask = np.array(stored["mask"], copy=True)
    assert stack.count() == 2
    np.testing.assert_array_equal(commits[1][1], first_mask)
    handler.flush_session(view)
    assert stack.count() == 2

    stack.undo()
    np.testing.assert_array_equal(stored["mask"], first_mask)
    stack.undo()
    np.testing.assert_array_equal(stored["mask"], original)
    stack.redo()
    np.testing.assert_array_equal(stored["mask"], first_mask)
    stack.redo()
    np.testing.assert_array_equal(stored["mask"], second_mask)


def test_brush_noop_and_nonleft_releases_do_not_record_commands(qapp) -> None:
    handler, view, stored, stack, commits = _brush_stroke_context()
    stored["mask"][:] = 1
    event = _brush_event(8, 8)
    handler.on_mouse_release(view, event)
    handler.on_mouse_press(view, event)
    assert not handler.on_mouse_release(
        view, _brush_event(8, 8, Qt.MouseButton.RightButton)
    )
    assert handler.is_drag_active()
    handler.on_mouse_release(view, event)
    assert stack.count() == 0
    assert commits == []


def test_brush_after_undo_starts_from_restored_mask(qapp) -> None:
    handler, view, stored, stack, commits = _brush_stroke_context()
    original = np.array(stored["mask"], copy=True)
    first = _brush_event(8, 8)
    handler.on_mouse_press(view, first)
    handler.on_mouse_release(view, first)
    stack.undo()

    second = _brush_event(14, 14)
    handler.on_mouse_press(view, second)
    handler.on_mouse_release(view, second)

    np.testing.assert_array_equal(commits[-1][1], original)
    assert stored["mask"][8, 8] == 0
    assert stored["mask"][14, 14] == 1
    assert not stack.canRedo()


def test_new_brush_mask_release_does_not_duplicate_initial_creation(qapp) -> None:
    handler, view, stored, stack, commits = _brush_stroke_context()
    view.overlay_renderer.selected_mask_annotation_key = None
    requests = []

    def create_or_edit(key, before, after):
        requests.append(key)
        stored["mask"] = np.array(after, copy=True)
        view.overlay_renderer.selected_mask_annotation_key = "id:2"
        return "id:2"

    handler._owner.set_mask_edit_handlers(
        can_edit_mask=lambda: True,
        can_create_mask=lambda: True,
        on_request_apply_mask_brush=create_or_edit,
    )
    first = _brush_event(8, 8)
    handler.on_mouse_press(view, first)
    assert requests == [None]
    handler.on_mouse_release(view, first)
    assert requests == [None]
    assert stored["mask"][8, 8] == 1

    second = _brush_event(14, 14)
    handler.on_mouse_press(view, second)
    handler.on_mouse_release(view, second)
    assert requests == [None, "id:2"]
    assert stored["mask"][8, 8] == stored["mask"][14, 14] == 1
