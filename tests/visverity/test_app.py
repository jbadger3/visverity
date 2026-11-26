"""Smoke tests for app bootstrap wiring.

These tests protect the composition root in app.py. They do not attempt to prove
that the full GUI works; they verify that bootstrap still assembles services,
workflow/controller dependencies, and key wiring calls without breaking during
refactors.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
import json
import sys

import pytest

from visverity import app as app_module
from visverity.state.app_state import AppState
from visverity.services.settings.settings_controller import SettingsController
from visverity.app_support.logging_runtime import LoggingConfig, shutdown_logging


@pytest.fixture(autouse=True)
def isolate_logging(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "argv", ["visverity"])
    monkeypatch.setattr(app_module, "get_app_data_dir", lambda: tmp_path)
    shutdown_logging()
    yield
    shutdown_logging()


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
        self.injected_services: Any = None
        self.shutdown_wired = False
        self._annotation_workflow_controller = _FakeWorkflowController()
        self.toolbar_controller = SimpleNamespace()
        self.sam_dock_controller = SimpleNamespace()
        self.classes_tableview_controller = SimpleNamespace(selected_class_id=lambda: 1)
        self.annotations_tableview_controller = SimpleNamespace(
            selected_annotation_keys=lambda: []
        )
        self.class_controller = SimpleNamespace(
            wire_class_buttons=lambda: _FakeAppServices.class_wire_calls.append(
                ("wired",)
            ),
        )
        self.annotation_view_controller = SimpleNamespace(
            annotation_view=annotation_view,
            request_add_bbox=_FakeSignal(),
            request_add_polygon=_FakeSignal(),
            request_overlay_selected=_FakeSignal(),
            request_update_bbox_geometry=_FakeSignal(),
            request_update_polygon_geometry=_FakeSignal(),
            request_add_sam_point=_FakeSignal(),
            request_add_sam_box=_FakeSignal(),
            request_reset_sam_preview=_FakeSignal(),
            set_brush_size=lambda value: setattr(annotation_view, "brush_size", value),
            set_eraser_size=lambda value: setattr(
                annotation_view, "eraser_size", value
            ),
            set_sam_input_mode=lambda value: setattr(
                annotation_view, "sam_input_mode", value
            ),
            set_sam_point_label=lambda value: setattr(
                annotation_view, "sam_point_label", value
            ),
            set_polygon_draw_start_guard=lambda _guard: None,
            set_mask_edit_handlers=lambda **_kwargs: None,
        )

    def on_overlay_annotation_clicked(self, *_args: Any, **_kwargs: Any) -> None:
        return None

    def bind_and_wire(self, services: Any) -> None:
        self.injected_services = services
        self._wire_application_shutdown()

    def _wire_application_shutdown(self) -> None:
        self.shutdown_wired = True

    def create_annotation_workflow_controller(
        self, _services: Any
    ) -> _FakeWorkflowController:
        return self._annotation_workflow_controller

    def findChild(self, _child_type: Any, object_name: str) -> Any:
        if object_name == "annotationView":
            return self._annotation_view
        return None

    def show(self) -> None:
        self.shown = True


class _FakeDispatcher:
    def on_class_visibility_changed(self, *_args: Any) -> None:
        return None

    def on_class_name_changed(self, *_args: Any) -> None:
        return None

    def on_class_color_changed(self, *_args: Any) -> None:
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

    def change_selected_annotation_class(self) -> None:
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

    def get_model_spec(self, model_id: str) -> None:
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
    class_wire_calls: list[tuple[Any, Any]] = []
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
        self.clear_all_tableview_controllers_called = 0
        self.settings_controller = SettingsController()
        self.ui_state = SimpleNamespace(overlay_refresh_timer=None)
        self.refresh_annotation_visibility = lambda *_args, **_kwargs: None
        self.refresh_class_hotkeys = lambda *_args, **_kwargs: None
        self.show_all_annotations = lambda *_args, **_kwargs: None
        self.hide_all_annotations = lambda *_args, **_kwargs: None
        self.on_overlay_annotation_clicked = lambda *_args, **_kwargs: None
        self.render_selected_image = lambda *_args, **_kwargs: None
        self._media_list_controller = SimpleNamespace(clear=lambda: None)
        self._classes_list_controller = SimpleNamespace(
            selected_class_id=lambda: 1, clear=lambda: None
        )
        self._annotations_list_controller = SimpleNamespace(
            selected_annotation_keys=lambda: [], clear=lambda: None
        )
        self.set_classes_in_state = lambda *_args, **_kwargs: None
        self.undo_manager = SimpleNamespace(
            push_command=lambda *_args, **_kwargs: None, clear=lambda: None
        )
        self.runtime = SimpleNamespace(sam_controller=None)
        self.annotation_sync = SimpleNamespace(
            on_tool_mode_changed=lambda *_args, **_kwargs: None,
            update_selected_image=lambda *_args, **_kwargs: None,
            refresh_annotation_visibility=lambda *_args, **_kwargs: None,
            annotation_cache=SimpleNamespace(),
            shutdown_annotation_cache_jobs=lambda: None,
            shutdown_annotation_cache_executor=lambda: None,
        )
        self._sam_manager = _FakeSAMManager()
        self._view_controller: Any = None
        self.workspace_dataset_view_initialized = 0
        project_controller_factory = _FakeAppServices.project_controller_factory
        if callable(project_controller_factory):
            self._project_controller = project_controller_factory(self)
        else:
            self._project_controller = SimpleNamespace(wire_actions=lambda _app: None)
        self.class_controller = SimpleNamespace(
            bind_buttons=lambda **kwargs: _FakeAppServices.class_bind_calls.append(
                kwargs
            ),
            wire_class_buttons=lambda: _FakeAppServices.class_wire_calls.append(
                ("wired",)
            ),
        )
        _FakeAppServices.latest = self

    def initialize_workspace_dataset_view(self) -> None:
        self.workspace_dataset_view_initialized += 1

    def _increment_clear_all_calls(self) -> None:
        self.clear_all_tableview_controllers_called += 1

    def clear_all_tableview_controllers(self) -> None:
        self._increment_clear_all_calls()

    def media_listview_controller(self) -> Any:
        return self._media_list_controller

    def classes_tableview_controller(self) -> Any:
        return self._classes_list_controller

    def annotations_list_controller(self) -> Any:
        return self._annotations_list_controller

    def annotations_tableview_controller(self) -> Any:
        return self._annotations_list_controller

    def set_on_image_selection_changed(self, callback: Any) -> None:
        self.image_selection_callback = callback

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
            set_eraser_size=lambda value: setattr(
                annotation_view, "eraser_size", value
            ),
            set_sam_input_mode=lambda value: setattr(
                annotation_view, "sam_input_mode", value
            ),
            set_sam_point_label=lambda value: setattr(
                annotation_view, "sam_point_label", value
            ),
            set_polygon_draw_start_guard=lambda _guard: None,
            set_mask_edit_handlers=lambda **_kwargs: None,
        )
        annotation_view.bind_view_controller(self._view_controller)
        return self._view_controller

    def create_annotation_view_controller(self, annotation_view: Any) -> Any:
        return self.bind_annotation_view(annotation_view)

    def view_controller_or_none(self) -> Any:
        return self._view_controller

    @property
    def sam_manager(self) -> _FakeSAMManager:
        return self._sam_manager

    @property
    def project_controller(self) -> Any:
        return self._project_controller

    def shutdown_runtime_jobs(self) -> None:
        return None


@pytest.mark.parametrize("platform", ["linux", "win32", "darwin"])
def test_setup_app_sets_platform_window_icon(
    monkeypatch: pytest.MonkeyPatch, platform: str
) -> None:
    from PySide6.QtGui import QIcon, QPixmap
    from PySide6.QtWidgets import QApplication, QWidget

    application = QApplication.instance() or QApplication([])
    original_icon = application.windowIcon()
    original_desktop_file = application.desktopFileName()
    original_palette = application.palette()
    original_stylesheet = application.styleSheet()
    monkeypatch.setattr(app_module, "QApplication", lambda _args: application)
    monkeypatch.setattr(
        app_module, "sys", SimpleNamespace(argv=sys.argv, platform=platform)
    )

    try:
        pixmap = QPixmap(32, 32)
        pixmap.fill()
        application.setWindowIcon(QIcon(pixmap))
        initial_icon_key = application.windowIcon().cacheKey()
        assert app_module.setup_app() is application
        if platform == "linux":
            assert application.desktopFileName() == "com.dabblingbadgerllc.visverity"
        if platform == "darwin":
            assert application.windowIcon().cacheKey() == initial_icon_key
            return
        assert not application.windowIcon().isNull()
        assert application.windowIcon().cacheKey() != initial_icon_key
        assert not application.windowIcon().pixmap(32, 32).isNull()
        window = QWidget()
        assert window.windowIcon().cacheKey() == application.windowIcon().cacheKey()
    finally:
        application.setWindowIcon(original_icon)
        application.setDesktopFileName(original_desktop_file)
        application.setPalette(original_palette)
        application.setStyleSheet(original_stylesheet)


def test_wire_application_initializes_services_and_bootstrap_wiring(
    monkeypatch,
) -> None:
    annotation_view = _FakeAnnotationView()
    window = _FakeWindow(annotation_view=annotation_view)
    fake_app = SimpleNamespace(exec=lambda: 0)

    monkeypatch.setattr(app_module, "setup_app", lambda: fake_app)
    monkeypatch.setattr(app_module, "MainWindowController", lambda _state: window)
    monkeypatch.setattr(app_module, "RecentProjectsController", lambda: object())
    monkeypatch.setattr(app_module, "AppServices", _FakeAppServices)
    monkeypatch.setattr(
        SettingsController,
        "restore_application_settings",
        lambda _self, _window, _state: None,
    )
    monkeypatch.setattr(
        app_module.main_window_toolbar_module,
        "apply_toolbar_icons",
        lambda _window: None,
    )

    result = app_module.main()

    assert result == 0
    services = window.injected_services
    assert isinstance(services, _FakeAppServices)
    assert window.shown is True
    assert window.shutdown_wired is True


def test_wire_application_initializes_extension_host(monkeypatch) -> None:
    annotation_view = _FakeAnnotationView()
    window = _FakeWindow(annotation_view=annotation_view)
    fake_app = SimpleNamespace(exec=lambda: 0)
    initialization_order = []

    monkeypatch.setattr(app_module, "setup_app", lambda: fake_app)
    monkeypatch.setattr(app_module, "MainWindowController", lambda _state: window)
    monkeypatch.setattr(app_module, "RecentProjectsController", lambda: object())
    monkeypatch.setattr(app_module, "AppServices", _FakeAppServices)
    monkeypatch.setattr(
        SettingsController,
        "restore_application_settings",
        lambda _self, _window, _state: initialization_order.append("restore_settings"),
    )
    monkeypatch.setattr(
        app_module.main_window_toolbar_module,
        "apply_toolbar_icons",
        lambda _window: None,
    )

    class _FakeExtensionHost:
        def __init__(self) -> None:
            self.calls: list[Any] = []

        def initialize_all(self, context: Any) -> None:
            assert window.injected_services is _FakeAppServices.latest
            assert initialization_order == ["restore_settings"]
            initialization_order.append("initialize_extensions")
            self.calls.append(context)

    extension_host = _FakeExtensionHost()

    result = app_module.main(extension_host=extension_host)

    assert result == 0
    assert len(extension_host.calls) == 1
    assert initialization_order == ["restore_settings", "initialize_extensions"]
    context = extension_host.calls[0]
    assert context.ui is not None
    assert context.state is not None
    assert context.services is not None


def test_bootstrap_failure_is_logged_and_logging_is_drained(monkeypatch, tmp_path):
    monkeypatch.setattr(app_module, "setup_app", lambda: SimpleNamespace())

    def fail_bootstrap(*_args):
        raise RuntimeError("bootstrap failed token=private")

    monkeypatch.setattr(app_module, "_run_app", fail_bootstrap)
    with pytest.raises(RuntimeError, match="bootstrap failed"):
        app_module.main(logging_config=LoggingConfig(tmp_path))
    records = [
        json.loads(line)
        for line in next(tmp_path.glob("*.jsonl")).read_text().splitlines()
    ]
    assert [record["message"] for record in records] == [
        "Application starting",
        "Application failed",
        "Application stopped",
    ]
    assert "RuntimeError: bootstrap failed token=[redacted]" in records[1]["exception"]


def test_qapplication_setup_failure_is_logged(monkeypatch, tmp_path):
    def fail_setup():
        raise RuntimeError("Qt setup failed")

    monkeypatch.setattr(app_module, "setup_app", fail_setup)
    with pytest.raises(RuntimeError, match="Qt setup failed"):
        app_module.main(logging_config=LoggingConfig(tmp_path))
    text = next(tmp_path.glob("*.jsonl")).read_text()
    assert "Qt setup failed" in text
    assert "Application failed" in text


@pytest.mark.parametrize(
    "arguments,environment,expected",
    [
        ([], None, "DEBUG"),
        (["--log-level", "WARNING"], None, "WARNING"),
        ([], "ERROR", "ERROR"),
    ],
)
def test_saved_debug_preference_yields_to_explicit_logging_controls(
    monkeypatch, arguments, environment, expected
):
    from visverity.app_support.logging_runtime import get_logging_runtime

    monkeypatch.setattr(SettingsController, "get_debug_logging", lambda self: True)
    monkeypatch.setattr(sys, "argv", ["visverity", *arguments])
    if environment is None:
        monkeypatch.delenv("VISVERITY_LOG_LEVEL", raising=False)
    else:
        monkeypatch.setenv("VISVERITY_LOG_LEVEL", environment)
    monkeypatch.setattr(app_module, "setup_app", lambda: SimpleNamespace())
    observed = []
    monkeypatch.setattr(
        app_module,
        "_run_app",
        lambda *args: observed.append(get_logging_runtime().level) or 0,
    )
    assert app_module.main() == 0
    assert observed == [expected]
