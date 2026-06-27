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
from visverity.state.app_state import AppState, app_state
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
        self.visibility_connected: list[Any] = []
        self.selection_connected: list[Any] = []
        self.model = SimpleNamespace(
            annotationVisibilityChanged=SimpleNamespace(connect=self.visibility_connected.append)
        )
        self.selectedAnnotationChanged = SimpleNamespace(connect=self.selection_connected.append)

    def apply_click_selection(
        self,
        annotation_key: str | None,
        modifiers: Qt.KeyboardModifier,
    ) -> None:
        self.apply_click_selection_calls.append((annotation_key, modifiers))


def _new_services(window: Any | None = None, state: AppState | None = None) -> AppServices:
    resolved_window = window or _FakeWindow()
    resolved_app_state = state or app_state
    return AppServices(
        resolved_window,
        resolved_app_state,
        recent_projects=SimpleNamespace(),
        undo_manager=_FakeUndoManager(main_window=resolved_window, undo_limit=100),
        sam_manager=_FakeSAMManager(resolved_app_state, parent=resolved_window),
    )


def _build_workflow_controller(window: Any, app_state: AppState) -> AnnotationWorkflowController:
    app_services = AppServices()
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
        app_services=app_services,
        categories_tableview_controller=SimpleNamespace(selected_category_id=lambda: 1),
        annotations_tableview_controller=SimpleNamespace(selected_annotation_keys=lambda: []),
        update_change_annotation_category_button_state=lambda: None,
        push_undo_command=lambda command: pushed_commands.append(command),
        sam2_controller_getter=lambda: None,
        annotation_sync_service=SimpleNamespace(annotation_cache=AnnotationCache()),
        annotation_view_controller=annotation_view_controller,
    )


def test_constructor_stores_core_services(monkeypatch) -> None:
    window = _FakeWindow()
    monkeypatch.setattr(app_services_module, "UndoManager", _FakeUndoManager)
    monkeypatch.setattr(app_services_module, "SAMManager", _FakeSAMManager)
    injected_undo_manager = _FakeUndoManager(main_window=window, undo_limit=33)

    services = AppServices(
        window,
        app_state,
        recent_projects=SimpleNamespace(),
        undo_manager=injected_undo_manager,
    )

    controller = _build_workflow_controller(window, app_state)
    services.initialize(workflow_controller_factory=lambda: controller)

    assert isinstance(services.undo_manager, _FakeUndoManager)
    assert services.undo_manager.main_window is window
    assert services.undo_manager.undo_limit == 33
    assert isinstance(services.sam_manager, _FakeSAMManager)
    assert services.sam_manager.parent is window
    assert isinstance(services.settings_controller, SettingsController)
    assert services.annotation_workflow_controller is controller


def test_initialize_rejects_invalid_workflow_controller(monkeypatch) -> None:
    monkeypatch.setattr(app_services_module, "UndoManager", _FakeUndoManager)
    monkeypatch.setattr(app_services_module, "SAMManager", _FakeSAMManager)
    services = AppServices(
        _FakeWindow(),
        app_state,
        recent_projects=SimpleNamespace(),
    )

    with pytest.raises(RuntimeError, match="workflow_controller_factory must return AnnotationWorkflowController"):
        services.initialize(workflow_controller_factory=lambda: object())


def test_initialize_tableview_controllers_creates_and_stores_all_controllers(monkeypatch) -> None:
    services = _new_services()

    categories_controller = _Clearable("categories")
    annotations_controller = _FakeAnnotationsListController()
    created: dict[str, Any] = {}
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
        "create_annotations_tableview_controller",
        lambda window, **kwargs: (
            created.setdefault("annotations", (window, kwargs)),
            annotations_controller,
        )[1],
    )

    services.initialize_tableview_controllers()

    with pytest.raises(RuntimeError, match="Media listview controller is not initialized"):
        services.media_listview_controller()
    assert services.categories_tableview_controller() is categories_controller
    assert services.annotations_tableview_controller() is annotations_controller
    assert created["categories"][1] == {}
    assert created["annotations"][1] == {}
    assert annotations_controller.visibility_connected == []
    assert annotations_controller.selection_connected == []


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


def test_clear_all_tableview_controllers_calls_clear_on_cached_controllers() -> None:
    services = _new_services()
    media_controller = _Clearable("media")
    categories_controller = _Clearable("categories")
    annotations_controller = _Clearable("annotations")
    services._media_listview_controller = media_controller
    services._categories_tableview_controller = categories_controller
    services._annotations_tableview_controller = annotations_controller

    services.clear_all_tableview_controllers()

    assert media_controller.clear_calls == 1
    assert categories_controller.clear_calls == 1
    assert annotations_controller.clear_calls == 1


