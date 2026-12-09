from __future__ import annotations

from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import orjson
import pytest
from PySide6.QtCore import QCoreApplication, QEvent, QPointF, Qt
from PySide6.QtGui import QColor, QPixmap
from PySide6.QtWidgets import QApplication, QDialog, QLineEdit, QMenu, QMessageBox
from shiboken6 import isValid

from visverity.annotation.shared.class_colors import palette_colors
from visverity.annotation.types import BBoxAnnotation, MaskAnnotation, RLEMask
from visverity.dataset.empty_workspace_dataset_provider import (
    EmptyWorkspaceDatasetProvider,
)
from visverity.dataset.workspace_dataset_view import WorkspaceDatasetView
from visverity.projects.project import Project
from visverity.importers.coco import CocoImportWorker
from visverity.importers.import_wizard import ImportWizard
import visverity.importers.coco as coco_module
from visverity.services.undo.undo_commands import (
    AddClassCommand,
    DeleteProjectImageCommand,
    RemoveClassCommand,
)
from visverity.services.undo.undo_manager import UndoManager
from visverity.state.app_state import AppState, app_state
from visverity.sam.sam_manager import SAMManager
import visverity.ui.main_window.main_window_controller as mw_module
from visverity.ui.main_window.main_window_controller import MainWindowController
from visverity.ui.main_window.annotation_view.annotation_item_presentation import (
    AnnotationItemPresentation,
)


def test_discard_annotation_load_failure_invalidates_and_blocks_snapshot(
    tmp_path: Path,
) -> None:
    project = Project.create(tmp_path / "project")
    media_path = project.media_dir / "a.png"
    snapshot = SimpleNamespace(media_path=media_path)
    invalidated: list[bool] = []
    blocked: list[tuple[Path, list[Path], str]] = []
    view = SimpleNamespace(
        annotations_snapshot=snapshot,
        invalidate_annotations_snapshot=lambda: invalidated.append(True),
    )
    handler = SimpleNamespace(
        _app_state=SimpleNamespace(
            project=SimpleNamespace(current_project=project),
            workspace_dataset_view=view,
        ),
        annotation_workflow_controller=SimpleNamespace(
            block_published_import=lambda *args: blocked.append(args)
        ),
    )
    error = "Unable to load annotations: malformed JSONL"

    MainWindowController._handle_discard_annotation_load_failure(
        handler,
        {
            "project_path": project.path,
            "media_path": media_path,
            "error": error,
        },
    )

    assert invalidated == [True]
    assert blocked == [(project.path, [media_path], error)]


class _FakeSignal:
    def __init__(self) -> None:
        self._callbacks: list[object] = []

    def connect(self, callback: object) -> None:
        self._callbacks.append(callback)


class _FakeImportWizard:
    def __init__(self, *, window: object, runtime_jobs: object) -> None:
        del window, runtime_jobs
        self.importCompleted = _FakeSignal()
        self.importFailed = _FakeSignal()
        self.importPublishedFailure = _FakeSignal()
        self.cocoImportFailed = _FakeSignal()
        self.importStarted = _FakeSignal()
        self.run_calls = 0

    def run_import_wizard(self) -> None:
        self.run_calls += 1


class _FakeRuntimeServices:
    def __init__(self) -> None:
        self.refresh_calls = 0
        self.overlay_refresh_calls = 0
        self.show_all_calls = 0
        self.hide_all_calls = 0

        def _refresh_annotation_visibility(*_args, **_kwargs) -> None:
            self.refresh_calls += 1

        def _request_overlay_refresh(*_args, **_kwargs) -> None:
            self.overlay_refresh_calls += 1

        def _show_all_annotations(*_args, **_kwargs) -> None:
            self.show_all_calls += 1

        def _hide_all_annotations(*_args, **_kwargs) -> None:
            self.hide_all_calls += 1

        self.runtime_jobs = SimpleNamespace(
            active_jobs=lambda: [], cancel_all=lambda: None
        )
        self.workspace_dataset_view = object()
        self.annotation_sync = SimpleNamespace(
            state=SimpleNamespace(last_tool_mode=None),
            annotation_cache=SimpleNamespace(clear=lambda: None),
            set_annotation_visibility=lambda *_args, **_kwargs: None,
            set_render_annotation_visibility_callback=lambda *_args, **_kwargs: None,
            refresh_annotation_visibility=_refresh_annotation_visibility,
            request_overlay_refresh=_request_overlay_refresh,
            queue_annotation_render_cache_rebuild=lambda *_args, **_kwargs: None,
            shutdown_annotation_cache_jobs=lambda *_args, **_kwargs: None,
            shutdown_annotation_cache_executor=lambda *_args, **_kwargs: None,
        )
        self.project_controller = SimpleNamespace(
            activeProjectChanged=_FakeSignal(),
            oxenTrackingChanged=_FakeSignal(),
            create_new_project=lambda: None,
            open_project=lambda: None,
            populate_open_recent_menu=lambda _menu: None,
            close_active_project=lambda: None,
        )
        self.oxen_manager = SimpleNamespace(
            oxenSnapshotChanged=_FakeSignal(),
            workerStopped=_FakeSignal(),
            worker_running=False,
            busy=False,
            repository_ready=False,
            last_refresh={},
            stop_worker=lambda: None,
            refresh_oxen_snapshot=lambda: None,
            add=lambda *_args, **_kwargs: None,
            commit=lambda *_args, **_kwargs: None,
        )
        self.settings_controller = SimpleNamespace(
            get_debug_logging=lambda: False,
            set_debug_logging=lambda _value: None,
            get_version_new_datasets_using_oxen=lambda: False,
            set_version_new_datasets_using_oxen=lambda _value: None,
            get_backend=lambda: "onnx",
            get_color_palette=lambda: "glasbey",
            set_backend=lambda _value: None,
            set_color_palette=lambda _value: None,
            wire_display_settings_bindings=lambda _app_state: None,
            save_window_settings=lambda *_args, **_kwargs: None,
            save_setting=lambda *_args, **_kwargs: None,
        )
        self.ui_state = SimpleNamespace(image_update_generation=0)
        self.sam_manager = SimpleNamespace(
            clear_prompts=lambda: None,
            reset_pending_preview=lambda: False,
            begin_shutdown=lambda: None,
            shutdown=lambda: None,
        )
        self.inference_service = SimpleNamespace(
            begin_shutdown=lambda: None,
            shutdown_pending=False,
            shutdown=lambda: None,
        )
        self.runtime = SimpleNamespace(sam_controller=None)
        self.show_all_annotations = _show_all_annotations
        self.hide_all_annotations = _hide_all_annotations
        self.undo_manager = SimpleNamespace(
            set_annotation_guard=lambda *_args: None,
            push_command=lambda *_args, **_kwargs: None,
            undo=lambda: None,
            redo=lambda: None,
            reload_failed_delete_annotations=lambda _project: False,
            can_undo=lambda: False,
            can_redo=lambda: False,
            set_blocked=lambda _blocked: None,
            set_class_blocked=lambda _blocked: None,
            preserve_imported_classes=lambda *_args: None,
            blockedChanged=_FakeSignal(),
            undo_stack=SimpleNamespace(
                canUndoChanged=_FakeSignal(),
                canRedoChanged=_FakeSignal(),
                indexChanged=_FakeSignal(),
            ),
        )
        self.working_tree_monitor = SimpleNamespace(
            workingTreeChanged=_FakeSignal(),
            notify=lambda: None,
            hold=lambda: None,
            release=lambda: None,
        )
        self.extension_signal_hub = SimpleNamespace(
            requestReplaceImageAnnotations=_FakeSignal(),
        )
        self.shutdown_runtime_jobs = lambda *_args, **_kwargs: None
        self.cancel_tracked_runners = lambda *_args, **_kwargs: None


