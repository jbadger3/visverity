"""Focused contract tests for AppServices.

These tests protect initialization order, controller wiring, and core lifecycle
behavior that the composition root depends on during startup and subsequent
refactors.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from visverity import app_services as app_services_module
from visverity.annotation.annotation_workflow_controller import AnnotationWorkflowController
from visverity.app_services import AppServices
from visverity.app_state import AppState
from visverity.services import ui_controller_registry as ui_registry_module


class _FakeWindow:
    def __init__(self, image_view: Any = None) -> None:
        self._image_view = image_view

    def findChild(self, _child_type: Any, object_name: str) -> Any:
        if object_name == "imageView":
            return self._image_view
        return None


class _FakeDispatcher:
    def on_category_visibility_changed(self, *_args: Any) -> None:
        return None

    def on_category_name_changed(self, *_args: Any) -> None:
        return None

    def on_category_color_changed(self, *_args: Any) -> None:
        return None

    def on_modality_visibility_changed(self, *_args: Any) -> None:
        return None

    def on_annotation_visibility_changed(self, *_args: Any) -> None:
        return None

    def on_annotation_selected(self, *_args: Any) -> None:
        return None


class _FakeUndoManager:
    def __init__(self, main_window: Any, undo_limit: int) -> None:
        self.main_window = main_window
        self.undo_limit = undo_limit


class _FakeSAMManager:
    def __init__(self, app_state: AppState, parent: Any = None, **_kwargs: Any) -> None:
        self.app_state = app_state
        self.parent = parent
        self.reset_return = False

    def reset_pending_preview(self) -> bool:
        return self.reset_return


class _FakeImageView:
    def __init__(self) -> None:
        self.flush_calls = 0
        self.prepare_calls: list[str | None] = []

    def flush_brush_session(self) -> None:
        self.flush_calls += 1

    def prepare_brush_session(self, annotation_key: str | None) -> None:
        self.prepare_calls.append(annotation_key)


class _Clearable:
    def __init__(self, name: str) -> None:
        self.name = name
        self.clear_calls = 0

    def clear(self) -> None:
        self.clear_calls += 1


def _new_services(window: Any | None = None, app_state: AppState | None = None) -> AppServices:
    return AppServices(
        window or _FakeWindow(),
        app_state or AppState(),
        recent_projects=SimpleNamespace(),
        new_project_dialog_factory=lambda _window: SimpleNamespace(),
    )


def _build_workflow_controller(window: Any, app_state: AppState) -> AnnotationWorkflowController:
    pushed_commands: list[Any] = []
    return AnnotationWorkflowController(
        window,
        app_state,
        categories_list_controller=lambda *_args: SimpleNamespace(selected_category_id=lambda: 1),
        annotations_list_controller=lambda *_args: SimpleNamespace(selected_annotation_keys=lambda: []),
        find_selected_annotation_index=lambda *_args: 0,
        apply_annotations_snapshot=lambda *_args: True,
        apply_deleted_annotations=lambda *_args: True,
        coerce_sam_score=lambda value: value,
        update_change_annotation_category_button_state=lambda: None,
        push_undo_command=lambda command: pushed_commands.append(command),
        sam2_controller_getter=lambda: None,
    )


def test_initialize_stores_core_services(monkeypatch) -> None:
    window = _FakeWindow()
    app_state = AppState()
    services = _new_services(window, app_state)

    monkeypatch.setattr(app_services_module, "UndoManager", _FakeUndoManager)
    monkeypatch.setattr(app_services_module, "SAMManager", _FakeSAMManager)

    controller = _build_workflow_controller(window, app_state)
    services.initialize(workflow_controller_factory=lambda: controller, undo_limit=33)

    assert isinstance(services.undo_manager, _FakeUndoManager)
    assert services.undo_manager.main_window is window
    assert services.undo_manager.undo_limit == 33
    assert isinstance(services.sam_manager, _FakeSAMManager)
    assert services.sam_manager.parent is window
    assert services.annotation_workflow_controller is controller


def test_initialize_rejects_invalid_workflow_controller(monkeypatch) -> None:
    services = _new_services()

    monkeypatch.setattr(app_services_module, "UndoManager", _FakeUndoManager)
    monkeypatch.setattr(app_services_module, "SAMManager", _FakeSAMManager)

    with pytest.raises(RuntimeError, match="workflow_controller_factory must return AnnotationWorkflowController"):
        services.initialize(workflow_controller_factory=lambda: object())


def test_initialize_list_controllers_requires_image_selection_callback() -> None:
    services = _new_services()

    with pytest.raises(RuntimeError, match="on_image_selection_changed callback not set"):
        services.initialize_list_controllers(dispatcher=_FakeDispatcher())


def test_initialize_list_controllers_requires_dispatcher() -> None:
    services = _new_services()
    services.set_on_image_selection_changed(lambda *_args: None)

    with pytest.raises(RuntimeError, match="Dispatcher not set"):
        services.initialize_list_controllers(dispatcher=None)


def test_initialize_list_controllers_creates_and_stores_all_controllers(monkeypatch) -> None:
    services = _new_services()
    dispatcher = _FakeDispatcher()
    selection_callback = lambda *_args: None
    services.set_on_image_selection_changed(selection_callback)

    image_controller = _Clearable("image")
    categories_controller = _Clearable("categories")
    modalities_controller = _Clearable("modalities")
    annotations_controller = _Clearable("annotations")
    created: dict[str, Any] = {}

    monkeypatch.setattr(
        ui_registry_module.ui_initialization_module,
        "create_image_list_controller",
        lambda window, on_selection_changed: (
            created.setdefault("image", (window, on_selection_changed)),
            image_controller,
        )[1],
    )
    monkeypatch.setattr(
        ui_registry_module.ui_initialization_module,
        "create_categories_list_controller",
        lambda window, **kwargs: (
            created.setdefault("categories", (window, kwargs)),
            categories_controller,
        )[1],
    )
    monkeypatch.setattr(
        ui_registry_module.ui_initialization_module,
        "create_modalities_list_controller",
        lambda window, **kwargs: (
            created.setdefault("modalities", (window, kwargs)),
            modalities_controller,
        )[1],
    )
    monkeypatch.setattr(
        ui_registry_module.ui_initialization_module,
        "create_annotations_list_controller",
        lambda window, **kwargs: (
            created.setdefault("annotations", (window, kwargs)),
            annotations_controller,
        )[1],
    )

    services.initialize_list_controllers(dispatcher=dispatcher)

    assert services.ui_controller_registry.image_list_controller() is image_controller
    assert services.ui_controller_registry.categories_list_controller() is categories_controller
    assert services.ui_controller_registry.modalities_list_controller() is modalities_controller
    assert services.ui_controller_registry.annotations_list_controller() is annotations_controller
    assert created["image"][1] is selection_callback
    assert created["categories"][1]["on_visibility_changed"] == dispatcher.on_category_visibility_changed
    assert created["categories"][1]["on_name_changed"] == dispatcher.on_category_name_changed
    assert created["categories"][1]["on_color_changed"] == dispatcher.on_category_color_changed
    assert created["modalities"][1]["on_visibility_changed"] == dispatcher.on_modality_visibility_changed
    assert created["annotations"][1]["on_visibility_changed"] == dispatcher.on_annotation_visibility_changed
    assert created["annotations"][1]["on_selection_changed"] == dispatcher.on_annotation_selected


def test_clear_all_list_controllers_calls_clear_on_cached_controllers() -> None:
    services = _new_services()
    image_controller = _Clearable("image")
    categories_controller = _Clearable("categories")
    modalities_controller = _Clearable("modalities")
    annotations_controller = _Clearable("annotations")
    services.ui_handles.image_list_controller = image_controller
    services.ui_handles.categories_list_controller = categories_controller
    services.ui_handles.modalities_list_controller = modalities_controller
    services.ui_handles.annotations_list_controller = annotations_controller

    services.ui_controller_registry.clear_all_list_controllers()

    assert image_controller.clear_calls == 1
    assert categories_controller.clear_calls == 1
    assert modalities_controller.clear_calls == 1
    assert annotations_controller.clear_calls == 1


def test_on_tool_mode_changed_flushes_and_refreshes_when_preview_reset(monkeypatch) -> None:
    image_view = _FakeImageView()
    window = _FakeWindow(image_view=image_view)
    app_state = AppState()
    app_state.selection.selected_annotation_key = "id:9"
    services = _new_services(window, app_state)
    services._sam_manager = _FakeSAMManager(app_state, parent=window)
    services._sam_manager.reset_return = True
    services.ui_state.last_tool_mode = "brush"

    refresh_calls: list[str] = []
    monkeypatch.setattr(
        services._annotation_sync,
        "refresh_annotation_visibility",
        lambda: refresh_calls.append("refresh"),
    )

    services.on_tool_mode_changed("bbox")

    assert services.ui_state.last_tool_mode == "bbox"
    assert image_view.flush_calls == 1
    assert image_view.prepare_calls == []
    assert refresh_calls == ["refresh"]


def test_on_tool_mode_changed_prepares_brush_session_when_entering_brush() -> None:
    image_view = _FakeImageView()
    window = _FakeWindow(image_view=image_view)
    app_state = AppState()
    app_state.selection.selected_annotation_key = "id:4"
    services = _new_services(window, app_state)
    services._sam_manager = _FakeSAMManager(app_state, parent=window)
    services.ui_state.last_tool_mode = "pan_zoom"

    services.on_tool_mode_changed("brush")

    assert services.ui_state.last_tool_mode == "brush"
    assert image_view.flush_calls == 0
    assert image_view.prepare_calls == ["id:4"]
