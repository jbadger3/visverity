"""Smoke tests for app bootstrap wiring.

These tests protect the composition root in app.py. They do not attempt to prove
that the full GUI works; they verify that bootstrap still assembles services,
workflow/controller dependencies, and key wiring calls without breaking during
refactors.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from visverity import app as app_module
from visverity.state.app_state import AppState, app_state
from visverity.ui.main_window.settings.settings_controller import SettingsController


class _FakeSignal:
    def __init__(self) -> None:
        self.callbacks: list[Any] = []

    def connect(self, callback: Any) -> None:
        self.callbacks.append(callback)


class _FakeApp:
    def __init__(self) -> None:
        self.properties: dict[str, Any] = {}
        self.aboutToQuit = _FakeSignal()

    def setProperty(self, key: str, value: Any) -> None:
        self.properties[key] = value

    def property(self, key: str) -> Any:
        return self.properties.get(key)


class _FakeAnnotationView:
    def __init__(self) -> None:
        self.brush_size: int | None = None
        self.eraser_size: int | None = None
        self.sam_input_mode: str | None = None
        self.sam_point_label: str | None = None
        self.view_controller: Any = None

    def set_brush_size(self, value: int) -> None:
        self.brush_size = value

    def set_eraser_size(self, value: int) -> None:
        self.eraser_size = value

    def set_sam_input_mode(self, value: str) -> None:
        self.sam_input_mode = value

    def set_sam_point_label(self, value: str) -> None:
        self.sam_point_label = value

    def bind_view_controller(self, controller: Any) -> None:
        self.view_controller = controller


class _FakeWindow:
    def __init__(self, annotation_view: _FakeAnnotationView | None = None) -> None:
        self._annotation_view = annotation_view
        self.shown = False

    def findChild(self, _child_type: Any, object_name: str) -> Any:
        if object_name == "annotationView":
            return self._annotation_view
        return None

    def show(self) -> None:
        self.shown = True


class _FakeDispatcher:
    def on_category_visibility_changed(self, *_args: Any) -> None:
        return None

    def on_category_name_changed(self, *_args: Any) -> None:
        return None

    def on_category_color_changed(self, *_args: Any) -> None:
        return None

    def on_annotation_visibility_changed(self, *_args: Any) -> None:
        return None

    def on_annotation_selected(self, *_args: Any) -> None:
        return None

    def on_overlay_annotation_clicked(self, *_args: Any) -> None:
        return None


class _FakeWorkflowController:
    def configure_request_handlers(self, **_kwargs: Any) -> None:
        return None

    def on_request_add_bbox(self, *_args: Any, **_kwargs: Any) -> None:
        return None

    def on_tool_mode_state_changed(self, *_args: Any, **_kwargs: Any) -> None:
        return None

    def on_toolModeChanged(self, *_args: Any, **_kwargs: Any) -> None:
        return None

    def on_request_start_polygon_draw(self) -> bool:
        return True

    def on_request_add_polygon(self, *_args: Any, **_kwargs: Any) -> None:
        return None

    def on_request_update_bbox_geometry(self, *_args: Any, **_kwargs: Any) -> None:
        return None

    def on_request_update_polygon_geometry(self, *_args: Any, **_kwargs: Any) -> None:
        return None

    def on_request_add_sam_point(self, *_args: Any, **_kwargs: Any) -> None:
        return None

    def on_request_add_sam_box(self, *_args: Any, **_kwargs: Any) -> None:
        return None

    def on_request_reset_sam_preview(self) -> None:
        return None

    def allow_mask_tool_action(self, show_popup: bool = True) -> bool:
        del show_popup
        return True

    def on_request_apply_mask_brush(self, *_args: Any, **_kwargs: Any) -> None:
        return None

    def on_request_apply_mask_erase(self, *_args: Any, **_kwargs: Any) -> None:
        return None

    def change_selected_annotation_category(self) -> None:
        return None

    def commit_sam_preview_annotations(self) -> None:
        return None

    def delete_selected_annotations(self) -> None:
        return None


class _FakeSAMManager:
    def __init__(self) -> None:
        self.shutdown_called = False

    def reset_pending_preview(self) -> bool:
        return False

    def ensure_selected_model_ready(self, *_args: Any) -> None:
        return None

    def submit_text_prompt(self, *_args: Any, **_kwargs: Any) -> None:
        return None

    def select_model(self, *_args: Any, **_kwargs: Any) -> bool:
        return True

    def add_point_prompt(self, *_args: Any, **_kwargs: Any) -> None:
        return None

    def add_box_prompt(self, *_args: Any, **_kwargs: Any) -> None:
        return None

    def shutdown(self) -> None:
        self.shutdown_called = True


class _FakeToolbarController:
    def __init__(self, _app_state: Any) -> None:
        self._app_state = _app_state

    def select_model(self, *_args: Any) -> None:
        return None

    def add_point_prompt(self, *_args: Any) -> None:
        return None

    def add_box_prompt(self, *_args: Any) -> None:
        return None

    def shutdown(self) -> None:
        self.shutdown_called = True


class _FakeAppServices:
    latest: "_FakeAppServices | None" = None
    category_wire_calls: list[tuple[Any, Any]] = []
    project_controller_factory: Any = None

    def __init__(
        self,
        window: Any,
        app_state: AppState,
        recent_projects: Any,
    ) -> None:
        self.window = window
        self.app_state = app_state
        self.recent_projects = recent_projects
        self.dispatcher_instance: Any = None
        self.image_selection_callback: Any = None
        self.utility_functions: dict[str, Any] = {}
        self.initialize_tableview_controllers_called = 0
        self.initialize_called = 0
        self.clear_all_tableview_controllers_called = 0
        self.settings_controller = SettingsController()
        self.ui_state = SimpleNamespace(overlay_refresh_timer=None)
        self.refresh_annotation_visibility = lambda *_args, **_kwargs: None
        self.refresh_category_hotkeys = lambda *_args, **_kwargs: None
        self.show_all_annotations = lambda *_args, **_kwargs: None
        self.hide_all_annotations = lambda *_args, **_kwargs: None
        self.on_overlay_annotation_clicked = lambda *_args, **_kwargs: None
        self.render_selected_image = lambda *_args, **_kwargs: None
        self._media_list_controller = SimpleNamespace(clear=lambda: None)
        self._categories_list_controller = SimpleNamespace(selected_category_id=lambda: 1, clear=lambda: None)
        self._annotations_list_controller = SimpleNamespace(selected_annotation_keys=lambda: [], clear=lambda: None)
        self.set_categories_in_state = lambda *_args, **_kwargs: None
        self.undo_manager = SimpleNamespace(push_command=lambda *_args, **_kwargs: None, clear=lambda: None)
        self.runtime = SimpleNamespace(sam_controller=None)
        self.annotation_sync = SimpleNamespace(
            on_tool_mode_changed=lambda *_args, **_kwargs: None,
            update_selected_image=lambda *_args, **_kwargs: None,
            annotation_cache=SimpleNamespace(),
            shutdown_annotation_cache_executor=lambda: None,
        )
        self._sam_manager = _FakeSAMManager()
        self._annotation_workflow_controller: Any = None
        self._view_controller: Any = None
        project_controller_factory = _FakeAppServices.project_controller_factory
        if callable(project_controller_factory):
            self._project_controller = project_controller_factory(self)
        else:
            self._project_controller = SimpleNamespace(wire_actions=lambda _app: None)
        self.category_controller = SimpleNamespace(
            bind_buttons=lambda **kwargs: _FakeAppServices.category_bind_calls.append(kwargs),
            wire_category_buttons=lambda: _FakeAppServices.category_wire_calls.append(("wired",)),
            update_change_annotation_category_button_state=lambda: None,
        )
        _FakeAppServices.latest = self

    def _increment_clear_all_calls(self) -> None:
        self.clear_all_tableview_controllers_called += 1

    def clear_all_tableview_controllers(self) -> None:
        self._increment_clear_all_calls()

    def media_listview_controller(self) -> Any:
        return self._media_list_controller

    def categories_tableview_controller(self) -> Any:
        return self._categories_list_controller

    def annotations_list_controller(self) -> Any:
        return self._annotations_list_controller

    def annotations_tableview_controller(self) -> Any:
        return self._annotations_list_controller

    def set_on_image_selection_changed(self, callback: Any) -> None:
        self.image_selection_callback = callback

    def set_utility_functions(self, **kwargs: Any) -> None:
        self.utility_functions = kwargs

    def update_selected_image(self, *_args: Any, **_kwargs: Any) -> None:
        return None

    def initialize_tableview_controllers(self) -> None:
        self.initialize_tableview_controllers_called += 1

    def bind_annotation_view(self, annotation_view: Any) -> Any:
        bbox_signal = _FakeSignal()
        polygon_signal = _FakeSignal()
        overlay_selected_signal = _FakeSignal()
        bbox_geometry_signal = _FakeSignal()
        polygon_geometry_signal = _FakeSignal()
        sam_point_signal = _FakeSignal()
        sam_box_signal = _FakeSignal()
        sam_reset_signal = _FakeSignal()
        self._view_controller = SimpleNamespace(
            annotation_view=annotation_view,
            request_add_bbox=bbox_signal,
            request_add_polygon=polygon_signal,
            request_overlay_selected=overlay_selected_signal,
            request_update_bbox_geometry=bbox_geometry_signal,
            request_update_polygon_geometry=polygon_geometry_signal,
            request_add_sam_point=sam_point_signal,
            request_add_sam_box=sam_box_signal,
            request_reset_sam_preview=sam_reset_signal,
            set_brush_size=lambda value: setattr(annotation_view, "brush_size", value),
            set_eraser_size=lambda value: setattr(annotation_view, "eraser_size", value),
            set_sam_input_mode=lambda value: setattr(annotation_view, "sam_input_mode", value),
            set_sam_point_label=lambda value: setattr(annotation_view, "sam_point_label", value),
            set_polygon_draw_start_guard=lambda _guard: None,
            set_mask_edit_handlers=lambda **_kwargs: None,
        )
        annotation_view.bind_view_controller(self._view_controller)
        return self._view_controller

    def create_annotation_view_controller(self, annotation_view: Any) -> Any:
        return self.bind_annotation_view(annotation_view)

    def view_controller_or_none(self) -> Any:
        return self._view_controller

    def initialize(self, *, workflow_controller_factory: Any, undo_limit: int = 100) -> None:
        del undo_limit
        self.initialize_called += 1
        self._annotation_workflow_controller = workflow_controller_factory()

    @property
    def sam_manager(self) -> _FakeSAMManager:
        return self._sam_manager

    @property
    def annotation_workflow_controller(self) -> Any:
        return self._annotation_workflow_controller

    @property
    def project_controller(self) -> Any:
        return self._project_controller

    def cancel_tracked_runners(self) -> None:
        return None

def test_wire_application_initializes_services_and_bootstrap_wiring(monkeypatch) -> None:
    annotation_view = _FakeAnnotationView()
    window = _FakeWindow(annotation_view=annotation_view)
    app = _FakeApp()
    recent_projects = object()

    monkeypatch.setattr(app_module, "AppServices", _FakeAppServices)
    monkeypatch.setattr(app_module, "AnnotationWorkflowController", lambda *_args, **_kwargs: _FakeWorkflowController())
    monkeypatch.setattr(app_module, "NewProjectDialog", object())
    monkeypatch.setattr(app_module.SAMManager, "_coerce_sam_score", staticmethod(lambda value: value))

    calls: dict[str, list[tuple[Any, ...]]] = {
        "wire_actions": [],
        "toolbar_wire": [],
        "wire_sam_commit_shortcuts": [],
        "wire_annotation_delete_shortcuts": [],
        "wire_annotation_buttons": [],
        "wire_category_buttons": [],
        "wire_category_hotkeys": [],
        "wire_reactive_state_bindings": [],
        "wire_display_settings_bindings": [],
        "restore_application_settings": [],
    }

    _FakeAppServices.project_controller_factory = (
        lambda services: SimpleNamespace(
            wire_actions=lambda app: calls["wire_actions"].append((services, app))
        )
    )
    monkeypatch.setattr(app_module, "ToolbarController", _FakeToolbarController)
    monkeypatch.setattr(app_module.main_window_toolbar_module, "wire", lambda *args, **kwargs: calls["toolbar_wire"].append(args))
    monkeypatch.setattr(app_module.main_window_wiring_module, "wire_sam_commit_shortcuts", lambda *args: calls["wire_sam_commit_shortcuts"].append(args))
    monkeypatch.setattr(app_module.main_window_wiring_module, "wire_annotation_delete_shortcuts", lambda *args: calls["wire_annotation_delete_shortcuts"].append(args))
    monkeypatch.setattr(app_module.main_window_wiring_module, "wire_annotation_buttons", lambda *args: calls["wire_annotation_buttons"].append(args))
    monkeypatch.setattr(app_module, "wire_category_hotkeys", lambda *args: calls["wire_category_hotkeys"].append(args))
    monkeypatch.setattr(app_module.main_window_wiring_module, "wire_reactive_state_bindings", lambda *args, **kwargs: calls["wire_reactive_state_bindings"].append(args))
    monkeypatch.setattr(app_module.settings_module, "wire_display_settings_bindings", lambda *args, **kwargs: calls["wire_display_settings_bindings"].append(args))
    monkeypatch.setattr(app_module.settings_module, "restore_application_settings", lambda *args: calls["restore_application_settings"].append(args))

    _FakeAppServices.category_bind_calls = []
    _FakeAppServices.category_wire_calls = []
    app_module._wire_application(app, window, app_state, recent_projects)
    _FakeAppServices.project_controller_factory = None

    services = _FakeAppServices.latest
    assert services is not None
    assert app.property("app_services") is services
    assert services.initialize_tableview_controllers_called == 1
    assert services.initialize_called == 1
    assert services.clear_all_tableview_controllers_called == 1
    assert isinstance(services.annotation_workflow_controller, _FakeWorkflowController)
    assert window.shown is True

    assert annotation_view.brush_size == app_state.tool.brush_size_px
    assert annotation_view.eraser_size == app_state.tool.eraser_size_px
    assert annotation_view.sam_input_mode == app_state.sam.sam_input_mode
    assert annotation_view.sam_point_label == app_state.sam.sam_point_label

    assert len(calls["wire_actions"]) == 1
    assert calls["wire_actions"][0][0] is services
    assert calls["wire_actions"][0][1] is app
    assert len(calls["wire_sam_commit_shortcuts"]) == 1
    assert len(calls["wire_annotation_delete_shortcuts"]) == 1
    assert len(calls["wire_annotation_buttons"]) == 1
    assert len(_FakeAppServices.category_bind_calls) == 1
    bound_buttons = _FakeAppServices.category_bind_calls[0]
    assert set(bound_buttons.keys()) == {
        "add_button",
        "remove_button",
        "change_annotation_category_button",
    }
    assert bound_buttons["add_button"] is None
    assert bound_buttons["remove_button"] is None
    assert bound_buttons["change_annotation_category_button"] is None
    assert len(_FakeAppServices.category_wire_calls) == 1
    assert len(calls["wire_category_hotkeys"]) == 1
    assert len(calls["wire_reactive_state_bindings"]) == 1
    assert len(calls["wire_display_settings_bindings"]) == 1
    assert len(calls["restore_application_settings"]) == 1

    assert len(app.aboutToQuit.callbacks) == 4


def test_wire_application_initializes_extension_host(monkeypatch) -> None:
    annotation_view = _FakeAnnotationView()
    window = _FakeWindow(annotation_view=annotation_view)
    app = _FakeApp()
    recent_projects = object()

    monkeypatch.setattr(app_module, "AppServices", _FakeAppServices)
    monkeypatch.setattr(app_module, "AnnotationWorkflowController", lambda *_args, **_kwargs: _FakeWorkflowController())
    monkeypatch.setattr(app_module, "NewProjectDialog", object())
    monkeypatch.setattr(app_module.SAMManager, "_coerce_sam_score", staticmethod(lambda value: value))
    _FakeAppServices.project_controller_factory = (
        lambda _services: SimpleNamespace(wire_actions=lambda _app: None)
    )
    monkeypatch.setattr(app_module, "ToolbarController", _FakeToolbarController)
    monkeypatch.setattr(app_module.main_window_toolbar_module, "wire", lambda *args, **kwargs: None)
    monkeypatch.setattr(app_module.main_window_wiring_module, "wire_sam_commit_shortcuts", lambda *args: None)
    monkeypatch.setattr(app_module.main_window_wiring_module, "wire_annotation_delete_shortcuts", lambda *args: None)
    monkeypatch.setattr(app_module.main_window_wiring_module, "wire_annotation_buttons", lambda *args: None)
    monkeypatch.setattr(app_module, "wire_category_hotkeys", lambda *args: None)
    monkeypatch.setattr(app_module.main_window_wiring_module, "wire_reactive_state_bindings", lambda *args, **kwargs: None)
    monkeypatch.setattr(app_module.settings_module, "wire_display_settings_bindings", lambda *args, **kwargs: None)
    monkeypatch.setattr(app_module.settings_module, "restore_application_settings", lambda *args: None)

    class _FakeExtensionHost:
        def __init__(self) -> None:
            self.calls: list[Any] = []

        def initialize_all(self, context: Any) -> None:
            self.calls.append(context)

    extension_host = _FakeExtensionHost()

    app_module._wire_application(app, window, app_state, recent_projects, extension_host=extension_host)
    _FakeAppServices.project_controller_factory = None

    assert len(extension_host.calls) == 1
    context = extension_host.calls[0]
    assert context.ui is not None
    assert context.state is not None
    assert context.services is not None