@pytest.mark.parametrize("selected", [False, True])
def test_reload_annotations_recovers_failed_delete_undo(
    tmp_path: Path, selected: bool
) -> None:
    project = Project.create(tmp_path / "project")
    image = project.media_dir / "deleted.png"
    index = project.get_index()
    try:
        media_id = index.upsert_media(rel_path="media/deleted.png")
    finally:
        index.close()
    assert project.save_media_annotations(media_id, []).ok
    annotation_path = project.annotation_path_for_image(image)
    manager = UndoManager()
    manager.push_command(DeleteProjectImageCommand(project=project, image_path=image))
    annotation_path.write_text("invalid json\n")
    selection = project.media_dir / "other.png" if selected else None
    state = SimpleNamespace(
        project=SimpleNamespace(current_project=project),
        selection=SimpleNamespace(selected_image_path=selection),
    )
    messages: list[str] = []
    selected_reloads: list[Path] = []
    window = SimpleNamespace(
        _app_state=state,
        _require_services=lambda: SimpleNamespace(undo_manager=manager),
        statusBar=lambda: SimpleNamespace(
            showMessage=lambda message, timeout: messages.append(message)
        ),
        _handle_selected_image_path_changed=selected_reloads.append,
    )

    MainWindowController._run_history_action(window, "undo")
    assert manager.index() == 1
    assert str(annotation_path) in messages[-1]
    MainWindowController._reload_selected_annotations(window)
    assert manager.index() == 1
    assert str(annotation_path) in messages[-1]
    assert selected_reloads == ([selection] if selection is not None else [])
    annotation_path.write_text("")
    MainWindowController._run_history_action(window, "undo")
    assert manager.index() == 1
    MainWindowController._reload_selected_annotations(window)
    assert messages[-1] == ""
    assert selected_reloads == ([selection, selection] if selection is not None else [])
    assert state.selection.selected_image_path == selection
    MainWindowController._run_history_action(window, "undo")
    assert manager.index() == 0
    assert annotation_path.read_bytes() == b""


def _ensure_qapplication() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _new_controller() -> MainWindowController:
    _ensure_qapplication()
    # Other tests leave fake dataset views on the shared app_state; the media list needs a real one.
    app_state.workspace_dataset_view = WorkspaceDatasetView(
        provider=EmptyWorkspaceDatasetProvider()
    )
    return MainWindowController(app_state)


@pytest.mark.parametrize(
    "saved_model_id,saved_variant_id,resolved_model_id,resolved_variant_id",
    [
        ("sam2.1", "tiny", "sam2.1", "tiny"),
        ("sam3.0", "default", "sam3.0", "default"),
        ("sam2.1_hiera_tiny", "", "", ""),
        ("unavailable-model", "", "", ""),
        ("", "", "", ""),
    ],
)
def test_model_catalog_is_populated_on_show_without_changing_restored_state(
    monkeypatch,
    saved_model_id,
    saved_variant_id,
    resolved_model_id,
    resolved_variant_id,
) -> None:
    _ensure_qapplication()
    state = AppState()
    state.sam.sam_model_id = saved_model_id
    state.sam.sam_variant_id = saved_variant_id
    controller = MainWindowController(state)
    monkeypatch.setattr(mw_module, "ImportWizard", _FakeImportWizard)
    services = _FakeRuntimeServices()
    events = []
    services.settings_controller.save_setting = lambda key, value: events.append(
        (key, value)
    )
    services.settings_controller.wire_display_settings_bindings = lambda bound_state: (
        events.append(("bindings", bound_state.sam.sam_model_id))
    )
    try:
        controller.bind_and_wire(services)
        combo = controller.sam_dock_controller.model_combo_box
        assert combo.count() == 0
        assert state.sam.sam_model_id == saved_model_id
        assert events == [("bindings", saved_model_id)]
        controller.show()
        assert combo.currentData() == resolved_model_id
        assert (
            combo.currentData(controller.sam_dock_controller.MODEL_VARIANT_ROLE) or ""
        ) == resolved_variant_id
        assert state.sam.sam_model_id == saved_model_id
        assert events == [("bindings", saved_model_id)]
    finally:
        controller.deleteLater()


def test_file_settings_opens_modal_dialog_without_project(monkeypatch) -> None:
    _ensure_qapplication()
    state = AppState()
    controller = MainWindowController(state)
    controller._services = _FakeRuntimeServices()
    controller._wire_menu_actions()
    opened = []

    def execute(dialog):
        assert dialog.isModal()
        assert dialog.parent() is controller
        assert state.project.current_project is None
        assert not dialog.ui.mapClassesToPaletteButton.isEnabled()
        assert dialog.ui.brushSizeSpinBox.value() == state.tool.brush_size_px
        opened.append(dialog)
        return 0

    monkeypatch.setattr(mw_module.SettingsDialog, "exec", execute)
    assert controller.ui.actionSettings in controller.ui.menuFile.actions()
    controller.ui.actionSettings.trigger()

    assert len(opened) == 1
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert not isValid(opened[0])
    controller.deleteLater()


@pytest.mark.parametrize("platform", ["linux", "darwin"])
def test_about_menu_uses_platform_placement_and_opens_license_browser(
    monkeypatch, platform: str
) -> None:
    controller = _new_controller()
    controller._services = _FakeRuntimeServices()
    monkeypatch.setattr(mw_module.sys, "platform", platform)
    controller._wire_menu_actions()
    opened: list[str] = []

    monkeypatch.setattr(
        mw_module.AboutDialog,
        "exec",
        lambda _dialog: opened.append("about") or 0,
    )
    actions = controller.ui.menuHelp.actions()
    if platform == "darwin":
        assert controller.action_about in controller.ui.menubar.actions()
        assert controller.action_about not in actions
        assert actions == []
    else:
        assert controller.action_about in actions
        assert len(actions) == 1
    controller.action_about.trigger()

    assert opened == ["about"]
    controller.deleteLater()


