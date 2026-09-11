from __future__ import annotations

from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any

import pytest
from PySide6.QtCore import QObject

from visverity.ui.main_window import class_controller as class_controller_module
from visverity.ui.main_window.class_controller import ClassController
from visverity.annotation.shared.class_colors import normalize_class_color
from visverity.state.app_state import AppState, app_state

class _FakeSignal:
    def __init__(self) -> None:
        self.callbacks: list[Any] = []

    def connect(self, callback: Any) -> None:
        self.callbacks.append(callback)

    def emit(self, *args: Any) -> None:
        for callback in list(self.callbacks):
            callback(*args)


class _FakeButton:
    def __init__(self) -> None:
        self.clicked = _FakeSignal()
        self.enabled: bool | None = None

    def setEnabled(self, value: bool) -> None:
        self.enabled = bool(value)


class _FakeSelectionModel:
    def __init__(self) -> None:
        self.selectionChanged = _FakeSignal()


class _FakeTableView:
    def __init__(self) -> None:
        self._selection_model = _FakeSelectionModel()

    def selectionModel(self) -> _FakeSelectionModel:
        return self._selection_model


class _FakeWindow(QObject):
    def __init__(
        self,
        *,
        add_button: _FakeButton | None = None,
        remove_class_button: _FakeButton | None = None,
        change_annotation_class_button: _FakeButton | None = None,
        classes_table: _FakeTableView | None = None,
    ) -> None:
        super().__init__()
        self._add_button = add_button
        self._remove_button = remove_class_button
        self._change_annotation_class_button = change_annotation_class_button
        self._classes_table = classes_table

    def findChild(self, _child_type: Any, object_name: str) -> Any:
        if object_name == "addClassButton":
            return self._add_button
        if object_name == "removeClassButton":
            return self._remove_button
        if object_name == "changeAnnotationClassButton":
            return self._change_annotation_class_button
        if object_name == "classesTableView":
            return self._classes_table
        return None


class _FakeClassesTableController:
    def __init__(self, selected_id: int | None = None) -> None:
        self._selected_id = selected_id
        self._selection_model = _FakeSelectionModel()
        self.classNameChanged = _FakeSignal()
        self.classColorChanged = _FakeSignal()
        self.classVisibilityChanged = _FakeSignal()
        self.set_classes_calls: list[tuple[list[dict[str, Any]], dict[int, bool], dict[int, str]]] = []

    def selected_class_id(self) -> int | None:
        return self._selected_id

    def set_selected_class_id(self, value: int | None) -> None:
        self._selected_id = value

    def selectionModel(self) -> _FakeSelectionModel:
        return self._selection_model

    def set_classes(
        self,
        classes: list[dict[str, Any]],
        visibility: dict[int, bool],
        colors: dict[int, str],
    ) -> None:
        self.set_classes_calls.append((classes, visibility, colors))


@dataclass
class _FakeProject:
    classes: list[dict[str, Any]]
    save_calls: int = 0

    def save_metadata(self) -> None:
        self.save_calls += 1

    def save_classes(self, classes: list[dict[str, Any]]) -> None:
        self.classes = [dict(class_def) for class_def in classes]
        self.save_calls += 1


class _FakeUndoManager:
    def __init__(self, pushed: list[Any]) -> None:
        self._pushed = pushed

    def push_command(self, command: Any) -> None:
        self._pushed.append(command)


class _FakeServices:
    def __init__(self, pushed: list[Any] | None = None) -> None:
        self.pushed = pushed if pushed is not None else []
        self.undo_manager = _FakeUndoManager(self.pushed)
        self.refresh_calls = 0
        self.annotation_sync = SimpleNamespace(
            refresh_annotation_visibility=self._refresh_annotation_visibility
        )

    def _refresh_annotation_visibility(self) -> None:
        self.refresh_calls += 1


