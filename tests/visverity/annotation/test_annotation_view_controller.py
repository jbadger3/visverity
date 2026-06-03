from __future__ import annotations

from typing import Any

from PySide6.QtCore import QObject

from visverity.annotation.shared.annotation_view_controller import AnnotationViewController
from visverity.annotation.tool_handlers import BrushModeHandler


class _DummyAnnotationView(QObject):
    def __init__(self) -> None:
        super().__init__()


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