def test_settings_map_classes_button_updates_and_saves_current_project(
    monkeypatch,
) -> None:
    _ensure_qapplication()
    state = AppState()
    controller = MainWindowController(state)
    monkeypatch.setattr(mw_module, "ImportWizard", _FakeImportWizard)
    services = _FakeRuntimeServices()
    controller.bind_and_wire(services)
    saved = []

    def save_classes(classes):
        project.classes = [dict(entry) for entry in classes]
        saved.append(project.classes)

    def save_class_colors(colors):
        save_classes(
            [dict(entry, color=colors[entry["id"]]) for entry in project.classes]
        )

    project = SimpleNamespace(
        classes=[], save_classes=save_classes, save_class_colors=save_class_colors
    )
    state.project.current_project = project
    controller.classes_dock_controller.set_classes_in_state(
        [
            {"id": 1, "name": "First", "color": "#123456"},
            {"id": 3, "name": "Third", "color": "#654321"},
        ]
    )
    saved.clear()

    def execute(dialog):
        assert dialog.ui.mapClassesToPaletteButton.isEnabled()
        dialog.ui.glasbeyCoolRadioButton.setChecked(True)
        assert state.project.class_colors == {1: "#123456", 3: "#654321"}
        dialog.ui.mapClassesToPaletteButton.click()
        assert state.project.class_colors == {
            1: palette_colors("glasbey-cool")[0],
            3: palette_colors("glasbey-cool")[2],
        }
        return 0

    monkeypatch.setattr(mw_module.SettingsDialog, "exec", execute)
    controller.show_settings_dialog()
    assert len(saved) == 1
    assert project.classes == state.project.classes
    controller.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def test_project_activation_populates_classes_without_saving(
    monkeypatch, tmp_path
) -> None:
    _ensure_qapplication()
    project = Project(tmp_path)
    project.save_classes(
        [
            {"id": 1, "name": "Custom", "color": "#abcDEF"},
            {"id": 2, "name": "Default"},
        ]
    )
    project.load_classes()
    saved_classes = [dict(entry) for entry in project.classes]

    def fail_save(classes):
        raise AssertionError("Project activation must not save classes")

    monkeypatch.setattr(project, "save_classes", fail_save)
    state = AppState()
    state.project.current_project = project
    state.project.class_visibility = {1: False}
    state.viewport.color_palette = "glasbey-cool"
    controller = MainWindowController(state)
    monkeypatch.setattr(mw_module, "ImportWizard", _FakeImportWizard)
    controller.bind_and_wire(_FakeRuntimeServices())

    controller._handle_active_project_changed(project)

    assert project.classes == saved_classes
    assert state.project.class_colors == {
        1: "#ABCDEF",
        2: palette_colors("glasbey-cool")[1],
    }
    assert state.project.class_visibility == {1: False, 2: True}
    assert [entry["name"] for entry in state.project.classes] == ["Custom", "Default"]

    controller._handle_active_project_changed(None)
    assert state.project.classes == []
    assert project.classes == saved_classes
    controller.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def test_coco_import_completion_loads_classes_without_rewriting_metadata(
    monkeypatch, tmp_path
) -> None:
    _ensure_qapplication()
    project = Project.create(tmp_path / "project")
    project.save_classes(
        [{"id": 2, "name": "car", "color": "#ABCDEF", "custom": {"keep": True}}]
    )
    index = project.get_index()
    try:
        before = index._get_connection().execute("SELECT * FROM classes").fetchall()
    finally:
        index.close()
    project.classes = []
    state = AppState()
    state.project.current_project = project
    controller = MainWindowController(state)
    monkeypatch.setattr(mw_module, "ImportWizard", _FakeImportWizard)
    controller.bind_and_wire(_FakeRuntimeServices())
    monkeypatch.setattr(
        controller.ui.mediaDockWidget.media_view_widget_controller,
        "set_project",
        lambda _project: None,
    )
    try:
        controller._handle_coco_import_payload({"classes": [{"id": 2, "name": "car"}]})

        assert state.project.classes == [{"id": 2, "name": "car", "color": "#ABCDEF"}]
        index = project.get_index()
        try:
            assert (
                index._get_connection().execute("SELECT * FROM classes").fetchall()
                == before
            )
        finally:
            index.close()
    finally:
        controller.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