def _controller(
    app_state: AppState,
    classes_controller: _FakeClassesTableController,
    *,
    window: _FakeWindow | None = None,
    add_button: _FakeButton | None = None,
    remove_class_button: _FakeButton | None = None,
    change_button: _FakeButton | None = None,
    app_services: _FakeServices | None = None,
) -> ClassController:
    add_button = add_button or _FakeButton()
    remove_class_button = remove_class_button or _FakeButton()
    change_button = change_button or _FakeButton()
    target_window = window or _FakeWindow(
        add_button=add_button,
        remove_class_button=remove_class_button,
        change_annotation_class_button=change_button,
    )
    return ClassController(
        target_window,
        app_state,
        app_services=app_services,
        class_tableview_controller=classes_controller,
        add_class_button=add_button,
        remove_class_button=remove_class_button,
        change_annotation_class_button=change_button,
    )


def test_set_classes_in_state_normalizes_and_syncs_project_metadata() -> None:
    app_state.project.class_visibility = {2: False, 99: True}
    app_state.project.class_colors = {2: "#112233", 77: "#445566"}
    project = _FakeProject(classes=[])
    app_state.project.current_project = project

    classes_controller = _FakeClassesTableController(selected_id=None)
    remove_button = _FakeButton()
    services = _FakeServices()
    controller = _controller(
        app_state,
        classes_controller,
        remove_class_button=remove_button,
        app_services=services,
    )

    controller.set_classes_in_state(
        [
            {"id": "2", "name": "Vehicle"},
            {"id": 3, "name": "Person", "color": "#abcDEF"},
            "invalid",
            {"name": "No id"},
        ]
    )

    assert [entry["id"] for entry in app_state.project.classes] == [2, 3]
    assert app_state.project.class_visibility == {2: False, 3: True}
    assert app_state.project.class_colors == {
        2: normalize_class_color("#112233", 2),
        3: normalize_class_color("#abcDEF", 3),
    }
    assert project.classes == [dict(class_def) for class_def in app_state.project.classes]
    assert project.save_calls == 1
    assert len(classes_controller.set_classes_calls) == 1
    assert remove_button.enabled is False
    assert services.refresh_calls == 1


def test_on_class_color_and_name_changed_updates_state_and_project() -> None:
    app_state.project.classes = [{"id": 4, "name": "Old", "color": "#101010"}]
    project = _FakeProject(classes=[{"id": 4, "name": "Old", "color": "#101010"}])
    app_state.project.current_project = project

    classes_controller = _FakeClassesTableController()
    services = _FakeServices()
    controller = _controller(app_state, classes_controller, app_services=services)

    controller.on_class_color_changed(4, "#A1B2C3")
    controller.on_class_name_changed(4, "New Name")

    assert app_state.project.class_colors[4] == "#A1B2C3"
    assert app_state.project.classes[0]["color"] == "#A1B2C3"
    assert app_state.project.classes[0]["name"] == "New Name"
    assert project.classes[0]["id"] == 4
    assert project.classes[0]["color"] == "#A1B2C3"
    assert project.classes[0]["name"] == "New Name"
    assert project.save_calls == 2
    assert services.refresh_calls == 2


def test_add_class_pushes_add_command_with_fallback_name(monkeypatch) -> None:
    app_state.project.classes = [{"id": 3, "name": "Existing"}]
    app_state.project.current_project = _FakeProject(classes=[])

    classes_controller = _FakeClassesTableController()
    services = _FakeServices()
    controller = _controller(app_state, classes_controller, app_services=services)

    monkeypatch.setattr(
        class_controller_module.QInputDialog,
        "getText",
        lambda *_args, **_kwargs: ("   ", True),
    )

    captured: dict[str, Any] = {}

    class _FakeAddClassCommand:
        def __init__(self, state: AppState, class_def: dict[str, Any], on_apply: Any) -> None:
            captured["state"] = state
            captured["class_def"] = class_def
            captured["on_apply"] = on_apply

    monkeypatch.setattr(class_controller_module, "AddClassCommand", _FakeAddClassCommand)

    pushed: list[Any] = []
    services = _FakeServices(pushed)
    controller = _controller(
        app_state,
        classes_controller,
        app_services=services,
    )

    controller.add_class()

    assert captured["state"] is app_state
    assert captured["class_def"] == {"id": 4, "name": "Class 4"}
    assert callable(captured["on_apply"])
    assert len(pushed) == 1


