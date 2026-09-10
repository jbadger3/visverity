from __future__ import annotations

from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any

import pytest
from PySide6.QtCore import QObject

from visverity.ui.main_window import category_controller as category_controller_module
from visverity.ui.main_window.category_controller import CategoryController
from visverity.annotation.shared.category_colors import normalize_category_color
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
        remove_category_button: _FakeButton | None = None,
        change_annotation_category_button: _FakeButton | None = None,
        categories_table: _FakeTableView | None = None,
    ) -> None:
        super().__init__()
        self._add_button = add_button
        self._remove_button = remove_category_button
        self._change_annotation_category_button = change_annotation_category_button
        self._categories_table = categories_table

    def findChild(self, _child_type: Any, object_name: str) -> Any:
        if object_name == "addCategoryButton":
            return self._add_button
        if object_name == "removeCategoryButton":
            return self._remove_button
        if object_name == "changeAnnotationCategoryButton":
            return self._change_annotation_category_button
        if object_name == "categoriesTableView":
            return self._categories_table
        return None


class _FakeCategoriesTableController:
    def __init__(self, selected_id: int | None = None) -> None:
        self._selected_id = selected_id
        self._selection_model = _FakeSelectionModel()
        self.categoryNameChanged = _FakeSignal()
        self.categoryColorChanged = _FakeSignal()
        self.categoryVisibilityChanged = _FakeSignal()
        self.set_categories_calls: list[tuple[list[dict[str, Any]], dict[int, bool], dict[int, str]]] = []

    def selected_category_id(self) -> int | None:
        return self._selected_id

    def set_selected_category_id(self, value: int | None) -> None:
        self._selected_id = value

    def selectionModel(self) -> _FakeSelectionModel:
        return self._selection_model

    def set_categories(
        self,
        categories: list[dict[str, Any]],
        visibility: dict[int, bool],
        colors: dict[int, str],
    ) -> None:
        self.set_categories_calls.append((categories, visibility, colors))


@dataclass
class _FakeProject:
    categories: list[dict[str, Any]]
    save_calls: int = 0

    def save_metadata(self) -> None:
        self.save_calls += 1

    def save_categories(self, categories: list[dict[str, Any]]) -> None:
        self.categories = [dict(category) for category in categories]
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
    categories_controller: _FakeCategoriesTableController,
    *,
    window: _FakeWindow | None = None,
    add_button: _FakeButton | None = None,
    remove_category_button: _FakeButton | None = None,
    change_button: _FakeButton | None = None,
    app_services: _FakeServices | None = None,
) -> CategoryController:
    add_button = add_button or _FakeButton()
    remove_category_button = remove_category_button or _FakeButton()
    change_button = change_button or _FakeButton()
    target_window = window or _FakeWindow(
        add_button=add_button,
        remove_category_button=remove_category_button,
        change_annotation_category_button=change_button,
    )
    return CategoryController(
        target_window,
        app_state,
        app_services=app_services,
        category_tableview_controller=categories_controller,
        add_category_button=add_button,
        remove_category_button=remove_category_button,
        change_annotation_category_button=change_button,
    )


def test_set_categories_in_state_normalizes_and_syncs_project_metadata() -> None:
    app_state.project.category_visibility = {2: False, 99: True}
    app_state.project.category_colors = {2: "#112233", 77: "#445566"}
    project = _FakeProject(categories=[])
    app_state.project.current_project = project

    categories_controller = _FakeCategoriesTableController(selected_id=None)
    remove_button = _FakeButton()
    services = _FakeServices()
    controller = _controller(
        app_state,
        categories_controller,
        remove_category_button=remove_button,
        app_services=services,
    )

    controller.set_categories_in_state(
        [
            {"id": "2", "name": "Vehicle"},
            {"id": 3, "name": "Person", "color": "#abcDEF"},
            "invalid",
            {"name": "No id"},
        ]
    )

    assert [entry["id"] for entry in app_state.project.categories] == [2, 3]
    assert app_state.project.category_visibility == {2: False, 3: True}
    assert app_state.project.category_colors == {
        2: normalize_category_color("#112233", 2),
        3: normalize_category_color("#abcDEF", 3),
    }
    assert project.categories == [dict(category) for category in app_state.project.categories]
    assert project.save_calls == 1
    assert len(categories_controller.set_categories_calls) == 1
    assert remove_button.enabled is False
    assert services.refresh_calls == 1


def test_on_category_color_and_name_changed_updates_state_and_project() -> None:
    app_state.project.categories = [{"id": 4, "name": "Old", "color": "#101010"}]
    project = _FakeProject(categories=[{"id": 4, "name": "Old", "color": "#101010"}])
    app_state.project.current_project = project

    categories_controller = _FakeCategoriesTableController()
    services = _FakeServices()
    controller = _controller(app_state, categories_controller, app_services=services)

    controller.on_category_color_changed(4, "#A1B2C3")
    controller.on_category_name_changed(4, "New Name")

    assert app_state.project.category_colors[4] == "#A1B2C3"
    assert app_state.project.categories[0]["color"] == "#A1B2C3"
    assert app_state.project.categories[0]["name"] == "New Name"
    assert project.categories[0]["id"] == 4
    assert project.categories[0]["color"] == "#A1B2C3"
    assert project.categories[0]["name"] == "New Name"
    assert project.save_calls == 2
    assert services.refresh_calls == 2