@pytest.mark.parametrize("command_type", ["add", "remove"])
@pytest.mark.parametrize("collision", [False, True])
@pytest.mark.parametrize("name_collision", [False, True])
def test_successful_coco_import_preserves_classes_in_existing_history(
    monkeypatch, tmp_path, command_type, collision, name_collision
) -> None:
    _ensure_qapplication()
    project = Project.create(tmp_path / "project")
    target_id = 2 if collision else 3
    target_name = "imported" if name_collision else "temporary"
    classes = [{"id": 1, "name": "old"}]
    if command_type == "remove":
        classes.append({"id": target_id, "name": target_name})
    project.save_classes(classes)
    state = AppState()
    state.project.current_project = project
    controller = MainWindowController(state)
    monkeypatch.setattr(mw_module, "ImportWizard", _FakeImportWizard)
    services = _FakeRuntimeServices()
    services.undo_manager = UndoManager()
    controller.bind_and_wire(services)
    controller._handle_active_project_changed(project)
    monkeypatch.setattr(
        controller.ui.mediaDockWidget.media_view_widget_controller,
        "set_project",
        lambda _project: None,
    )
    class_controller = controller.classes_dock_controller._class_controller
    assert class_controller is not None
    if command_type == "add":
        command = AddClassCommand(
            state,
            {"id": target_id, "name": target_name},
            class_controller.set_classes_in_state,
        )
        services.undo_manager.push_command(command)
        services.undo_manager.undo()
    else:
        command = RemoveClassCommand(
            state, target_id, class_controller.set_classes_in_state
        )
        services.undo_manager.push_command(command)

    images = tmp_path / "images"
    images.mkdir()
    (images / "a.png").write_bytes(b"image")
    coco_path = tmp_path / "coco.json"
    coco_path.write_bytes(
        orjson.dumps(
            {
                "images": [{"id": 1, "file_name": "a.png"}],
                "categories": [
                    {
                        "id": 2,
                        "name": "imported",
                        "supercategory": "vehicle",
                        "custom": {"source": "dataset"},
                    }
                ],
                "annotations": [
                    {"image_id": 1, "category_id": 2, "bbox": [0, 0, 10, 10]}
                ],
            }
        )
    )
    worker = CocoImportWorker(project.path, coco_path, images)
    results = []
    errors = []
    worker.finished.connect(results.append)
    worker.failed.connect(errors.append)
    try:
        worker.run()
        assert not errors
        assert len(results) == 1
        controller._handle_coco_import_payload(results[0])
        assert services.undo_manager.undo_stack.index() == (
            0 if command_type == "add" else 1
        )
        if command_type == "add":
            services.undo_manager.redo()
        else:
            services.undo_manager.undo()
        history_blocked = collision or name_collision
        assert services.undo_manager.undo_stack.index() == (
            (0 if command_type == "add" else 1)
            if history_blocked
            else (1 if command_type == "add" else 0)
        )
        if not history_blocked:
            if command_type == "add":
                services.undo_manager.undo()
            else:
                services.undo_manager.redo()
        with closing(project.get_index()) as index:
            assert [(item.id, item.name) for item in index.list_classes()] == [
                (1, "old"),
                (2, "imported"),
            ]
            class_metadata = orjson.loads(
                index._get_connection()
                .execute("SELECT jsondata FROM classes WHERE id = 2")
                .fetchone()[0]
            )
            assert class_metadata["supercategory"] == "vehicle"
            assert class_metadata["custom"] == {"source": "dataset"}
            rows = (
                index._get_connection()
                .execute("SELECT class_id, count FROM media_class_counts")
                .fetchall()
            )
            assert [tuple(row) for row in rows] == [(2, 1)]
    finally:
        services.undo_manager.clear()
        services.undo_manager.undo_stack.canUndoChanged.disconnect()
        services.undo_manager.undo_stack.canRedoChanged.disconnect()
        controller.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def test_successful_coco_import_blocks_class_edits_when_refresh_fails(
    monkeypatch, tmp_path
) -> None:
    _ensure_qapplication()
    project = Project.create(tmp_path / "project")
    project.save_classes([{"id": 1, "name": "old"}])
    state = AppState()
    state.project.current_project = project
    controller = MainWindowController(state)
    monkeypatch.setattr(mw_module, "ImportWizard", _FakeImportWizard)
    services = _FakeRuntimeServices()
    services.undo_manager = UndoManager()
    controller.bind_and_wire(services)
    controller._handle_active_project_changed(project)
    monkeypatch.setattr(
        controller.ui.mediaDockWidget.media_view_widget_controller,
        "set_project",
        lambda _project: None,
    )
    class_controller = controller.classes_dock_controller._class_controller
    assert class_controller is not None
    services.undo_manager.push_command(
        AddClassCommand(
            state,
            {"id": 3, "name": "temporary"},
            class_controller.set_classes_in_state,
        )
    )
    services.undo_manager.undo()
    original_classes = [dict(item) for item in state.project.classes]
    assert len(original_classes) == 1
    assert original_classes[0]["id"] == 1
    assert original_classes[0]["name"] == "old"
    assert (
        original_classes[0]["color"] == palette_colors(state.viewport.color_palette)[0]
    )
    project.save_classes([{"id": 1, "name": "old"}, {"id": 2, "name": "imported"}])
    monkeypatch.setattr(
        project,
        "load_classes",
        lambda: (_ for _ in ()).throw(OSError("index unavailable")),
    )

    try:
        controller._handle_coco_import_payload(
            {
                "counts": {},
                "total_media": 1,
                "imported_count": 1,
                "copied_count": 1,
                "missing_count": 0,
            }
        )

        assert class_controller._class_writes_blocked
        assert services.undo_manager._class_blocked
        class_controller.on_class_name_changed(1, "stale")
        class_controller.on_class_color_changed(1, "#123456")
        services.undo_manager.redo()
        assert services.undo_manager.undo_stack.index() == 0
        assert state.project.classes == original_classes
        assert [(item["id"], item["name"]) for item in project.classes] == [
            (1, "old"),
            (2, "imported"),
        ]
        with closing(project.get_index()) as index:
            assert [(item.id, item.name) for item in index.list_classes()] == [
                (1, "old"),
                (2, "imported"),
            ]
        assert "Unable to refresh classes" in controller.statusBar().currentMessage()
        assert "Reopen the project" in controller.statusBar().currentMessage()
    finally:
        services.undo_manager.clear()
        services.undo_manager.undo_stack.canUndoChanged.disconnect()
        services.undo_manager.undo_stack.canRedoChanged.disconnect()
        controller.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


@pytest.mark.parametrize("refresh_fails", [False, True])
@pytest.mark.parametrize("collision", [False, True])
def test_failed_coco_import_refreshes_or_blocks_class_writes(
    monkeypatch, tmp_path, refresh_fails, collision
) -> None:
    _ensure_qapplication()
    project = Project.create(tmp_path / "project")
    project.save_classes([{"id": 1, "name": "old"}])
    state = AppState()
    state.project.current_project = project
    controller = MainWindowController(state)
    monkeypatch.setattr(mw_module, "ImportWizard", _FakeImportWizard)
    services = _FakeRuntimeServices()
    services.undo_manager = UndoManager()
    controller.bind_and_wire(services)
    controller._handle_active_project_changed(project)
    class_controller = controller.classes_dock_controller._class_controller
    assert class_controller is not None
    services.undo_manager.push_command(
        AddClassCommand(
            state,
            {"id": 2 if collision else 3, "name": "temporary"},
            class_controller.set_classes_in_state,
        )
    )
    services.undo_manager.undo()
    images = tmp_path / "images"
    images.mkdir()
    (images / "a.png").write_bytes(b"image")
    coco_path = tmp_path / "coco.json"
    coco_path.write_bytes(
        orjson.dumps(
            {
                "images": [{"id": 1, "file_name": "a.png"}],
                "categories": [{"id": 2, "name": "imported", "custom": "keep"}],
                "annotations": [],
            }
        )
    )

    def fail_copy(_job):
        raise OSError("copy failed")

    monkeypatch.setattr(coco_module, "_copy_coco_image", fail_copy)
    original_load = project.load_classes
    if refresh_fails:
        monkeypatch.setattr(
            project,
            "load_classes",
            lambda: (_ for _ in ()).throw(OSError("index unavailable")),
        )
    worker = CocoImportWorker(project.path, coco_path, images)
    wizard = ImportWizard(controller, services.runtime_jobs)
    wizard.cocoImportFailed.connect(controller._handle_coco_import_failure)
    worker.failed.connect(
        lambda message: wizard._on_coco_job_failed(worker, project.path, message)
    )
    try:
        worker.run()
        assert worker.published_media_paths == []
        assert services.undo_manager.undo_stack.count() == 1
        if refresh_fails:
            assert not services.undo_manager.can_redo()
            class_controller.on_class_name_changed(1, "stale")
            class_controller.on_class_color_changed(1, "#123456")
            class_controller.map_classes_to_palette()
            services.undo_manager.redo()
            assert services.undo_manager.undo_stack.index() == 0
            assert state.project.classes[0]["name"] == "old"
            monkeypatch.setattr(project, "load_classes", original_load)
            controller._handle_coco_import_failure({"project_path": project.path})
            assert services.undo_manager.can_redo() is not collision
        assert [item["name"] for item in state.project.classes] == ["old", "imported"]
        with closing(project.get_index()) as index:
            rows = (
                index._get_connection()
                .execute("SELECT id, name, json(jsondata) FROM classes ORDER BY id")
                .fetchall()
            )
        assert rows[1][1] == "imported"
        assert orjson.loads(rows[1][2])["custom"] == "keep"
        services.undo_manager.redo()
        assert [item["name"] for item in state.project.classes] == (
            ["old", "imported"] if collision else ["old", "imported", "temporary"]
        )
    finally:
        services.undo_manager.clear()
        services.undo_manager.undo_stack.canUndoChanged.disconnect()
        services.undo_manager.undo_stack.canRedoChanged.disconnect()
        controller.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def test_bbox_border_width_binds_restored_value_and_updates_rendered_boxes(
    monkeypatch,
) -> None:
    _ensure_qapplication()
    state = AppState()
    state.viewport.bbox_border_width = 3.5
    controller = MainWindowController(state)
    monkeypatch.setattr(mw_module, "ImportWizard", _FakeImportWizard)
    services = _FakeRuntimeServices()
    controller.bind_and_wire(services)
    view_controller = controller.annotation_view_controller
    pixmap = QPixmap(100, 100)
    pixmap.fill(QColor("white"))
    view_controller.set_image(pixmap)
    overlays = [
        (
            BBoxAnnotation(id=1, class_id=1, bbox=(10.0, 10.0, 20.0, 20.0)),
            (10.0, 10.0, 20.0, 20.0),
            AnnotationItemPresentation(annotation_key="id:1", color=QColor("red")),
        )
    ]
    view_controller.set_bbox_overlays(overlays)
    renderer = view_controller.annotation_view.overlay_renderer
    assert renderer._bbox_overlay_items["id:1"].pen().widthF() == 3.5
    previous_refreshes = services.overlay_refresh_calls

    state.viewport.bbox_border_width = 0.5
    assert services.overlay_refresh_calls == previous_refreshes + 1
    view_controller.set_bbox_overlays(overlays)
    assert renderer._bbox_overlay_items["id:1"].pen().widthF() == 0.5
    controller.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def test_mask_border_preference_binds_restored_value_and_live_toggle(
    monkeypatch,
) -> None:
    _ensure_qapplication()
    state = AppState()
    state.viewport.show_mask_borders = True
    state.viewport.mask_border_width = 2.0
    controller = MainWindowController(state)
    monkeypatch.setattr(mw_module, "ImportWizard", _FakeImportWizard)
    services = _FakeRuntimeServices()
    controller.bind_and_wire(services)
    view_controller = controller.annotation_view_controller
    pixmap = QPixmap(100, 100)
    pixmap.fill(QColor("white"))
    view_controller.set_image(pixmap)
    renderer = view_controller.annotation_view.overlay_renderer
    renderer._runtime_jobs = SimpleNamespace(
        submit_worker=lambda **kwargs: "mask-job", cancel_job=lambda job: None
    )
    mask = np.ones((7, 7), dtype=np.uint8)
    presentation = AnnotationItemPresentation(
        annotation_key="id:1", color=QColor(12, 34, 56, 120)
    )
    overlays = [
        (
            MaskAnnotation(
                id=1, class_id=1, segmentation=RLEMask(size=(7, 7), counts="")
            ),
            mask,
            None,
            None,
            (0.0, 0.0),
            presentation,
        )
    ]
    view_controller.set_segmentation_overlays([], overlays)
    renderer.render_mask_overlay("id:1", mask)
    item = renderer._mask_overlay_items["id:1"]["pixmap_item"]
    assert item.pixmap().toImage().pixelColor(0, 0).alpha() == 255
    assert item.pixmap().toImage().pixelColor(1, 1).alpha() == 255
    assert item.pixmap().toImage().pixelColor(2, 2).alpha() == 80
    previous_refreshes = services.overlay_refresh_calls

    state.viewport.mask_border_width = 1.0
    assert services.overlay_refresh_calls == previous_refreshes + 1
    renderer.render_mask_overlay("id:1", mask)
    assert item.pixmap().toImage().pixelColor(0, 0).alpha() == 255
    assert item.pixmap().toImage().pixelColor(1, 1).alpha() == 80

    state.viewport.show_mask_borders = False
    assert services.overlay_refresh_calls == previous_refreshes + 2
    renderer.render_mask_overlay("id:1", mask)
    assert item.pixmap().toImage().pixelColor(0, 0).alpha() == 80
    controller.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


