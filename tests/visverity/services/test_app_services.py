"""Focused contract tests for AppServices.

These tests protect initialization order, controller wiring, and core lifecycle
behavior that the composition root depends on during startup and subsequent
refactors.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from PySide6.QtCore import Qt

from visverity.services import app_services as app_services_module
from visverity.annotation.annotation_cache import AnnotationCache
from visverity.annotation.annotation_workflow_controller import AnnotationWorkflowController
from visverity.services.app_services import AppServices
from visverity.state.app_state import AppState
from visverity.ui.main_window.settings.settings_controller import SettingsController
from visverity.ui.main_window import main_window_wiring as main_window_wiring_module


class _FakeWindow:
    def __init__(self, annotation_view: Any = None) -> None:
        self._annotation_view = annotation_view
        self._change_category_button = SimpleNamespace(enabled=None, setEnabled=self._set_button_enabled)

    def findChild(self, _child_type: Any, object_name: str) -> Any:
        if object_name == "annotationView":
            return self._annotation_view
        if object_name == "changeAnnotationCategoryButton":
            return self._change_category_button
        return None

    def _set_button_enabled(self, value: bool) -> None:
        self._change_category_button.enabled = value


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


class _FakeAnnotationView:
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


class _FakeAnnotationsListController(_Clearable):
    def __init__(self) -> None:
        super().__init__("annotations")
        self.apply_click_selection_calls: list[tuple[str | None, Qt.KeyboardModifier]] = []

    def apply_click_selection(
        self,
        annotation_key: str | None,
        modifiers: Qt.KeyboardModifier,
    ) -> None:
        self.apply_click_selection_calls.append((annotation_key, modifiers))


def _new_services(window: Any | None = None, app_state: AppState | None = None) -> AppServices:
    return AppServices(
        window or _FakeWindow(),
        app_state or AppState(),
        recent_projects=SimpleNamespace(),
        new_project_dialog_factory=lambda _window: SimpleNamespace(),
    )


def _build_workflow_controller(window: Any, app_state: AppState) -> AnnotationWorkflowController:
    pushed_commands: list[Any] = []
    annotation_view_controller = SimpleNamespace(
        annotation_view=SimpleNamespace(set_sam_prompt_overlays=lambda _prompts: None),
        set_tool_mode=lambda _mode: None,
        clear_image=lambda: None,
        set_image=lambda _pixmap: None,
        clear_overlays=lambda: None,
        set_bbox_overlays=lambda _overlays: None,
        set_segmentation_overlays=lambda _polygon_overlays, _mask_overlays: None,
        set_point_overlays=lambda _point_overlays: None,
    )
    return AnnotationWorkflowController(
        window,
        app_state,
        categories_tableview_controller=lambda: SimpleNamespace(selected_category_id=lambda: 1),
        annotations_tableview_controller=lambda: SimpleNamespace(selected_annotation_keys=lambda: []),
        coerce_sam_score=lambda value: value,
        update_change_annotation_category_button_state=lambda: None,
        push_undo_command=lambda command: pushed_commands.append(command),
        sam2_controller_getter=lambda: None,
            annotation_cache=AnnotationCache(),
        annotation_view_controller=annotation_view_controller,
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
    assert isinstance(services.settings_controller, SettingsController)
    assert services.annotation_workflow_controller is controller


def test_initialize_rejects_invalid_workflow_controller(monkeypatch) -> None:
    services = _new_services()

    monkeypatch.setattr(app_services_module, "UndoManager", _FakeUndoManager)
    monkeypatch.setattr(app_services_module, "SAMManager", _FakeSAMManager)

    with pytest.raises(RuntimeError, match="workflow_controller_factory must return AnnotationWorkflowController"):
        services.initialize(workflow_controller_factory=lambda: object())


def test_initialize_tableview_controllers_requires_image_selection_callback() -> None:
    services = _new_services()

    with pytest.raises(RuntimeError, match="on_image_selection_changed callback not set"):
        services.initialize_tableview_controllers()


def test_initialize_tableview_controllers_creates_and_stores_all_controllers(monkeypatch) -> None:
    services = _new_services()
    selection_callback = lambda *_args: None
    services.set_on_image_selection_changed(selection_callback)

    image_controller = _Clearable("image")
    categories_controller = _Clearable("categories")
    modalities_controller = _Clearable("modalities")
    annotations_controller = _FakeAnnotationsListController()
    created: dict[str, Any] = {}

    monkeypatch.setattr(
        main_window_wiring_module,
        "create_image_tableview_controller",
        lambda window, on_selection_changed: (
            created.setdefault("image", (window, on_selection_changed)),
            image_controller,
        )[1],
    )
    monkeypatch.setattr(
        main_window_wiring_module,
        "create_categories_tableview_controller",
        lambda window, **kwargs: (
            created.setdefault("categories", (window, kwargs)),
            categories_controller,
        )[1],
    )
    monkeypatch.setattr(
        main_window_wiring_module,
        "create_modalities_tableview_controller",
        lambda window, **kwargs: (
            created.setdefault("modalities", (window, kwargs)),
            modalities_controller,
        )[1],
    )
    monkeypatch.setattr(
        main_window_wiring_module,
        "create_annotations_tableview_controller",
        lambda window, **kwargs: (
            created.setdefault("annotations", (window, kwargs)),
            annotations_controller,
        )[1],
    )

    services.initialize_tableview_controllers()

    assert services.image_tableview_controller() is image_controller
    assert services.categories_tableview_controller() is categories_controller
    assert services.modalities_tableview_controller() is modalities_controller
    assert services.annotations_tableview_controller() is annotations_controller
    assert created["image"][1] is selection_callback
    assert created["categories"][1]["on_visibility_changed"] == services.on_category_visibility_changed
    assert created["categories"][1]["on_name_changed"] == services.on_category_name_changed
    assert created["categories"][1]["on_color_changed"] == services.on_category_color_changed
    assert created["modalities"][1]["on_visibility_changed"] == services.on_modality_visibility_changed
    assert created["annotations"][1]["on_visibility_changed"] == services.annotation_sync.set_annotation_visibility
    assert created["annotations"][1]["on_selection_changed"] == services.annotation_sync.handle_annotation_selected


def test_category_callbacks_update_state_through_category_controller_and_refresh(monkeypatch) -> None:
    services = _new_services()
    refresh_calls: list[str] = []
    calls: list[tuple[str, tuple[Any, ...]]] = []
    monkeypatch.setattr(
        app_services_module.AppServices,
        "refresh_annotation_visibility",
        lambda self, window=None, app_state=None: refresh_calls.append("refresh"),
    )
    monkeypatch.setattr(
        app_services_module.category_controller_module,
        "on_category_visibility_changed",
        lambda *args: calls.append(("visibility", args)),
    )
    monkeypatch.setattr(
        app_services_module.category_controller_module,
        "on_category_name_changed",
        lambda *args: calls.append(("name", args)),
    )
    monkeypatch.setattr(
        app_services_module.category_controller_module,
        "on_category_color_changed",
        lambda *args: calls.append(("color", args)),
    )

    services.on_category_visibility_changed(3, False)
    services.on_category_name_changed(3, "Vehicle")
    services.on_category_color_changed(3, "#abcdef")

    assert calls == [
        ("visibility", (services.window, services.app_state, 3, False)),
        ("name", (services.window, services.app_state, 3, "Vehicle")),
        ("color", (services.window, services.app_state, 3, "#abcdef")),
    ]
    assert refresh_calls == ["refresh", "refresh", "refresh"]


def test_overlay_click_selection_routes_to_annotations_tableview_controller() -> None:
    services = _new_services()
    controller = _FakeAnnotationsListController()
    services._annotations_tableview_controller = controller
    traces: list[str] = []
    services.set_utility_functions(debug_trace=traces.append)

    services.on_overlay_annotation_clicked("id:9", Qt.KeyboardModifier.ControlModifier)

    assert controller.apply_click_selection_calls == [
        ("id:9", Qt.KeyboardModifier.ControlModifier)
    ]
    assert traces == [
        "_on_overlay_annotation_clicked key=id:9 modifiers=KeyboardModifier.ControlModifier",
        "_on_overlay_annotation_clicked apply_click_selection done",
    ]


def test_category_actions_pass_direct_service_methods_to_category_controller(monkeypatch) -> None:
    services = _new_services()
    categories_controller = _Clearable("categories")
    categories_controller.selected_category_id = lambda: 7
    services._categories_tableview_controller = categories_controller
    push_calls: list[Any] = []
    services._undo_manager = SimpleNamespace(push_command=lambda command: push_calls.append(command))
    captured: dict[str, Any] = {}

    monkeypatch.setattr(
        app_services_module.category_controller_module,
        "add_category",
        lambda window, app_state, **kwargs: captured.setdefault(
            "add",
            (window, app_state, kwargs),
        ),
    )
    monkeypatch.setattr(
        app_services_module.category_controller_module,
        "remove_selected_category",
        lambda window, app_state, **kwargs: captured.setdefault(
            "remove",
            (window, app_state, kwargs),
        ),
    )
    monkeypatch.setattr(
        app_services_module.category_controller_module,
        "update_remove_category_button_state",
        lambda window, app_state, **kwargs: captured.setdefault(
            "update",
            (window, app_state, kwargs),
        ),
    )

    services.add_category()
    services.remove_selected_category()
    services.update_remove_category_button_state()

    add_window, add_state, add_kwargs = captured["add"]
    remove_window, remove_state, remove_kwargs = captured["remove"]
    update_window, update_state, update_kwargs = captured["update"]
    assert add_window is services.window
    assert add_state is services.app_state
    assert add_kwargs["apply_categories_and_refresh"] == services.apply_categories_and_refresh
    assert add_kwargs["push_undo_command"] is services.undo_manager.push_command
    assert remove_window is services.window
    assert remove_state is services.app_state
    assert remove_kwargs["categories_tableview_controller"] == services.categories_tableview_controller
    assert remove_kwargs["apply_categories_and_refresh"] == services.apply_categories_and_refresh
    assert remove_kwargs["push_undo_command"] is services.undo_manager.push_command
    assert update_window is services.window
    assert update_state is services.app_state
    assert update_kwargs["categories_tableview_controller"] == services.categories_tableview_controller
    assert update_kwargs["remove_button"] is None


def test_clear_all_tableview_controllers_calls_clear_on_cached_controllers() -> None:
    services = _new_services()
    image_controller = _Clearable("image")
    categories_controller = _Clearable("categories")
    modalities_controller = _Clearable("modalities")
    annotations_controller = _Clearable("annotations")
    services._image_tableview_controller = image_controller
    services._categories_tableview_controller = categories_controller
    services._modalities_tableview_controller = modalities_controller
    services._annotations_tableview_controller = annotations_controller

    services.clear_all_tableview_controllers()

    assert image_controller.clear_calls == 1
    assert categories_controller.clear_calls == 1
    assert modalities_controller.clear_calls == 1
    assert annotations_controller.clear_calls == 1


def test_annotation_sync_observer_flushes_and_refreshes_when_preview_reset(monkeypatch) -> None:
    annotation_view = _FakeAnnotationView()
    window = _FakeWindow(annotation_view=annotation_view)
    app_state = AppState()
    app_state.selection.selected_annotation_key = "id:9"
    services = _new_services(window, app_state)
    services._sam_manager = _FakeSAMManager(app_state, parent=window)
    services._sam_manager.reset_return = True
    services._view_controller = annotation_view
    services._wire_annotation_sync()
    services.ui_state.last_tool_mode = "brush"

    refresh_calls: list[str] = []
    monkeypatch.setattr(
        services._annotation_sync,
        "refresh_annotation_visibility",
        lambda: refresh_calls.append("refresh"),
    )

    services.annotation_sync.on_tool_mode_changed("bbox")

    assert services.ui_state.last_tool_mode == "bbox"
    assert annotation_view.flush_calls == 1
    assert annotation_view.prepare_calls == []
    assert refresh_calls == ["refresh"]


def test_annotation_sync_observer_prepares_brush_session_when_entering_brush() -> None:
    annotation_view = _FakeAnnotationView()
    window = _FakeWindow(annotation_view=annotation_view)
    app_state = AppState()
    app_state.selection.selected_annotation_key = "id:4"
    services = _new_services(window, app_state)
    services._sam_manager = _FakeSAMManager(app_state, parent=window)
    services._view_controller = annotation_view
    services._wire_annotation_sync()
    services.ui_state.last_tool_mode = "pan_zoom"

    refresh_calls: list[str] = []
    services._annotation_sync.refresh_annotation_visibility = lambda: refresh_calls.append("refresh")

    services.annotation_sync.on_tool_mode_changed("brush")

    assert services.ui_state.last_tool_mode == "brush"
    assert annotation_view.flush_calls == 0
    assert annotation_view.prepare_calls == ["id:4"]
    assert refresh_calls == ["refresh"]
