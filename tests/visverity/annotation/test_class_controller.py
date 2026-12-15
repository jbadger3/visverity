from __future__ import annotations

from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any

import pytest
from PySide6.QtCore import QObject

from visverity.ui.main_window import class_controller as class_controller_module
from visverity.ui.main_window.class_controller import ClassController
from visverity.annotation.shared.class_colors import (
    class_color_from_state,
    normalize_class_color,
    palette_colors,
)
from visverity.state.app_state import AppState, app_state


@pytest.fixture(autouse=True)
def _clear_shared_project() -> Any:
    yield
    app_state.project.current_project = None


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

    def setText(self, value: str) -> None:
        self.text = value

    def setToolTip(self, value: str) -> None:
        self.tooltip = value

    def setAccessibleName(self, value: str) -> None:
        self.accessible_name = value


class _FakeCheckBox:
    def __init__(self) -> None:
        self.toggled = _FakeSignal()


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
        self._show_archived = _FakeCheckBox()

    def findChild(self, _child_type: Any, object_name: str) -> Any:
        if object_name == "addClassButton":
            return self._add_button
        if object_name == "removeClassButton":
            return self._remove_button
        if object_name == "showArchivedClassesCheckBox":
            return self._show_archived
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
        self.set_classes_calls: list[
            tuple[list[dict[str, Any]], dict[int, bool], dict[int, str]]
        ] = []

    def set_color_palette(self, palette_name: str) -> None:
        self.color_palette = palette_name

    def set_classes_editable(self, editable: bool) -> None:
        self.editable = editable

    def set_show_archived(self, show: bool) -> None:
        self.show_archived = show

    def update_class_name(self, class_id: int, name: str) -> None:
        self.name_update = (class_id, name)

    def update_class_colors(self, colors: dict[int, str]) -> None:
        self.color_updates = dict(colors)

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
    write_block_reason: str | None = None

    def require_editable(self) -> None:
        if self.write_block_reason is not None:
            raise PermissionError(self.write_block_reason)

    def save_metadata(self) -> None:
        self.save_calls += 1

    def save_classes(self, classes: list[dict[str, Any]]) -> list[dict[str, Any]]:
        self.classes = [dict(class_def) for class_def in classes]
        self.save_calls += 1
        return [dict(class_def) for class_def in self.classes]

    def save_class_colors(self, colors: dict[int, str]) -> None:
        self.classes = [
            dict(entry, color=colors.get(entry["id"], entry.get("color")))
            for entry in self.classes
        ]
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
        self.overlay_refresh_calls = 0
        self.annotation_sync = SimpleNamespace(
            refresh_annotation_visibility=self._refresh_annotation_visibility,
            request_overlay_refresh=self._request_overlay_refresh,
        )

    def _request_overlay_refresh(self) -> None:
        self.overlay_refresh_calls += 1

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
    )


@pytest.mark.parametrize("persist", [True, False])
def test_set_classes_in_state_normalizes_and_syncs_project_metadata(persist) -> None:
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
        ],
        persist=persist,
    )

    assert [entry["id"] for entry in app_state.project.classes] == [2, 3]
    assert app_state.project.class_visibility == {2: False, 3: True}
    assert app_state.project.class_colors == {
        2: normalize_class_color("#112233", 2),
        3: normalize_class_color("#abcDEF", 3),
    }
    assert project.classes == (
        [dict(class_def) for class_def in app_state.project.classes] if persist else []
    )
    assert project.save_calls == int(persist)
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


@pytest.mark.parametrize("field", ["name", "color"])
def test_class_field_save_failure_restores_view_and_preserves_state(
    monkeypatch, field: str
) -> None:
    state = AppState()
    original = [{"id": 4, "name": "Old", "color": "#101010"}]
    state.project.classes = [dict(entry) for entry in original]
    state.project.class_colors = {4: "#101010"}
    project = _FakeProject(classes=[dict(entry) for entry in original])
    state.project.current_project = project
    table = _FakeClassesTableController()
    services = _FakeServices()
    controller = _controller(state, table, app_services=services)
    warnings = []

    def fail_save(_classes):
        raise OSError("save failed")

    monkeypatch.setattr(project, "save_classes", fail_save)
    monkeypatch.setattr(
        class_controller_module.QMessageBox,
        "warning",
        lambda _window, _title, message: warnings.append(message),
    )
    if field == "name":
        controller.on_class_name_changed(4, "New")
        assert table.name_update == (4, "Old")
    else:
        controller.on_class_color_changed(4, "#ABCDEF")
        assert table.color_updates == {4: "#101010"}

    assert state.project.classes == original
    assert state.project.class_colors == {4: "#101010"}
    assert project.classes == original
    assert services.refresh_calls == 0
    assert warnings == ["save failed"]