def test_add_category_pushes_add_command_with_fallback_name(monkeypatch) -> None:
    app_state.project.categories = [{"id": 3, "name": "Existing"}]
    app_state.project.current_project = _FakeProject(categories=[])

    categories_controller = _FakeCategoriesTableController()
    services = _FakeServices()
    controller = _controller(app_state, categories_controller, app_services=services)

    monkeypatch.setattr(
        category_controller_module.QInputDialog,
        "getText",
        lambda *_args, **_kwargs: ("   ", True),
    )

    captured: dict[str, Any] = {}

    class _FakeAddCategoryCommand:
        def __init__(self, state: AppState, category: dict[str, Any], on_apply: Any) -> None:
            captured["state"] = state
            captured["category"] = category
            captured["on_apply"] = on_apply

    monkeypatch.setattr(category_controller_module, "AddCategoryCommand", _FakeAddCategoryCommand)

    pushed: list[Any] = []
    services = _FakeServices(pushed)
    controller = _controller(
        app_state,
        categories_controller,
        app_services=services,
    )

    controller.add_category()

    assert captured["state"] is app_state
    assert captured["category"] == {"id": 4, "name": "Category 4"}
    assert callable(captured["on_apply"])
    assert len(pushed) == 1


def test_add_category_shows_message_when_no_project(monkeypatch) -> None:
    app_state.project.current_project = None

    categories_controller = _FakeCategoriesTableController()
    services = _FakeServices()
    controller = _controller(app_state, categories_controller, app_services=services)

    info_calls: list[tuple[str, str]] = []
    monkeypatch.setattr(
        category_controller_module.QMessageBox,
        "information",
        lambda _window, title, message: info_calls.append((title, message)),
    )

    pushed: list[Any] = []
    controller = _controller(app_state, categories_controller, app_services=_FakeServices(pushed))

    controller.add_category()

    assert info_calls == [("Categories", "Open or create a project first.")]
    assert pushed == []


def test_remove_selected_category_pushes_remove_command(monkeypatch) -> None:
    app_state.project.current_project = _FakeProject(categories=[])
    app_state.project.categories = [{"id": 1, "name": "A"}, {"id": 2, "name": "B"}]

    categories_controller = _FakeCategoriesTableController(selected_id=2)
    services = _FakeServices()
    controller = _controller(app_state, categories_controller, app_services=services)

    captured: dict[str, Any] = {}

    class _FakeRemoveCategoryCommand:
        def __init__(self, state: AppState, category_id: int, on_apply: Any) -> None:
            captured["state"] = state
            captured["category_id"] = category_id
            captured["on_apply"] = on_apply

    monkeypatch.setattr(category_controller_module, "RemoveCategoryCommand", _FakeRemoveCategoryCommand)

    pushed: list[Any] = []
    services = _FakeServices(pushed)
    controller = _controller(
        app_state,
        categories_controller,
        app_services=services,
    )

    controller.remove_selected_category()

    assert captured["state"] is app_state
    assert captured["category_id"] == 2
    assert callable(captured["on_apply"])
    assert len(pushed) == 1


def test_remove_selected_category_shows_message_when_no_selection(monkeypatch) -> None:
    app_state.project.current_project = _FakeProject(categories=[])

    categories_controller = _FakeCategoriesTableController(selected_id=None)
    services = _FakeServices()
    controller = _controller(app_state, categories_controller, app_services=services)

    info_calls: list[tuple[str, str]] = []
    monkeypatch.setattr(
        category_controller_module.QMessageBox,
        "information",
        lambda _window, title, message: info_calls.append((title, message)),
    )

    pushed: list[Any] = []
    controller = _controller(app_state, categories_controller, app_services=_FakeServices(pushed))

    controller.remove_selected_category()

    assert info_calls == [("Categories", "Select a category to remove.")]
    assert pushed == []


def test_wire_category_buttons_connects_signals_and_updates_remove_state() -> None:
    categories_controller = _FakeCategoriesTableController(selected_id=None)
    add_button = _FakeButton()
    remove_button = _FakeButton()
    change_button = _FakeButton()
    categories_table = _FakeTableView()
    window = _FakeWindow(
        add_button=add_button,
        remove_category_button=remove_button,
        change_annotation_category_button=change_button,
        categories_table=categories_table,
    )

    controller = _controller(
        app_state,
        categories_controller,
        window=window,
        add_button=add_button,
        remove_category_button=remove_button,
        change_button=change_button,
        app_services=_FakeServices(),
    )

    assert len(add_button.clicked.callbacks) == 1
    assert len(remove_button.clicked.callbacks) == 1
    assert remove_button.enabled is False

    categories_controller.set_selected_category_id(9)
    categories_controller.selectionModel().selectionChanged.emit(object(), object())
    assert remove_button.enabled is True


def test_update_remove_category_button_state_no_remove_button_is_noop() -> None:
    categories_controller = _FakeCategoriesTableController(selected_id=5)
    controller = _controller(
        app_state,
        categories_controller,
        remove_category_button=None,
        app_services=_FakeServices(),
    )

    # Should not raise.
    controller.update_remove_category_button_state()


@pytest.mark.parametrize(
    ("category_id", "visible"),
    [
        (1, True),
        (2, False),
    ],
)
def test_on_category_visibility_changed_updates_state(category_id: int, visible: bool) -> None:
    categories_controller = _FakeCategoriesTableController()
    services = _FakeServices()
    controller = _controller(app_state, categories_controller, app_services=services)

    controller.on_category_visibility_changed(category_id, visible)

    assert app_state.project.category_visibility[category_id] is visible
    assert services.refresh_calls == 1