def test_add_class_shows_message_when_no_project(monkeypatch) -> None:
    app_state.project.current_project = None

    classes_controller = _FakeClassesTableController()
    services = _FakeServices()
    controller = _controller(app_state, classes_controller, app_services=services)

    info_calls: list[tuple[str, str]] = []
    monkeypatch.setattr(
        class_controller_module.QMessageBox,
        "information",
        lambda _window, title, message: info_calls.append((title, message)),
    )

    pushed: list[Any] = []
    controller = _controller(app_state, classes_controller, app_services=_FakeServices(pushed))

    controller.add_class()

    assert info_calls == [("Classes", "Open or create a project first.")]
    assert pushed == []


def test_remove_selected_class_pushes_remove_command(monkeypatch) -> None:
    app_state.project.current_project = _FakeProject(classes=[])
    app_state.project.classes = [{"id": 1, "name": "A"}, {"id": 2, "name": "B"}]

    classes_controller = _FakeClassesTableController(selected_id=2)
    services = _FakeServices()
    controller = _controller(app_state, classes_controller, app_services=services)

    captured: dict[str, Any] = {}

    class _FakeRemoveClassCommand:
        def __init__(self, state: AppState, class_id: int, on_apply: Any) -> None:
            captured["state"] = state
            captured["class_id"] = class_id
            captured["on_apply"] = on_apply

    monkeypatch.setattr(class_controller_module, "RemoveClassCommand", _FakeRemoveClassCommand)

    pushed: list[Any] = []
    services = _FakeServices(pushed)
    controller = _controller(
        app_state,
        classes_controller,
        app_services=services,
    )

    controller.remove_selected_class()

    assert captured["state"] is app_state
    assert captured["class_id"] == 2
    assert callable(captured["on_apply"])
    assert len(pushed) == 1


def test_remove_selected_class_shows_message_when_no_selection(monkeypatch) -> None:
    app_state.project.current_project = _FakeProject(classes=[])

    classes_controller = _FakeClassesTableController(selected_id=None)
    services = _FakeServices()
    controller = _controller(app_state, classes_controller, app_services=services)

    info_calls: list[tuple[str, str]] = []
    monkeypatch.setattr(
        class_controller_module.QMessageBox,
        "information",
        lambda _window, title, message: info_calls.append((title, message)),
    )

    pushed: list[Any] = []
    controller = _controller(app_state, classes_controller, app_services=_FakeServices(pushed))

    controller.remove_selected_class()

    assert info_calls == [("Classes", "Select a class to remove.")]
    assert pushed == []


def test_wire_class_buttons_connects_signals_and_updates_remove_state() -> None:
    classes_controller = _FakeClassesTableController(selected_id=None)
    add_button = _FakeButton()
    remove_button = _FakeButton()
    change_button = _FakeButton()
    classes_table = _FakeTableView()
    window = _FakeWindow(
        add_button=add_button,
        remove_class_button=remove_button,
        change_annotation_class_button=change_button,
        classes_table=classes_table,
    )

    controller = _controller(
        app_state,
        classes_controller,
        window=window,
        add_button=add_button,
        remove_class_button=remove_button,
        change_button=change_button,
        app_services=_FakeServices(),
    )

    assert len(add_button.clicked.callbacks) == 1
    assert len(remove_button.clicked.callbacks) == 1
    assert remove_button.enabled is False

    classes_controller.set_selected_class_id(9)
    classes_controller.selectionModel().selectionChanged.emit(object(), object())
    assert remove_button.enabled is True


def test_update_remove_class_button_state_no_remove_button_is_noop() -> None:
    classes_controller = _FakeClassesTableController(selected_id=5)
    controller = _controller(
        app_state,
        classes_controller,
        remove_class_button=None,
        app_services=_FakeServices(),
    )

    # Should not raise.
    controller.update_remove_class_button_state()


@pytest.mark.parametrize(
    ("class_id", "visible"),
    [
        (1, True),
        (2, False),
    ],
)
def test_on_class_visibility_changed_updates_state(class_id: int, visible: bool) -> None:
    classes_controller = _FakeClassesTableController()
    services = _FakeServices()
    controller = _controller(app_state, classes_controller, app_services=services)

    controller.on_class_visibility_changed(class_id, visible)

    assert app_state.project.class_visibility[class_id] is visible
    assert services.refresh_calls == 1