@pytest.mark.parametrize(
    "choice,allowed,retries",
    [
        (QMessageBox.StandardButton.Cancel, False, 0),
        (QMessageBox.StandardButton.Discard, True, 0),
        (QMessageBox.StandardButton.Save, True, 1),
    ],
)
def test_close_prompt_save_discard_cancel(
    monkeypatch, choice, allowed, retries
) -> None:
    _ensure_qapplication()
    controller = MainWindowController(AppState())
    calls = []
    workflow = SimpleNamespace(has_pending_annotation_saves=True)

    def save():
        calls.append("save")
        workflow.has_pending_annotation_saves = False
        return []

    workflow.save_pending_annotation_changes = save
    controller._annotation_workflow_controller = workflow
    monkeypatch.setattr(
        controller.annotation_view_controller,
        "flush_brush_session",
        lambda: calls.append("flush"),
    )
    monkeypatch.setattr(mw_module.QMessageBox, "warning", lambda *args: choice)
    assert controller._confirm_close_with_unsaved_changes() is allowed
    assert calls.count("save") == retries
    assert calls[0] == "flush"
    controller.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def test_failed_save_blocks_close_and_keeps_pending_changes(monkeypatch) -> None:
    _ensure_qapplication()
    controller = MainWindowController(AppState())
    controller._annotation_workflow_controller = SimpleNamespace(
        has_pending_annotation_saves=True,
        save_pending_annotation_changes=lambda: ["image.png: disk full"],
    )
    monkeypatch.setattr(
        controller.annotation_view_controller, "flush_brush_session", lambda: None
    )
    monkeypatch.setattr(
        mw_module.QMessageBox, "warning", lambda *args: QMessageBox.StandardButton.Save
    )
    errors = []
    monkeypatch.setattr(
        mw_module.QMessageBox, "critical", lambda *args: errors.append(args[2])
    )
    assert not controller._confirm_close_with_unsaved_changes()
    assert controller._annotation_workflow_controller.has_pending_annotation_saves
    assert "disk full" in errors[0]
    assert controller.isEnabled()
    controller.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


@pytest.mark.parametrize("close_source", ["window", "menu", "application"])
def test_canceling_window_close_does_not_start_shutdown(
    monkeypatch, close_source
) -> None:
    _ensure_qapplication()
    controller = MainWindowController(AppState())
    services = _FakeRuntimeServices()
    calls = []
    services.runtime_jobs.cancel_all = lambda: calls.append("cancel jobs")
    services.settings_controller.save_window_settings = lambda window: calls.append(
        "save settings"
    )
    controller._services = services
    monkeypatch.setattr(
        controller, "_confirm_close_with_unsaved_changes", lambda: False
    )
    controller._wire_application_shutdown()
    controller.show()
    if close_source == "window":
        assert not controller.close()
    elif close_source == "menu":
        controller._wire_menu_actions()
        controller.ui.actionQuit.trigger()
    else:
        QCoreApplication.sendEvent(QApplication.instance(), QEvent(QEvent.Type.Quit))
        QApplication.processEvents()
    assert controller.isVisible() and controller.isEnabled()
    assert calls == []
    controller.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def test_accepted_close_waits_for_jobs_and_worker(monkeypatch, qtbot) -> None:
    _ensure_qapplication()
    controller = MainWindowController(AppState())
    services = _FakeRuntimeServices()
    active_jobs = [object()]
    calls = []
    services.runtime_jobs.active_jobs = lambda: active_jobs
    services.runtime_jobs.cancel_all = lambda: calls.append("cancel jobs")
    services.settings_controller.save_window_settings = lambda window: calls.append(
        "save settings"
    )
    services.oxen_manager.worker_running = True

    def stop_worker():
        calls.append("stop worker")
        services.oxen_manager.worker_running = False

    services.oxen_manager.stop_worker = stop_worker
    controller._services = services
    monkeypatch.setattr(controller, "_confirm_close_with_unsaved_changes", lambda: True)
    controller._wire_application_shutdown()
    controller.show()
    assert not controller.close()
    assert controller.isVisible() and not controller.isEnabled()
    assert calls == ["save settings", "cancel jobs"]
    active_jobs.clear()
    qtbot.waitUntil(lambda: not controller.isVisible())
    assert calls == ["save settings", "cancel jobs", "stop worker"]
    controller.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


