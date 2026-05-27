from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from PySide6.QtCore import Qt

from visverity.annotation import annotation_state_change_dispatcher as dispatcher_module
from visverity.annotation.annotation_state_change_dispatcher import AnnotationStateChangeDispatcher
from visverity.app_state import AppState


class _FakeImageView:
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
    def __init__(self, image_view: _FakeImageView | None = None) -> None:
        self._image_view = image_view

    def findChild(self, _child_type: Any, object_name: str) -> _FakeImageView | None:
        if object_name == "imageView":
            return self._image_view
        return None


@dataclass
class _FakeAnnotationsListController:
    calls: list[tuple[str | None, Qt.KeyboardModifier]] = field(default_factory=list)

    def apply_click_selection(
        self,
        annotation_key: str | None,
        modifiers: Qt.KeyboardModifier,
    ) -> None:
        self.calls.append((annotation_key, modifiers))


@dataclass
class _FakeServices:
    refresh_calls: int = 0
    update_button_calls: int = 0
    debug_messages: list[str] = field(default_factory=list)
    list_controller: _FakeAnnotationsListController = field(
        default_factory=_FakeAnnotationsListController
    )

    def __post_init__(self) -> None:
        self.ui_controller_registry = type(
            "_FakeUIControllerRegistry",
            (),
            {"annotations_list_controller": lambda _self: self.list_controller},
        )()

    def refresh_annotation_visibility(self) -> None:
        self.refresh_calls += 1

    def update_change_annotation_category_button_state(self) -> None:
        self.update_button_calls += 1

    def debug_trace(self, message: str) -> None:
        self.debug_messages.append(message)

def test_on_category_visibility_changed_calls_controller_and_refresh(monkeypatch) -> None:
    app_state = AppState()
    services = _FakeServices()
    window = _FakeWindow()
    dispatcher = AnnotationStateChangeDispatcher(window, app_state, services)
    calls: list[tuple[Any, AppState, int, bool]] = []

    def _fake_handler(target_window: Any, target_app_state: AppState, category_id: int, visible: bool) -> None:
        calls.append((target_window, target_app_state, category_id, visible))

    monkeypatch.setattr(
        dispatcher_module.category_controller_module,
        "_on_category_visibility_changed",
        _fake_handler,
    )

    dispatcher.on_category_visibility_changed(3, False)

    assert calls == [(window, app_state, 3, False)]
    assert services.refresh_calls == 1


def test_on_annotation_visibility_changed_calls_controller_and_refresh(monkeypatch) -> None:
    app_state = AppState()
    services = _FakeServices()
    window = _FakeWindow()
    dispatcher = AnnotationStateChangeDispatcher(window, app_state, services)
    calls: list[tuple[Any, AppState, str, bool]] = []

    def _fake_handler(
        target_window: Any,
        target_app_state: AppState,
        annotation_key: str,
        visible: bool,
    ) -> None:
        calls.append((target_window, target_app_state, annotation_key, visible))

    monkeypatch.setattr(
        dispatcher_module.annotation_controller_module,
        "_on_annotation_visibility_changed",
        _fake_handler,
    )

    dispatcher.on_annotation_visibility_changed("id:42", True)

    assert calls == [(window, app_state, "id:42", True)]
    assert services.refresh_calls == 1


def test_on_annotation_selected_flushes_brush_session_and_prepares_new_session(monkeypatch) -> None:
    app_state = AppState()
    app_state.tool.current_tool_mode = "brush"
    app_state.selection.selected_annotation_key = "id:1"
    image_view = _FakeImageView(brush_drag_active=False)
    window = _FakeWindow(image_view=image_view)
    services = _FakeServices()
    dispatcher = AnnotationStateChangeDispatcher(window, app_state, services)
    calls: list[tuple[Any, AppState, str | None]] = []

    def _fake_handler(target_window: Any, target_app_state: AppState, annotation_key: str | None) -> None:
        calls.append((target_window, target_app_state, annotation_key))
        target_app_state.selection.selected_annotation_key = annotation_key

    monkeypatch.setattr(
        dispatcher_module.annotation_controller_module,
        "_on_annotation_selected",
        _fake_handler,
    )

    dispatcher.on_annotation_selected("id:2")

    assert calls == [(window, app_state, "id:2")]
    assert image_view.flush_calls == 1
    assert image_view.prepare_calls == ["id:2"]
    assert services.refresh_calls == 1
    assert services.update_button_calls == 1


def test_on_annotation_selected_skips_flush_during_active_brush_drag(monkeypatch) -> None:
    app_state = AppState()
    app_state.tool.current_tool_mode = "brush"
    app_state.selection.selected_annotation_key = "id:1"
    image_view = _FakeImageView(brush_drag_active=True)
    window = _FakeWindow(image_view=image_view)
    services = _FakeServices()
    dispatcher = AnnotationStateChangeDispatcher(window, app_state, services)

    def _fake_handler(target_window: Any, target_app_state: AppState, annotation_key: str | None) -> None:
        del target_window
        target_app_state.selection.selected_annotation_key = annotation_key

    monkeypatch.setattr(
        dispatcher_module.annotation_controller_module,
        "_on_annotation_selected",
        _fake_handler,
    )

    dispatcher.on_annotation_selected("id:2")

    assert image_view.flush_calls == 0
    assert image_view.prepare_calls == ["id:2"]
    assert services.refresh_calls == 1
    assert services.update_button_calls == 1


def test_on_overlay_annotation_clicked_forwards_to_list_controller() -> None:
    app_state = AppState()
    services = _FakeServices()
    window = _FakeWindow()
    dispatcher = AnnotationStateChangeDispatcher(window, app_state, services)

    dispatcher.on_overlay_annotation_clicked(
        "id:9",
        Qt.KeyboardModifier.ControlModifier,
    )

    assert services.list_controller.calls == [
        ("id:9", Qt.KeyboardModifier.ControlModifier)
    ]


def test_show_and_hide_all_annotations_update_visibility_and_refresh() -> None:
    app_state = AppState()
    app_state.project.selected_image_annotations = [
        {"id": 1},
        {"id": "abc"},
        {"label": "fallback"},
        "ignore non-dict",
    ]
    app_state.project.annotation_visibility = {"keep": True}
    services = _FakeServices()
    window = _FakeWindow()
    dispatcher = AnnotationStateChangeDispatcher(window, app_state, services)

    dispatcher.show_all_annotations()
    assert app_state.project.annotation_visibility == {
        "keep": True,
        "id:1": True,
        "id:abc": True,
        "row:3": True,
    }

    dispatcher.hide_all_annotations()
    assert app_state.project.annotation_visibility == {
        "keep": True,
        "id:1": False,
        "id:abc": False,
        "row:3": False,
    }
    assert services.refresh_calls == 2