def test_set_classes_save_failure_preserves_state_and_view(monkeypatch) -> None:
    state = AppState()
    original = [{"id": 1, "name": "Original", "color": "#123456"}]
    state.project.classes = [dict(entry) for entry in original]
    state.project.class_colors = {1: "#123456"}
    state.project.class_visibility = {1: False}
    project = _FakeProject(classes=[dict(entry) for entry in original])
    state.project.current_project = project
    table = _FakeClassesTableController()
    controller = _controller(state, table, app_services=_FakeServices())

    def fail_save(_classes):
        raise OSError("save failed")

    monkeypatch.setattr(project, "save_classes", fail_save)
    with pytest.raises(OSError, match="save failed"):
        controller.set_classes_in_state([{"id": 2, "name": "New"}])

    assert state.project.classes == original
    assert state.project.class_colors == {1: "#123456"}
    assert state.project.class_visibility == {1: False}
    assert project.classes == original
    assert table.set_classes_calls == []


@pytest.mark.parametrize("operation", ["add", "remove", "palette"])
def test_direct_class_mutations_reject_read_only_project(operation: str) -> None:
    state = AppState()
    original = [{"id": 1, "name": "Cat", "color": "#123456"}]
    state.project.classes = [dict(entry) for entry in original]
    project = _FakeProject(classes=[dict(entry) for entry in original])
    project.write_block_reason = "Project is read-only"
    state.project.current_project = project
    table = _FakeClassesTableController(selected_id=1)
    services = _FakeServices()
    controller = _controller(state, table, app_services=services)
    operation_fn = {
        "add": controller.add_class,
        "remove": controller.remove_selected_class,
        "palette": controller.map_classes_to_palette,
    }[operation]

    with pytest.raises(PermissionError, match="read-only"):
        operation_fn()

    assert state.project.classes == original
    assert project.classes == original
    assert services.pushed == []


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
        def __init__(
            self, state: AppState, class_def: dict[str, Any], on_apply: Any
        ) -> None:
            captured["state"] = state
            captured["class_def"] = class_def
            captured["on_apply"] = on_apply

    monkeypatch.setattr(
        class_controller_module, "AddClassCommand", _FakeAddClassCommand
    )

    pushed: list[Any] = []
    services = _FakeServices(pushed)
    controller = _controller(
        app_state,
        classes_controller,
        app_services=services,
    )

    controller.add_class()

    assert captured["state"] is app_state
    assert captured["class_def"] == {
        "id": 4,
        "name": "Class 4",
        "color": normalize_class_color(None, 4, app_state.viewport.color_palette),
    }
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
    controller = _controller(
        app_state, classes_controller, app_services=_FakeServices(pushed)
    )

    controller.add_class()

    assert info_calls == [("Classes", "Open or create a project first.")]
    assert pushed == []


def test_add_class_rejects_name_reserved_by_archived_class(monkeypatch) -> None:
    state = AppState()
    state.project.classes = [{"id": 1, "name": "Person", "is_archived": True}]
    state.project.current_project = _FakeProject(classes=state.project.classes)
    services = _FakeServices()
    controller = _controller(
        state, _FakeClassesTableController(), app_services=services
    )
    warnings = []
    monkeypatch.setattr(
        class_controller_module.QInputDialog,
        "getText",
        lambda *_args: ("Person", True),
    )
    monkeypatch.setattr(
        class_controller_module.QMessageBox,
        "warning",
        lambda _parent, _title, message: warnings.append(message),
    )

    controller.add_class()

    assert services.pushed == []
    assert "restore it" in warnings[0]


def test_cancel_archive_does_not_push_undo_command(monkeypatch) -> None:
    state = AppState()
    state.project.classes = [{"id": 1, "name": "Person"}]
    state.project.current_project = _FakeProject(classes=state.project.classes)
    services = _FakeServices()
    controller = _controller(
        state, _FakeClassesTableController(selected_id=1), app_services=services
    )
    monkeypatch.setattr(
        class_controller_module.QMessageBox,
        "question",
        lambda *_args: class_controller_module.QMessageBox.StandardButton.Cancel,
    )

    controller.remove_selected_class()

    assert services.pushed == []
    assert state.project.classes == [{"id": 1, "name": "Person"}]


def test_remove_selected_class_pushes_archive_command(monkeypatch) -> None:
    app_state.project.current_project = _FakeProject(classes=[])
    app_state.project.classes = [{"id": 1, "name": "A"}, {"id": 2, "name": "B"}]

    classes_controller = _FakeClassesTableController(selected_id=2)
    services = _FakeServices()
    controller = _controller(app_state, classes_controller, app_services=services)

    captured: dict[str, Any] = {}

    class _FakeArchiveClassCommand:
        def __init__(
            self, state: AppState, class_id: int, archived: bool, on_apply: Any
        ) -> None:
            captured["state"] = state
            captured["class_id"] = class_id
            captured["archived"] = archived
            captured["on_apply"] = on_apply

    monkeypatch.setattr(
        class_controller_module, "SetClassArchivedCommand", _FakeArchiveClassCommand
    )
    monkeypatch.setattr(
        class_controller_module.QMessageBox,
        "question",
        lambda *_args: class_controller_module.QMessageBox.StandardButton.Yes,
    )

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
    assert captured["archived"] is True
    assert callable(captured["on_apply"])
    assert len(pushed) == 1