@pytest.mark.parametrize("phase", ["loading", "busy"])
def test_accepted_close_waits_for_inference_process(
    monkeypatch, qtbot, tmp_path, phase
) -> None:
    import sys

    from visverity.inference.protocol import (
        FileInput,
        InferRequest,
        WorkerRuntimeSpec,
    )
    from visverity.inference.inference_model_spec import (
        ResolvedArtifact,
        ResolvedArtifactBundle,
        ResolvedModelSpec,
    )
    from visverity.inference.inference_service import InferenceService

    _ensure_qapplication()
    state = AppState()
    controller = MainWindowController(state)
    services = _FakeRuntimeServices()
    inference = InferenceService()
    services.inference_service = inference
    client = inference.create_client()
    process = inference.process_manager
    script = "\n".join(
        [
            "import json, os, sys, threading",
            "from visverity.inference.protocol import InferRequest, InferResponse, LoadModelRequest, LoadResponse, ReadyResponse, request_from_dict",
            "token=os.environ.get('VISVERITY_INFERENCE_PROCESS_TOKEN','')",
            "print(json.dumps(ReadyResponse(process_token=token).to_dict()),flush=True)",
            "for line in sys.stdin:",
            "    request=request_from_dict(json.loads(line))",
            "    if isinstance(request, LoadModelRequest):",
            f"        if {phase == 'loading'!r}: threading.Event().wait()",
            "        response=LoadResponse(request.id,request.process_token,request.inference_token)",
            "    else:",
            f"        if {phase == 'busy'!r}: threading.Event().wait()",
            "        import numpy as np",
            "        from visverity.inference.shared_inference_output import SharedInferenceOutput",
            "        outputs=[SharedInferenceOutput.from_dict(SharedInferenceOutput.write(SharedInferenceOutput(directory=request.output_directory,request_id=request.id,name=name).to_dict(),array)) for name,array in (('masks',np.empty((0,1,1),dtype=np.uint8)),('scores',np.empty((0,),dtype=np.float32)))]",
            "        response=InferResponse(request.id,request.process_token,outputs,request.inference_token)",
            "    print(json.dumps(response.to_dict()),flush=True)",
        ]
    )
    process._worker_commands["onnx"] = (sys.executable, ("-u", "-c", script))
    process._stop_timeout_ms = 50
    controller._services = services
    monkeypatch.setattr(controller, "_confirm_close_with_unsaved_changes", lambda: True)
    controller._wire_application_shutdown()
    controller.show()
    client.select_model(
        ResolvedModelSpec(
            model_id="test",
            variant_id="default",
            architecture_id="sam2",
            adapter_id="onnxruntime",
            resolved_artifacts=ResolvedArtifactBundle(
                "test",
                (ResolvedArtifact("encoder", "encoder", str(tmp_path / "encoder")),),
            ),
            runtime=WorkerRuntimeSpec(),
        )
    )
    try:
        if phase == "busy":
            qtbot.waitUntil(lambda: process.state == "ready")
            image = tmp_path / "image.png"
            image.write_bytes(b"image")
            client.predict(FileInput.from_path(image), {})
        qtbot.waitUntil(lambda: process.state == phase)
        active = process._active
        output_directory = (
            active.output_directory if isinstance(active, InferRequest) else None
        )
        assert not controller.close()
        assert controller.isVisible() and not controller.isEnabled()
        qtbot.waitUntil(lambda: not controller.isVisible())
        assert not process.worker_running
        assert not inference.shutdown_pending
        assert process._active is None
        if output_directory is not None:
            assert not Path(output_directory).exists()
    finally:
        inference.shutdown()
        controller.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def test_settings_save_failure_blocks_shutdown_and_can_be_retried(
    monkeypatch, qtbot
) -> None:
    _ensure_qapplication()
    controller = MainWindowController(AppState())
    services = _FakeRuntimeServices()
    calls = []

    def fail_save(window):
        raise OSError("settings write failed")

    services.settings_controller.save_window_settings = fail_save
    services.runtime_jobs.cancel_all = lambda: calls.append("cancel jobs")
    controller._services = services
    monkeypatch.setattr(controller, "_confirm_close_with_unsaved_changes", lambda: True)
    monkeypatch.setattr(
        mw_module.QMessageBox, "critical", lambda *args: calls.append("save error")
    )
    controller._wire_application_shutdown()
    controller.show()
    assert not controller.close()
    assert controller.isVisible() and controller.isEnabled()
    assert calls == ["save error"]
    services.settings_controller.save_window_settings = lambda window: calls.append(
        "save settings"
    )
    assert not controller.close()
    qtbot.waitUntil(lambda: not controller.isVisible())
    assert calls == ["save error", "save settings", "cancel jobs"]
    controller.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def test_successful_autosaves_do_not_prompt_on_close(monkeypatch) -> None:
    _ensure_qapplication()
    state = AppState()
    state.project.is_dirty = True
    controller = MainWindowController(state)
    controller._annotation_workflow_controller = SimpleNamespace(
        has_pending_annotation_saves=False
    )
    monkeypatch.setattr(
        controller.annotation_view_controller, "flush_brush_session", lambda: None
    )
    monkeypatch.setattr(
        mw_module.QMessageBox,
        "warning",
        lambda *args: pytest.fail("Autosaved edits must not prompt"),
    )
    assert controller._confirm_close_with_unsaved_changes()
    controller.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def test_is_unwired_by_default() -> None:
    controller = _new_controller()

    assert controller.is_wired is False


def test_bind_and_wire_marks_controller_as_wired(monkeypatch) -> None:
    controller = _new_controller()
    monkeypatch.setattr(mw_module, "ImportWizard", _FakeImportWizard)

    controller.bind_and_wire(_FakeRuntimeServices())

    assert controller.is_wired is True


def test_bind_and_wire_binds_media_list_to_app_state_workspace_dataset_view(
    monkeypatch,
) -> None:
    controller = _new_controller()
    monkeypatch.setattr(mw_module, "ImportWizard", _FakeImportWizard)
    services = _FakeRuntimeServices()

    controller.bind_and_wire(services)

    assert (
        controller.ui.mediaDockWidget.media_list_view._workspace_dataset_view
        is app_state.workspace_dataset_view
    )


def test_change_class_button_tracks_annotation_selection(monkeypatch) -> None:
    controller = _new_controller()
    monkeypatch.setattr(mw_module, "ImportWizard", _FakeImportWizard)
    app_state.selection.selected_annotation_keys = []

    controller.bind_and_wire(_FakeRuntimeServices())
    button = controller.ui.annotationsDockController.change_annotation_class_button

    assert button.isEnabled() is False

    annotations_table = controller.annotations_tableview_controller
    annotations_table.set_annotations([("annotation-1", True, "1", "Cat", "bbox", "")])
    annotations_table.selectRow(0)

    assert annotations_table.selected_annotation_keys() == ["annotation-1"]
    assert app_state.selection.selected_annotation_keys == ["annotation-1"]
    assert button.isEnabled() is True

    annotations_table.clearSelection()
    assert app_state.selection.selected_annotation_keys == []
    assert button.isEnabled() is False


def test_change_class_button_does_not_track_suppressed_restored_selection(
    monkeypatch,
) -> None:
    controller = _new_controller()
    monkeypatch.setattr(mw_module, "ImportWizard", _FakeImportWizard)
    app_state.selection.selected_annotation_keys = []
    controller.bind_and_wire(_FakeRuntimeServices())

    annotations_table = controller.annotations_tableview_controller
    button = controller.ui.annotationsDockController.change_annotation_class_button
    annotations_table.set_annotations(
        [("annotation-1", True, "1", "Cat", "bbox", "")],
        selected_annotation_keys=["annotation-1"],
    )

    assert annotations_table.selected_annotation_keys() == ["annotation-1"]
    assert app_state.selection.selected_annotation_keys == []
    assert button.isEnabled() is False

    annotations_table.clearSelection()
    assert button.isEnabled() is False


def test_bind_and_wire_is_idempotent(monkeypatch) -> None:
    controller = _new_controller()
    monkeypatch.setattr(mw_module, "ImportWizard", _FakeImportWizard)
    services = _FakeRuntimeServices()

    controller.bind_and_wire(services)
    try:
        controller.bind_and_wire(services)
    except RuntimeError as exc:
        assert "already initialized" in str(exc)
    else:
        raise AssertionError("Expected RuntimeError on second bind_and_wire call")

    assert controller.is_wired is True


def test_show_import_dialog_requires_injected_dependencies() -> None:
    controller = _new_controller()

    try:
        controller.show_import_wizard_dialog()
    except RuntimeError as exc:
        assert "Import wizard is not initialized" in str(exc)
    else:
        raise AssertionError("Expected RuntimeError before dependency injection")


def test_injected_import_wizard_runs_on_action(monkeypatch) -> None:
    controller = _new_controller()
    monkeypatch.setattr(mw_module, "ImportWizard", _FakeImportWizard)

    controller.bind_and_wire(_FakeRuntimeServices())
    controller.show_import_wizard_dialog()

    import_wizard = controller._import_wizard
    assert import_wizard is not None
    assert isinstance(import_wizard, _FakeImportWizard)
    assert import_wizard.run_calls == 1


def test_sam_preview_state_change_triggers_overlay_refresh(monkeypatch) -> None:
    controller = _new_controller()
    monkeypatch.setattr(mw_module, "ImportWizard", _FakeImportWizard)
    services = _FakeRuntimeServices()

    controller.bind_and_wire(services)

    initial_overlay_refresh_calls = services.overlay_refresh_calls
    app_state.sam.sam_current_masks = object()

    assert services.overlay_refresh_calls > initial_overlay_refresh_calls


def test_space_shortcut_toggles_selected_annotation_visibility_in_select_mode() -> None:
    controller = _new_controller()
    app_state.tool.current_tool_mode = "select"

    visibility_events: list[tuple[str, bool]] = []
    table = controller.annotations_tableview_controller
    table.annotation_table_model.annotationVisibilityChanged.connect(
        lambda annotation_key, visible: visibility_events.append(
            (annotation_key, visible)
        )
    )
    table.annotation_table_model.set_rows(
        [
            ("id:1", True, "1", "Cat", "bbox", ""),
        ]
    )
    table.apply_click_selection("id:1", Qt.KeyboardModifier.NoModifier)

    workflow = SimpleNamespace(commit_calls=0)
    workflow.commit_sam_preview_annotations = lambda: setattr(
        workflow, "commit_calls", workflow.commit_calls + 1
    )

    controller._handle_space_shortcut(workflow)

    assert visibility_events == [("id:1", False)]
    assert workflow.commit_calls == 0


def test_space_shortcut_falls_back_to_sam_commit_when_not_toggling_visibility() -> None:
    controller = _new_controller()
    app_state.tool.current_tool_mode = "sam"

    table = controller.annotations_tableview_controller
    table.annotation_table_model.set_rows(
        [
            ("id:1", True, "1", "Cat", "bbox", ""),
        ]
    )

    workflow = SimpleNamespace(commit_calls=0)
    workflow.commit_sam_preview_annotations = lambda: setattr(
        workflow, "commit_calls", workflow.commit_calls + 1
    )

    controller._handle_space_shortcut(workflow)

    assert workflow.commit_calls == 1


@pytest.fixture
def sam_escape_window(qtbot):
    state = AppState()
    state.workspace_dataset_view = WorkspaceDatasetView(
        provider=EmptyWorkspaceDatasetProvider()
    )
    state.sam.sam_model_id = "sam3.0"
    state.sam.sam_variant_id = "default"
    window = MainWindowController(state)
    qtbot.addWidget(window)
    window.sam_dock_controller.bind_and_wire(state.sam)
    manager = SAMManager(state, window)
    window.annotation_view_controller.request_reset_sam_preview.connect(
        manager.reset_pending_preview
    )
    window.annotation_view_controller.set_tool_mode("sam")
    escape_filter = mw_module._SamEscapeFilter(window)
    QApplication.instance().installEventFilter(escape_filter)
    window.show()
    window.activateWindow()
    qtbot.waitUntil(window.isActiveWindow)
    yield window, state, manager
    QApplication.instance().removeEventFilter(escape_filter)
    manager.shutdown()


@pytest.mark.parametrize("focus_target", ["view", "dock", "floating_dock", "prompt"])
def test_sam_escape_resets_pending_work_from_window_and_dock(
    sam_escape_window, qtbot, monkeypatch, focus_target
) -> None:
    window, state, manager = sam_escape_window
    state.sam.sam_prompt = "old prompt"
    state.sam.sam_point_prompts = [(10.0, 20.0, "pos")]
    manager._process_request_id = 17
    canceled = []
    monkeypatch.setattr(manager._inference_client, "cancel", canceled.append)
    prompt = window.sam_dock_controller.prompt_text_edit
    prompt.setText("uncommitted prompt")
    if focus_target == "floating_dock":
        window.sam_dock_controller.setFloating(True)
        window.sam_dock_controller.show()
        window.sam_dock_controller.activateWindow()
    target = {
        "view": window.ui.annotationView,
        "dock": window.sam_dock_controller.box_mode_button,
        "floating_dock": window.sam_dock_controller.box_mode_button,
        "prompt": prompt,
    }[focus_target]
    target.setFocus()
    qtbot.waitUntil(lambda: QApplication.focusWidget() is target)
    qtbot.keyClick(target, Qt.Key.Key_Escape)
    assert state.sam.sam_prompt == ""
    assert state.sam.sam_point_prompts == []
    assert manager._process_request_id is None
    assert canceled == [17]
    assert prompt.text() == ""