def test_archive_undo_preserves_later_class_edits(monkeypatch, tmp_path) -> None:
    from visverity.projects.project import Project
    from visverity.services.undo.undo_manager import UndoManager

    project = Project.create(tmp_path / "project")
    project.save_classes(
        [
            {"id": 1, "name": "Cat"},
            {"id": 2, "name": "Dog", "color": "#222222"},
        ]
    )
    index = project.get_index()
    cat_and_dog = index.upsert_media(rel_path="media/both.png")
    dog_only = index.upsert_media(rel_path="media/dog.png")
    index.replace_media_class_counts(cat_and_dog, {("bbox", 1): 1, ("bbox", 2): 1})
    index.replace_media_class_counts(dog_only, {("bbox", 2): 1})
    index._get_connection().execute("DELETE FROM archive_dirty_tables")
    index.close()
    state = AppState()
    state.project.current_project = project
    state.project.classes = project.load_classes()
    state.project.class_colors = {1: "#FEDCBA", 2: "#222222"}
    services = _FakeServices()
    services.undo_manager = UndoManager()
    controller = _controller(
        state, _FakeClassesTableController(selected_id=1), app_services=services
    )
    monkeypatch.setattr(
        class_controller_module.QMessageBox,
        "question",
        lambda *_args: class_controller_module.QMessageBox.StandardButton.Yes,
    )

    controller.remove_selected_class()
    assert state.project.class_colors[1] == "#FEDCBA"
    index = project.get_index()
    assert index.dirty_archive_tables() == frozenset({"classes"})
    assert index.get_media(cat_and_dog).annotation_count == 2
    assert index.get_media(dog_only).annotation_count == 1
    index.close()
    controller.on_class_name_changed(2, "Wolf")
    controller.on_class_color_changed(2, "#abcdef")
    updated = project.load_classes()
    updated[0]["external_metadata"] = "preserved"
    updated.append({"id": 3, "name": "Bird"})
    project.save_classes(updated)
    index = project.get_index()
    index._get_connection().execute("DELETE FROM archive_dirty_tables")
    index.close()
    services.undo_manager.undo()
    classes = project.load_classes()
    assert classes[0]["is_archived"] is False
    assert classes[0]["external_metadata"] == "preserved"
    assert state.project.class_colors[1] == "#FEDCBA"
    assert (classes[1]["name"], classes[1]["color"]) == ("Wolf", "#abcdef")
    assert classes[2]["name"] == "Bird"
    assert state.project.classes == classes
    index = project.get_index()
    assert index.dirty_archive_tables() == frozenset({"classes"})
    index.close()
    services.undo_manager.redo()
    classes = project.load_classes()
    assert classes[0]["is_archived"] is True
    assert classes[0]["external_metadata"] == "preserved"
    assert (classes[1]["name"], classes[1]["color"]) == ("Wolf", "#abcdef")
    assert classes[2]["name"] == "Bird"
    assert state.project.classes == classes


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
    controller = _controller(
        app_state, classes_controller, app_services=_FakeServices(pushed)
    )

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

    _class_controller = _controller(
        app_state,
        classes_controller,
        window=window,
        add_button=add_button,
        remove_class_button=remove_button,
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
def test_on_class_visibility_changed_updates_state(
    class_id: int, visible: bool
) -> None:
    classes_controller = _FakeClassesTableController()
    services = _FakeServices()
    controller = _controller(app_state, classes_controller, app_services=services)

    controller.on_class_visibility_changed(class_id, visible)

    assert app_state.project.class_visibility[class_id] is visible
    assert services.refresh_calls == 1


def test_palette_changes_only_affect_missing_colors_and_new_classes() -> None:
    state = AppState()
    state.project.current_project = _FakeProject(classes=[])
    table = _FakeClassesTableController()
    controller = _controller(state, table, app_services=_FakeServices())
    controller.set_classes_in_state(
        [
            {"id": 1, "name": "Auto"},
            {"id": 2, "name": "Custom", "color": "#123456"},
        ]
    )
    original = dict(state.project.class_colors)
    state.viewport.color_palette = "glasbey-cool"
    assert table.color_palette == "glasbey-cool"
    assert state.project.class_colors == original
    controller.set_classes_in_state(
        [
            *state.project.classes,
            {"id": 3, "name": "New"},
            {"id": 4, "name": "Invalid", "color": "invalid"},
            {"id": 5, "name": "Imported", "color": [255, 0, 0]},
        ]
    )
    assert state.project.class_colors == {
        **original,
        3: palette_colors("glasbey-cool")[2],
        4: palette_colors("glasbey-cool")[3],
        5: "#FF0000",
    }
    saved = [dict(entry) for entry in state.project.current_project.classes]
    state.viewport.color_palette = "glasbey-warm"
    controller.set_classes_in_state(saved)
    assert state.project.current_project.classes == saved
    for class_id, color_hex in state.project.class_colors.items():
        overlay = class_color_from_state(state, class_id)
        assert overlay.name().upper() == color_hex
        assert overlay.alpha() == 220
    assert (
        class_color_from_state(state, 6).name().upper()
        == palette_colors("glasbey-warm")[5]
    )


def test_add_class_redo_preserves_color_after_palette_change(monkeypatch) -> None:
    state = AppState()
    state.project.current_project = _FakeProject(classes=[])
    state.viewport.color_palette = "glasbey-cool"
    services = _FakeServices()
    controller = _controller(
        state, _FakeClassesTableController(), app_services=services
    )
    monkeypatch.setattr(
        class_controller_module.QInputDialog, "getText", lambda *args: ("New", True)
    )
    controller.add_class()
    command = services.pushed[0]
    command.redo()
    original = [dict(entry) for entry in state.project.classes]
    assert original[0]["color"] == palette_colors("glasbey-cool")[0]
    command.undo()
    state.viewport.color_palette = "glasbey-warm"
    command.redo()
    assert state.project.classes == original


def test_map_classes_to_palette_replaces_all_colors_and_persists() -> None:
    state = AppState()
    state.project.classes = [
        {"id": 3, "name": "Custom", "color": "#123456", "extra": "retained"},
        {"id": 1, "name": "Automatic", "color": palette_colors()[0]},
        {"id": 257, "name": "Wraparound", "color": "#654321"},
    ]
    original = [dict(entry) for entry in state.project.classes]
    state.project.class_visibility = {3: False, 1: True, 257: True}
    state.project.current_project = _FakeProject(classes=original)
    state.viewport.color_palette = "glasbey-cool"
    table = _FakeClassesTableController()
    services = _FakeServices()
    controller = _controller(state, table, app_services=services)

    controller.map_classes_to_palette()

    expected_colors = {
        3: palette_colors("glasbey-cool")[2],
        1: palette_colors("glasbey-cool")[0],
        257: palette_colors("glasbey-cool")[0],
    }
    assert state.project.class_colors == expected_colors
    assert state.project.classes == [
        dict(entry, color=expected_colors[entry["id"]]) for entry in original
    ]
    assert state.project.class_visibility == {3: False, 1: True, 257: True}
    assert state.project.current_project.classes == state.project.classes
    assert state.project.current_project.save_calls == 1
    assert table.set_classes_calls == []
    assert table.color_updates == expected_colors
    assert services.refresh_calls == 0
    assert services.overlay_refresh_calls == 1
    for class_id, color_hex in expected_colors.items():
        assert class_color_from_state(state, class_id).name().upper() == color_hex

    controller.map_classes_to_palette()
    assert state.project.current_project.save_calls == 1
    assert services.overlay_refresh_calls == 1


@pytest.mark.parametrize("has_project,classes", [(False, [{"id": 1}]), (True, [])])
def test_map_classes_to_palette_without_project_or_classes_is_noop(
    has_project, classes
) -> None:
    state = AppState()
    state.project.classes = classes
    project = _FakeProject(classes=classes)
    state.project.current_project = project if has_project else None
    table = _FakeClassesTableController()
    services = _FakeServices()
    controller = _controller(state, table, app_services=services)

    controller.map_classes_to_palette()

    assert state.project.classes == classes
    assert project.save_calls == 0
    assert table.set_classes_calls == []
    assert services.refresh_calls == 0


def test_map_classes_save_failure_leaves_state_and_view_unchanged(monkeypatch) -> None:
    state = AppState()
    original = [{"id": 1, "name": "Custom", "color": "#123456"}]
    state.project.classes = original
    state.project.class_colors = {1: "#123456"}
    project = _FakeProject(classes=original)
    state.project.current_project = project
    table = _FakeClassesTableController()
    services = _FakeServices()
    controller = _controller(state, table, app_services=services)

    def fail_save(colors):
        raise OSError("save failed")

    monkeypatch.setattr(project, "save_class_colors", fail_save)
    with pytest.raises(OSError, match="save failed"):
        controller.map_classes_to_palette()

    assert state.project.classes == original
    assert state.project.class_colors == {1: "#123456"}
    assert project.classes == original
    assert not hasattr(table, "color_updates")
    assert services.overlay_refresh_calls == 0