def test_sam_escape_cancels_in_progress_box_drag_from_dock(
    sam_escape_window, qtbot
) -> None:
    window, _state, _manager = sam_escape_window
    handler = window.annotation_view_controller._mode_handlers["sam"]
    handler._start_box_drag(window.ui.annotationView, QPointF(1, 1))
    assert handler._box_drag_active
    target = window.sam_dock_controller.box_mode_button
    target.setFocus()
    qtbot.waitUntil(lambda: QApplication.focusWidget() is target)
    qtbot.keyClick(target, Qt.Key.Key_Escape)
    assert not handler._box_drag_active
    assert handler._box_preview_item is None


def test_sam_escape_clears_uncommitted_prompt_without_submitting(
    sam_escape_window, qtbot
) -> None:
    window, state, _manager = sam_escape_window
    prompt = window.sam_dock_controller.prompt_text_edit
    prompt.setFocus()
    qtbot.waitUntil(lambda: QApplication.focusWidget() is prompt)
    qtbot.keyClicks(prompt, "unsubmitted")
    qtbot.keyClick(prompt, Qt.Key.Key_Escape)
    assert prompt.text() == ""
    assert state.sam.sam_prompt == ""


def test_sam_escape_does_not_override_other_text_editor_or_tool(
    sam_escape_window, qtbot
) -> None:
    window, _state, _manager = sam_escape_window
    events = []
    window.annotation_view_controller.request_reset_sam_preview.connect(
        lambda: events.append("reset")
    )
    editor = QLineEdit(window)
    editor.show()
    editor.setFocus()
    qtbot.waitUntil(lambda: QApplication.focusWidget() is editor)
    qtbot.keyClick(editor, Qt.Key.Key_Escape)
    assert events == []

    window.annotation_view_controller.set_tool_mode("polygon")
    view = window.ui.annotationView
    polygon = window.annotation_view_controller._mode_handlers["polygon"]
    polygon._add_point(view, QPointF(1, 1))
    view.setFocus()
    qtbot.waitUntil(lambda: QApplication.focusWidget() is view)
    qtbot.keyClick(view, Qt.Key.Key_Escape)
    assert events == []
    assert polygon._draw_points == []


@pytest.mark.parametrize("popup_type", ["dialog", "nonmodal_dialog", "menu"])
def test_sam_escape_leaves_dialogs_and_menus_in_control(
    sam_escape_window, qtbot, popup_type
) -> None:
    window, _state, _manager = sam_escape_window
    events = []
    window.annotation_view_controller.request_reset_sam_preview.connect(
        lambda: events.append("reset")
    )
    if popup_type in ("dialog", "nonmodal_dialog"):
        popup = QDialog(window)
        popup.setModal(popup_type == "dialog")
        popup.show()
        popup.activateWindow()
        if popup_type == "dialog":
            qtbot.waitUntil(lambda: QApplication.activeModalWidget() is popup)
        else:
            popup.setFocus()
            qtbot.waitUntil(lambda: QApplication.focusWidget() is popup)
    else:
        popup = QMenu(window)
        popup.addAction("Item")
        popup.popup(window.mapToGlobal(window.rect().center()))
        qtbot.waitUntil(lambda: QApplication.activePopupWidget() is popup)
    qtbot.keyClick(popup, Qt.Key.Key_Escape)
    qtbot.waitUntil(lambda: not popup.isVisible())
    assert events == []


def test_on_delete_selected_image_pushes_undoable_command_and_refreshes(
    monkeypatch,
) -> None:
    controller = _new_controller()
    monkeypatch.setattr(mw_module, "ImportWizard", _FakeImportWizard)
    services = _FakeRuntimeServices()
    controller.bind_and_wire(services)

    project = object()
    app_state.project.current_project = project
    app_state.selection.selected_annotation_keys = ["ann-1"]
    app_state.project.selected_image_annotations = [{"id": 1}]

    remove_calls: list[str] = []
    controller.ui.mediaDockWidget.media_list_view.remove_image_path = lambda value: (
        remove_calls.append(value) or True
    )

    captured: dict[str, object] = {}

    class _FakeDeleteProjectImageCommand:
        def __init__(
            self, *, project: object, image_path: str, on_after_apply: object
        ) -> None:
            captured["project"] = project
            captured["image_path"] = image_path
            captured["on_after_apply"] = on_after_apply

    pushed_commands: list[object] = []

    def _push_command(command: object) -> None:
        pushed_commands.append(command)
        callback = captured.get("on_after_apply")
        if callable(callback):
            callback("redo")

    services.undo_manager.push_command = _push_command
    monkeypatch.setattr(
        mw_module, "DeleteProjectImageCommand", _FakeDeleteProjectImageCommand
    )

    baseline_refresh_calls = services.refresh_calls
    controller.on_deleteSelectedImage("/tmp/frame-1.png")

    assert captured["project"] is project
    assert captured["image_path"] == "/tmp/frame-1.png"
    assert len(pushed_commands) == 1
    assert app_state.selection.selected_annotation_keys == []
    assert app_state.project.selected_image_annotations == []
    assert remove_calls == ["/tmp/frame-1.png"]
    assert services.refresh_calls == baseline_refresh_calls


@pytest.mark.parametrize("failure_phase", ["constructor", "redo"])
def test_delete_image_failure_reports_path_without_changing_selection(
    monkeypatch, failure_phase: str
) -> None:
    app_state.project.current_project = None
    controller = _new_controller()
    monkeypatch.setattr(mw_module, "ImportWizard", _FakeImportWizard)
    services = _FakeRuntimeServices()
    controller.bind_and_wire(services)
    app_state.project.current_project = object()
    app_state.project.selected_image_annotations = [{"id": 1}]
    app_state.selection.selected_annotation_keys = ["ann-1"]
    path = "/project/media/frame.png"
    annotation_path = "/project/annotations/frame.png.jsonl"

    def fail() -> None:
        raise ValueError(f"Unable to load annotations: {annotation_path}")

    class _DeleteCommand:
        def __init__(self, **kwargs: object) -> None:
            if failure_phase == "constructor":
                fail()

    def push(command: object) -> None:
        if failure_phase == "redo":
            fail()

    monkeypatch.setattr(mw_module, "DeleteProjectImageCommand", _DeleteCommand)
    services.undo_manager.push_command = push
    controller.on_deleteSelectedImage(path)
    message = controller.statusBar().currentMessage()
    assert path in message and annotation_path in message
    assert app_state.project.selected_image_annotations == [{"id": 1}]
    assert app_state.selection.selected_annotation_keys == ["ann-1"]
