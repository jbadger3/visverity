from __future__ import annotations

from pathlib import Path
from time import perf_counter, process_time
from types import SimpleNamespace
from typing import Callable
from uuid import uuid4

import numpy as np
import pytest
import qdarktheme
from PySide6.QtCore import QCoreApplication, QEvent, QPointF, Qt, QTimer, SIGNAL
from PySide6.QtGui import QAction, QColor, QPixmap, QStandardItem, QUndoCommand
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDialog,
    QDockWidget,
    QLineEdit,
    QMenu,
    QPushButton,
    QStyle,
    QStyleOptionToolButton,
    QToolButton,
)
from shiboken6 import isValid
from pytestqt.exceptions import TimeoutError as QtTimeoutError

from visverity.annotation.shared.class_colors import palette_colors
from visverity.annotation.types import BBoxAnnotation, MaskAnnotation, RLEMask
from visverity.dataset.empty_workspace_dataset_provider import (
    EmptyWorkspaceDatasetProvider,
)
from visverity.dataset.project_workspace_dataset_provider import (
    ProjectWorkspaceDatasetProvider,
)
from visverity.dataset.project_workspace_dataset_writer import (
    ProjectWorkspaceDatasetWriter,
)
from visverity.dataset.workspace_dataset_view import WorkspaceDatasetView
from visverity.projects.project import Project, ProjectAccessMode
from visverity.projects.project_controller import ProjectController
from visverity.resources.toolbar_icons import apply_toolbar_icons
from visverity.projects import media_roots
from visverity.services.runtime_jobs import RuntimeJobsService
from visverity.services.undo.undo_manager import UndoManager
from visverity.state.app_state import AppState, app_state
from visverity.sam.sam_manager import SAMManager
from visverity.inference.inference_service import InferenceService
import visverity.ui.main_window.main_window_controller as mw_module
from visverity.ui.main_window.main_window_controller import MainWindowController
from visverity.ui.main_window.annotation_view.annotation_item_presentation import (
    AnnotationItemPresentation,
)
from visverity.ui.main_window.view_controllers import (
    classes_tableview_controller as class_table_module,
)
from visverity.ui.main_window.view_controllers.classes_tableview_controller import (
    ClassesTableViewController,
)
from visverity.ui.main_window.view_controllers.media_listview_controller import (
    IMAGE_PATH_ROLE,
    MEDIA_ID_ROLE,
)


class _FakeSignal:
    def __init__(self) -> None:
        self._callbacks: list[Callable[..., object]] = []

    def connect(self, callback: Callable[..., object]) -> None:
        self._callbacks.append(callback)

    def emit(self, *args: object) -> None:
        for callback in self._callbacks:
            callback(*args)


class _FakeImportWizard:
    def __init__(self, *, window: object, runtime_jobs: object) -> None:
        del window, runtime_jobs
        self.importCompleted = _FakeSignal()
        self.importFailed = _FakeSignal()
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

        self.runtime_jobs = RuntimeJobsService()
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
            projectSaveRequested=_FakeSignal(),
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
            is_loading=lambda: False,
            clear_prompts=lambda: None,
            reset_pending_preview=lambda: False,
            begin_shutdown=lambda: None,
            shutdown=lambda: None,
        )
        self.inference_service = SimpleNamespace(
            activityChanged=_FakeSignal(),
            activityDescriptionChanged=_FakeSignal(),
            activity_description="",
            running_inference=False,
            active_work=False,
            begin_shutdown=lambda: None,
            shutdown_pending=False,
            shutdown=lambda: None,
        )
        self.runtime = SimpleNamespace(sam_controller=None)
        self.show_all_annotations = _show_all_annotations
        self.hide_all_annotations = _hide_all_annotations
        self.undo_manager = SimpleNamespace(
            push_command=lambda *_args, **_kwargs: None,
            undo=lambda **_kwargs: None,
            redo=lambda **_kwargs: None,
            undo_stack=SimpleNamespace(
                canUndoChanged=_FakeSignal(),
                canRedoChanged=_FakeSignal(),
                indexChanged=_FakeSignal(),
                canUndo=lambda: False,
                canRedo=lambda: False,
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


def test_selecting_duplicate_source_uses_selected_media_id(
    tmp_path, monkeypatch, qtbot
) -> None:
    from visverity.dataset.project_workspace_dataset_writer import (
        ProjectWorkspaceDatasetWriter,
    )

    monkeypatch.setattr(media_roots, "get_app_data_dir", lambda: tmp_path / "settings")
    monkeypatch.setattr(mw_module, "ImportWizard", _FakeImportWizard)
    project = Project.create(tmp_path / "project")
    root = tmp_path / "source"
    (root / "images").mkdir(parents=True)
    image = QPixmap(5, 5)
    image.fill(Qt.GlobalColor.red)
    assert image.save(str(root / "images" / "same.png"))
    index = project.get_index()
    try:
        index.upsert_class(class_id=1, name="object", color="#ff0000")
        records = []
        for _ in range(2):
            import_id = uuid4()
            record = index.insert_imported_media(
                import_id=import_id,
                logical_path="images/same.png",
                is_linked=True,
                source_relative_path="images/same.png",
            )
            records.append(record)
            media_roots.MediaRoots(project.uuid).set(import_id, root)
    finally:
        index.close()
    writer = ProjectWorkspaceDatasetWriter(project=project)
    for record, coordinate in zip(records, (1, 2)):
        assert writer.replace_annotations(
            media_id=record.id,
            annotations=[BBoxAnnotation(id=1, class_id=1, bbox=(coordinate, 0, 1, 1))],
            reason="setup",
        ).ok

    state = AppState()
    state.project.current_project = project
    state.workspace_dataset_view = WorkspaceDatasetView(
        provider=ProjectWorkspaceDatasetProvider(project=project)
    )
    window = MainWindowController(state)
    qtbot.addWidget(window)
    services = _FakeRuntimeServices()
    commands = []
    services.undo_manager.push_command = commands.append
    window.bind_and_wire(services)
    browser = window.ui.mediaDockWidget.media_list_view
    browser.set_project(project)
    qtbot.waitUntil(
        lambda: state.workspace_dataset_view.selected_media_id == records[0].id
    )

    browser.setCurrentIndex(browser.model().index(1, 0))

    qtbot.waitUntil(
        lambda: state.workspace_dataset_view.selected_media_id == records[1].id
    )
    assert state.project.selected_image_info.id == records[1].id
    assert state.project.selected_image_annotations[0].bbox == (2, 0, 1, 1)

    qtbot.keyClick(browser, Qt.Key.Key_Delete)
    assert len(commands) == 1
    commands[0].redo()
    index = project.get_index()
    try:
        assert index.get_media(records[0].id) is not None
        assert index.get_media(records[1].id) is None
    finally:
        index.close()
    assert project.annotation_path_for_media(records[0]).exists()
    assert project.annotation_path_for_media(records[1]).exists()
    commands[0].undo()
    assert project.annotation_path_for_media(records[1]).exists()


def test_missing_images_show_placeholder_and_browser_warning(
    tmp_path, monkeypatch, qtbot
) -> None:
    monkeypatch.setattr(media_roots, "get_app_data_dir", lambda: tmp_path / "settings")
    monkeypatch.setattr(mw_module, "ImportWizard", _FakeImportWizard)
    project = Project.create(tmp_path / "project")
    linked_id = uuid4()
    index = project.get_index()
    try:
        missing = index.insert_imported_media(
            import_id=uuid4(), logical_path="images/missing.png", is_linked=False
        )
        index.insert_imported_media(
            import_id=uuid4(), logical_path="train/unmapped.png", is_linked=True
        )
        index.insert_imported_media(
            import_id=linked_id, logical_path="train/missing.png", is_linked=True
        )
        valid = index.insert_imported_media(
            import_id=uuid4(), logical_path="images/valid.png", is_linked=False
        )
        broken = index.insert_imported_media(
            import_id=uuid4(), logical_path="images/broken.png", is_linked=False
        )
    finally:
        index.close()
    media_roots.MediaRoots(project.uuid).set(linked_id, tmp_path / "linked")
    valid_path = project.resolve_media_path(valid)
    valid_path.parent.mkdir(parents=True)
    image = QPixmap(5, 5)
    image.fill(Qt.GlobalColor.red)
    assert image.save(str(valid_path))
    broken_path = project.resolve_media_path(broken)
    broken_path.parent.mkdir(parents=True)
    broken_path.write_bytes(b"not an image")

    state = AppState()
    state.project.current_project = project
    state.workspace_dataset_view = WorkspaceDatasetView(
        provider=ProjectWorkspaceDatasetProvider(project=project)
    )
    window = MainWindowController(state)
    qtbot.addWidget(window)
    window.bind_and_wire(_FakeRuntimeServices())
    window.resize(800, 600)
    window.show()
    browser = window.ui.mediaDockWidget.media_list_view
    browser.set_project(project)
    canvas = window.ui.annotationView
    qtbot.waitUntil(lambda: canvas._unavailable_panel.isVisible())
    assert canvas._unavailable_message.text() == (
        "Unable to load image! ⚠️\n"
        f"The file is missing.\n{project.resolve_media_path(missing)}"
    )
    assert browser.model().index(0, 0).data().endswith("⚠️")
    assert browser.model().index(1, 0).data().endswith("⚠️")
    assert "file is missing" in browser.model().index(0, 0).data(
        Qt.ItemDataRole.ToolTipRole
    )

    browser.setCurrentIndex(browser.model().index(1, 0))
    qtbot.waitUntil(lambda: "not mapped" in canvas._unavailable_message.text())
    assert "relink" in canvas._unavailable_message.text()
    assert state.selection.selected_image_path is None

    browser.setCurrentIndex(browser.model().index(2, 0))
    qtbot.waitUntil(lambda: "file is missing" in canvas._unavailable_message.text())
    assert "relink" in canvas._unavailable_message.text()
    assert browser.model().index(2, 0).data().endswith("⚠️")

    browser.setCurrentIndex(browser.model().index(3, 0))
    qtbot.waitUntil(lambda: not canvas._unavailable_panel.isVisible())
    assert canvas._pixmap_item is not None
    assert browser.model().index(0, 0).data().endswith("⚠️")
    assert browser.model().index(2, 0).data().endswith("⚠️")
    assert not browser.model().index(3, 0).data().endswith("⚠️")

    browser.setCurrentIndex(browser.model().index(4, 0))
    qtbot.waitUntil(lambda: "cannot be opened" in canvas._unavailable_message.text())
    assert canvas._unavailable_message.text() == (
        f"Unable to load image! ⚠️\nThe file cannot be opened.\n{broken_path}"
    )
    assert "cannot be opened" in browser.model().index(4, 0).data(
        Qt.ItemDataRole.ToolTipRole
    )

    missing_path = project.resolve_media_path(missing)
    missing_path.parent.mkdir(parents=True)
    assert image.save(str(missing_path))
    browser.setCurrentIndex(browser.model().index(0, 0))
    qtbot.waitUntil(lambda: not browser.model().index(0, 0).data().endswith("⚠️"))
    assert canvas._pixmap_item is not None


def test_clearing_unmapped_selection_clears_placeholder(tmp_path, monkeypatch, qtbot):
    monkeypatch.setattr(media_roots, "get_app_data_dir", lambda: tmp_path / "settings")
    monkeypatch.setattr(mw_module, "ImportWizard", _FakeImportWizard)
    project = Project.create(tmp_path / "project")
    index = project.get_index()
    try:
        index.insert_imported_media(
            import_id=uuid4(), logical_path="train/unmapped.png", is_linked=True
        )
    finally:
        index.close()
    state = AppState()
    state.project.current_project = project
    state.workspace_dataset_view = WorkspaceDatasetView(
        provider=ProjectWorkspaceDatasetProvider(project=project)
    )
    window = MainWindowController(state)
    qtbot.addWidget(window)
    window.bind_and_wire(_FakeRuntimeServices())
    window.show()
    browser = window.ui.mediaDockWidget.media_list_view
    browser.set_project(project)
    canvas = window.ui.annotationView
    qtbot.waitUntil(lambda: canvas._unavailable_panel.isVisible())
    browser.clear()
    qtbot.waitUntil(lambda: not canvas._unavailable_panel.isVisible())


def test_inference_indicator_combines_worker_and_sam_loading(
    monkeypatch, qtbot
) -> None:
    state = AppState()
    controller = MainWindowController(state)
    qtbot.addWidget(controller)
    services = _FakeRuntimeServices()
    service = InferenceService()
    sam = SAMManager(state, controller, inference_service=service)
    services.inference_service = service
    services.sam_manager = sam
    monkeypatch.setattr(mw_module, "ImportWizard", _FakeImportWizard)
    controller.bind_and_wire(services)
    controller.resize(800, 600)
    controller.show()
    qtbot.waitExposed(controller)
    spinner = controller._inference_spinner
    try:
        assert spinner.isHidden()
        sam._set_loading(True)
        assert spinner.isVisible()
        assert spinner._timer.isActive()
        service.process_manager._set_state("loading")
        sam._select_no_model(stop_process=False)
        assert spinner.isVisible()
        controller.statusBar().showMessage("Working")
        assert spinner.isVisible()
        assert controller._status_message.text() == "Working"
        assert spinner.mapTo(controller.statusBar(), spinner.rect().topLeft()).x() < 30
        service.process_manager._set_state("ready")
        assert spinner.isHidden()
        assert not spinner._timer.isActive()
    finally:
        sam.shutdown()
        service.shutdown()


def test_relink_loads_the_image_and_retained_annotations(
    tmp_path, monkeypatch, qtbot
) -> None:
    from uuid import uuid4

    from PySide6.QtWidgets import QMessageBox

    from visverity.dataset.project_workspace_dataset_provider import (
        ProjectWorkspaceDatasetProvider,
    )
    from visverity.dataset.project_workspace_dataset_writer import (
        ProjectWorkspaceDatasetWriter,
    )
    from visverity.projects import media_roots

    monkeypatch.setattr(media_roots, "get_app_data_dir", lambda: tmp_path / "settings")
    monkeypatch.setattr(mw_module, "ImportWizard", _FakeImportWizard)
    project = Project.create(tmp_path / "project")
    index = project.get_index()
    try:
        index.upsert_class(class_id=1, name="dog", color="#ff0000")
        record = index.insert_imported_media(
            import_id=uuid4(), logical_path="train/dog.png", is_linked=True
        )
    finally:
        index.close()
    annotation = BBoxAnnotation(id=1, class_id=1, bbox=(0, 0, 3, 3))
    assert (
        ProjectWorkspaceDatasetWriter(project=project)
        .replace_annotations(
            media_id=record.id, annotations=[annotation], reason="setup"
        )
        .ok
    )
    root = tmp_path / "source"
    (root / "train").mkdir(parents=True)
    pixmap = QPixmap(10, 10)
    pixmap.fill(QColor("white"))
    assert pixmap.save(str(root / "train/dog.png"))

    state = AppState()
    state.project.current_project = project
    state.workspace_dataset_view = WorkspaceDatasetView(
        provider=ProjectWorkspaceDatasetProvider(project=project)
    )
    window = MainWindowController(state)
    qtbot.addWidget(window)
    services = _FakeRuntimeServices()
    services.undo_manager.clear = lambda: None
    window.bind_and_wire(services)
    window.ui.mediaDockWidget.media_view_widget_controller.set_project(project)
    qtbot.waitUntil(lambda: not window.ui.mediaDockWidget.media_list_view._is_loading)
    monkeypatch.setattr(
        mw_module.QFileDialog, "getExistingDirectory", lambda *args: str(root / "train")
    )
    monkeypatch.setattr(
        mw_module.QMessageBox,
        "question",
        lambda *args: QMessageBox.StandardButton.Yes,
    )

    window._relink_media_source(record.id)

    qtbot.waitUntil(
        lambda: (
            state.project.selected_image_info is not None
            and state.project.selected_image_info.id == record.id
        ),
        timeout=3000,
    )
    assert state.selection.selected_image_path == root / "train/dog.png"
    assert state.project.selected_image_annotations == [annotation]
    assert not window.ui.annotationView._pixmap_item.pixmap().isNull()


def test_inference_activity_text_shares_status_bar_with_messages(
    monkeypatch, qtbot
) -> None:
    controller = MainWindowController(AppState())
    qtbot.addWidget(controller)
    services = _FakeRuntimeServices()
    monkeypatch.setattr(mw_module, "ImportWizard", _FakeImportWizard)
    controller.bind_and_wire(services)
    controller.resize(800, 600)
    controller.show()
    qtbot.waitExposed(controller)
    service = services.inference_service
    service.active_work = True
    service.running_inference = True
    service.activity_description = "Running SAM3 inference..."
    service.activityChanged.emit(True)
    controller.statusBar().showMessage("Another message")
    assert controller._inference_spinner.isVisible()
    assert controller._inference_activity.isVisible()
    assert controller._inference_activity.text() == "Running SAM3 inference..."
    assert controller._status_message.text() == "Another message"
    assert controller._inference_spinner.toolTip() == "Running SAM3 inference..."
    controller._set_media_loading(True, "Filtering media...")
    assert controller._media_activity.text() == "Filtering media..."
    assert controller._inference_spinner.isVisible()
    controller._set_media_loading(False, "")
    assert controller._inference_spinner.isVisible()

    service.activity_description = "Loading another model..."
    service.running_inference = False
    service.activityDescriptionChanged.emit()
    assert controller._inference_activity.text() == "Loading another model..."
    service.active_work = False
    service.activity_description = ""
    controller._set_media_loading(True, "Loading media...")
    service.activityChanged.emit(False)
    assert controller._inference_spinner.isVisible()
    controller._set_media_loading(False, "")
    assert not controller._inference_spinner.isVisible()
    assert controller._inference_activity.isHidden()
    assert controller._status_message.text() == "Another message"


@pytest.mark.parametrize("active_before_wiring", [False, True])
def test_project_operation_state_controls_window_and_dataset(
    monkeypatch, active_before_wiring
) -> None:
    _ensure_qapplication()
    state = AppState()
    transitions = []
    state.project.operationActiveChanged.connect(transitions.append)
    state.project.operation_active = active_before_wiring
    controller = MainWindowController(state)
    services = _FakeRuntimeServices()
    monitor_calls = []
    services.working_tree_monitor.hold = lambda: monitor_calls.append("hold")
    services.working_tree_monitor.release = lambda: monitor_calls.append("release")
    monkeypatch.setattr(mw_module, "ImportWizard", _FakeImportWizard)
    controller.bind_and_wire(services)

    state.project.operation_active = True
    state.project.operation_active = True
    assert controller.project_operation_active
    assert state.workspace_dataset_view.suspended
    assert not controller.menuBar().isEnabled()
    assert monitor_calls == ["hold"]

    state.project.operation_active = False
    state.project.operation_active = False
    assert not controller.project_operation_active
    assert not state.workspace_dataset_view.suspended
    assert controller.menuBar().isEnabled()
    assert monitor_calls == ["hold", "release"]
    assert transitions == [True, False]
    controller.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def test_oxen_action_updates_shared_project_operation_state(monkeypatch) -> None:
    _ensure_qapplication()
    state = AppState()
    controller = MainWindowController(state)
    services = _FakeRuntimeServices()
    services.oxen_manager.repository_ready = True
    services.oxen_manager.busy = False
    requests = []
    services.oxen_manager.request = lambda action, data, **callbacks: requests.append(
        (action, data, callbacks)
    )
    monkeypatch.setattr(mw_module, "ImportWizard", _FakeImportWizard)
    controller.bind_and_wire(services)
    oxen = controller.ui.mediaDockWidget.oxen_controller
    monkeypatch.setattr(oxen, "_refresh_snapshot", lambda: None)

    oxen._run_manager_action("delete_branch", {"name": "feature"})
    assert state.project.operation_active
    assert state.workspace_dataset_view.suspended
    assert requests[0][:2] == ("delete_branch", {"name": "feature"})
    requests[0][2]["on_finished"]({})
    assert not state.project.operation_active
    assert not state.workspace_dataset_view.suspended
    controller.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


@pytest.mark.parametrize("wire_twice", [False, True])
def test_checkout_prepares_then_reloads_after_oxen_completion(
    monkeypatch, tmp_path, wire_twice
) -> None:
    _ensure_qapplication()
    state = AppState()
    project = Project.create(tmp_path / "project")
    state.project.current_project = project
    controller = MainWindowController(state)
    services = _FakeRuntimeServices()
    services.oxen_manager.repository_ready = True
    monkeypatch.setattr(mw_module, "ImportWizard", _FakeImportWizard)
    controller.bind_and_wire(services)
    if wire_twice:
        controller._wire_connections_with_runtime_dependencies()
    oxen = controller.ui.mediaDockWidget.oxen_controller
    calls = []
    monkeypatch.setattr(
        controller.annotation_view_controller,
        "flush_brush_session",
        lambda: calls.append("flush"),
    )
    monkeypatch.setattr(
        oxen,
        "_submit_checkout",
        lambda *args, **kwargs: calls.append(
            ("submit", args, state.workspace_dataset_view.suspended)
        ),
    )
    monkeypatch.setattr(
        controller,
        "_reload_after_branch_change",
        lambda: calls.append(("reload", state.workspace_dataset_view.suspended)),
    )
    monkeypatch.setattr(
        oxen, "_request_refresh", lambda **kwargs: calls.append(("refresh", kwargs))
    )

    oxen.checkoutRequested.emit("main", False)
    assert state.project.operation_active
    assert calls == [
        "flush",
        ("submit", (project, "main", False, 1), True),
    ]

    oxen._checkout_finished(project, 0)
    oxen.checkoutCompleted.emit(object(), 1)
    assert state.project.operation_active
    assert len(calls) == 2
    oxen._checkout_finished(project, 1)
    assert not state.project.operation_active
    assert calls[-2:] == [
        ("reload", False),
        ("refresh", {"include_history": True}),
    ]
    state.project.operation_active = True
    oxen.operationActiveRequested.emit(project, 1, False)
    oxen.checkoutCompleted.emit(project, 1)
    assert state.project.operation_active
    assert len(calls) == 4
    state.project.operation_active = False
    controller.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def test_failed_view_reload_can_request_revision_rebuild(monkeypatch, tmp_path) -> None:
    _ensure_qapplication()
    state = AppState()
    project = Project.create(tmp_path / "project")
    state.project.current_project = project
    controller = MainWindowController(state)
    services = _FakeRuntimeServices()
    services.oxen_manager.repository_ready = True
    monkeypatch.setattr(mw_module, "ImportWizard", _FakeImportWizard)
    controller.bind_and_wire(services)
    oxen = controller.ui.mediaDockWidget.oxen_controller
    submitted = []
    monkeypatch.setattr(
        controller.annotation_view_controller, "flush_brush_session", lambda: None
    )
    monkeypatch.setattr(
        oxen, "_submit_checkout", lambda *args, **kwargs: submitted.append(args)
    )
    monkeypatch.setattr(oxen, "_request_refresh", lambda **kwargs: None)

    def fail_reload():
        raise OSError("reload failed")

    def choose_retry(dialog):
        next(
            button for button in dialog.buttons() if button.text() == "Retry Rebuild"
        ).click()
        return dialog.result()

    monkeypatch.setattr(controller, "_reload_after_branch_change", fail_reload)
    monkeypatch.setattr(mw_module.QMessageBox, "exec", choose_retry)
    oxen.checkoutRequested.emit("main", False)
    oxen._checkout_finished(project, 1)

    assert project.access_mode is ProjectAccessMode.BLOCKED
    assert state.project.operation_active
    assert submitted == [
        (project, "main", False, 1),
        (project, None, False, 1),
    ]
    state.project.operation_active = False
    controller.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def test_commit_prepares_and_unlocks_via_oxen_controller(monkeypatch, tmp_path) -> None:
    _ensure_qapplication()
    state = AppState()
    project = Project.create(tmp_path / "project")
    state.project.current_project = project
    controller = MainWindowController(state)
    services = _FakeRuntimeServices()
    services.oxen_manager.repository_ready = True
    monkeypatch.setattr(mw_module, "ImportWizard", _FakeImportWizard)
    controller.bind_and_wire(services)
    oxen = controller.ui.mediaDockWidget.oxen_controller
    calls = []
    monkeypatch.setattr(
        controller.annotation_view_controller,
        "flush_brush_session",
        lambda: calls.append("flush"),
    )
    monkeypatch.setattr(
        oxen,
        "_submit_commit",
        lambda *args: calls.append(
            ("submit", args, state.workspace_dataset_view.suspended)
        ),
    )

    oxen.commitRequested.emit("save")
    assert state.project.operation_active
    assert calls == ["flush", ("submit", (project, 1, "save"), True)]
    oxen._commit_finished(project, 0, {"message": "old"})
    assert state.project.operation_active
    oxen._commit_finished(project, 1, {"message": "save"})
    assert not state.project.operation_active
    assert controller.statusBar().currentMessage() == "Committed: save"
    controller.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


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


def test_open_toolbar_dropdown_reuses_recent_projects_menu(
    tmp_path: Path, qtbot, monkeypatch: pytest.MonkeyPatch
) -> None:
    controller = _new_controller()
    qtbot.addWidget(controller)
    services = _FakeRuntimeServices()
    recent_paths = [tmp_path / "first", tmp_path / "second"]
    services.recent_projects = SimpleNamespace(
        get_recent_projects=lambda: list(recent_paths),
        clear=recent_paths.clear,
    )
    services.project_controller = ProjectController(services)
    opened_dialogs = []
    opened_paths = []
    monkeypatch.setattr(
        services.project_controller,
        "open_project",
        lambda: opened_dialogs.append(True),
    )
    monkeypatch.setattr(
        services.project_controller, "open_project_path", opened_paths.append
    )
    controller._services = services
    controller._wire_menu_actions()

    button = controller.toolbar_controller.widgetForAction(controller.ui.actionOpen)
    assert isinstance(button, QToolButton)
    assert button.popupMode() == QToolButton.ToolButtonPopupMode.MenuButtonPopup
    menu = button.menu()
    assert menu is not None
    assert menu.menuAction() in controller.ui.menuFile.actions()
    assert controller.ui.actionOpen.menu() is None

    button.click()
    assert opened_dialogs == [True]
    assert opened_paths == []

    menu.aboutToShow.emit()
    assert [action.text() for action in menu.actions()[:2]] == ["first", "second"]
    assert [action.toolTip() for action in menu.actions()[:2]] == [
        str(path) for path in recent_paths
    ]
    menu.actions()[0].trigger()
    menu.actions()[1].trigger()
    assert opened_paths == recent_paths

    recent_paths.insert(0, tmp_path / "third")
    menu.aboutToShow.emit()
    assert menu.actions()[0].text() == "third"
    menu.actions()[0].trigger()
    assert opened_paths[-1] == tmp_path / "third"

    menu.actions()[-1].trigger()
    menu.aboutToShow.emit()
    assert recent_paths == []
    assert len(menu.actions()) == 1
    assert menu.actions()[0].text() == "No recent projects"
    assert not menu.actions()[0].isEnabled()


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_toolbar_buttons_have_theme_sized_icon_and_dropdown_space(
    theme: str, qtbot, qapp
) -> None:
    previous_stylesheet = qapp.styleSheet()
    previous_palette = qapp.palette()
    try:
        qapp.setStyleSheet(qdarktheme.load_stylesheet(theme))
        qapp.setPalette(qdarktheme.load_palette(theme))
        controller = _new_controller()
        qtbot.addWidget(controller)
        apply_toolbar_icons(controller)
        buttons = [
            button
            for action in controller.toolbar_controller.actions()
            if isinstance(
                button := controller.toolbar_controller.widgetForAction(action),
                QToolButton,
            )
        ]
        for button in buttons:
            button.ensurePolished()
        controller._services = _FakeRuntimeServices()
        controller._wire_menu_actions()
        controller._wire_tool_mode_actions_and_hotkeys()
        controller.resize(1600, 900)
        controller.show()

        def has_separate_space() -> bool:
            for button in buttons:
                option = QStyleOptionToolButton()
                button.initStyleOption(option)
                main_rect = button.style().subControlRect(
                    QStyle.ComplexControl.CC_ToolButton,
                    option,
                    QStyle.SubControl.SC_ToolButton,
                    button,
                )
                if (
                    main_rect.width() < button.iconSize().width()
                    or not button.rect().contains(main_rect)
                ):
                    return False
                if (
                    button.popupMode()
                    == QToolButton.ToolButtonPopupMode.MenuButtonPopup
                ):
                    menu_rect = button.style().subControlRect(
                        QStyle.ComplexControl.CC_ToolButton,
                        option,
                        QStyle.SubControl.SC_ToolButtonMenu,
                        button,
                    )
                    if (
                        main_rect.intersects(menu_rect)
                        or menu_rect.width() <= 0
                        or not button.rect().contains(menu_rect)
                    ):
                        return False
            return True

        qtbot.waitUntil(has_separate_space)
    finally:
        qapp.setStyleSheet(previous_stylesheet)
        qapp.setPalette(previous_palette)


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


def test_about_menu_uses_native_role_and_opens_dialog(monkeypatch) -> None:
    controller = _new_controller()
    controller._services = _FakeRuntimeServices()
    controller._wire_menu_actions()
    opened: list[str] = []

    monkeypatch.setattr(
        mw_module.AboutDialog,
        "exec",
        lambda _dialog: opened.append("about") or 0,
    )
    actions = controller.ui.menuHelp.actions()
    assert controller.action_about in actions
    assert len(actions) == 1
    assert controller.action_about not in controller.ui.menubar.actions()
    assert controller.action_about.menuRole() == QAction.MenuRole.AboutRole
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
        return [dict(entry) for entry in project.classes]

    def save_class_colors(colors):
        save_classes(
            [dict(entry, color=colors[entry["id"]]) for entry in project.classes]
        )

    project = SimpleNamespace(
        classes=[],
        save_classes=save_classes,
        save_class_colors=save_class_colors,
        write_block_reason=None,
        require_editable=lambda: None,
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
    saved_classes = project.load_classes()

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

    assert project.load_classes() == saved_classes
    assert state.project.class_colors == {
        1: "#ABCDEF",
        2: palette_colors("glasbey-cool")[1],
    }
    assert state.project.class_visibility == {1: False, 2: True}
    assert [entry["name"] for entry in state.project.classes] == ["Custom", "Default"]
    assert state.project.classes[1]["color"] is None

    controller._handle_active_project_changed(None)
    assert state.project.classes == []
    assert project.load_classes() == saved_classes
    controller.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def test_class_edits_preserve_unset_colors_and_metadata(monkeypatch, tmp_path) -> None:
    _ensure_qapplication()
    project = Project.create(tmp_path / "project")
    project.save_classes(
        [
            {"id": 1, "name": "First", "color": "#abcdef", "extra": "retained"},
            {"id": 2, "name": "Second"},
        ]
    )
    state = AppState()
    state.project.current_project = project
    controller = MainWindowController(state)
    monkeypatch.setattr(mw_module, "ImportWizard", _FakeImportWizard)
    controller.bind_and_wire(_FakeRuntimeServices())
    controller._handle_active_project_changed(project)
    table = controller.classes_dock_controller.findChild(ClassesTableViewController)
    assert table is not None
    displayed_color = state.project.class_colors[2]
    state.viewport.color_palette = "glasbey-cool"
    table.class_table_model.item(0, 2).setText("Renamed")
    controller.classes_dock_controller.set_classes_in_state(
        [*state.project.classes, {"id": 3, "name": "Third", "color": [17, 34, 51]}]
    )

    classes = project.load_classes()
    assert [(entry["name"], entry["color"]) for entry in classes] == [
        ("Renamed", "#abcdef"),
        ("Second", None),
        ("Third", "#112233"),
    ]
    assert classes[0]["extra"] == "retained"
    assert state.project.classes == classes
    assert state.project.classes[1]["color"] is None
    assert state.project.class_colors[2] == displayed_color
    assert not hasattr(project, "classes")
    controller.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def test_undo_stack_disconnects_from_destroyed_window() -> None:
    _ensure_qapplication()
    controller = MainWindowController(AppState())
    services = _FakeRuntimeServices()
    services.undo_manager = UndoManager()
    controller._services = services
    controller._wire_menu_actions()
    stack = services.undo_manager.undo_stack
    undo_signal = SIGNAL("canUndoChanged(bool)")
    redo_signal = SIGNAL("canRedoChanged(bool)")
    assert stack.receivers(undo_signal) == 1
    assert stack.receivers(redo_signal) == 1

    controller.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    assert stack.receivers(undo_signal) == 0
    assert stack.receivers(redo_signal) == 0
    services.undo_manager.push_command(QUndoCommand())
    services.undo_manager.undo()


def test_undo_redo_notifies_when_another_image_is_selected(monkeypatch) -> None:
    from visverity.projects.index_models import MediaRecord
    from visverity.services.undo.undo_commands import ReplaceImageAnnotationsCommand

    _ensure_qapplication()
    state = AppState()
    controller = MainWindowController(state)
    services = _FakeRuntimeServices()
    services.undo_manager = UndoManager()
    controller._services = services
    calls = []
    image_path = Path("/project/media/a.png")
    command = ReplaceImageAnnotationsCommand(
        [],
        [],
        [],
        [],
        lambda *args: calls.append(args) or True,
        media_id=1,
        image_path=image_path,
    )
    services.undo_manager.push_command(command)
    messages = []
    monkeypatch.setattr(
        mw_module.QMessageBox,
        "information",
        lambda _parent, _title, message: messages.append(message),
    )
    state.project.selected_image_info = MediaRecord(
        id=2, rel_path="media/b.png", width=None, height=None, media_type="image"
    )
    state.selection.selected_image_path = Path("/project/media/b.png")
    controller._undo()
    assert services.undo_manager.index() == 1
    assert len(calls) == 1 and str(image_path) in messages[-1]

    state.project.selected_image_info = MediaRecord(
        id=1, rel_path="media/a.png", width=None, height=None, media_type="image"
    )
    state.selection.selected_image_path = image_path
    controller._undo()
    assert services.undo_manager.index() == 0 and len(calls) == 2
    state.project.selected_image_info = None
    state.selection.selected_image_path = None
    controller._redo()
    assert services.undo_manager.index() == 0
    assert len(calls) == 2 and str(image_path) in messages[-1]
    state.project.selected_image_info = MediaRecord(
        id=1, rel_path="media/a.png", width=None, height=None, media_type="image"
    )
    state.selection.selected_image_path = image_path
    controller._redo()
    assert services.undo_manager.index() == 1 and len(calls) == 3
    controller.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


@pytest.mark.parametrize(
    "mode",
    [
        ProjectAccessMode.HISTORICAL_READ_ONLY,
        ProjectAccessMode.UPGRADE_REQUIRED,
        ProjectAccessMode.BLOCKED,
    ],
)
def test_read_only_ui_blocks_annotation_edits_and_restores_editable_controls(
    monkeypatch, tmp_path: Path, mode: ProjectAccessMode
) -> None:
    _ensure_qapplication()
    state = AppState()
    project = Project.create(tmp_path / "project")
    state.project.current_project = project
    controller = MainWindowController(state)
    monkeypatch.setattr(mw_module, "ImportWizard", _FakeImportWizard)
    services = _FakeRuntimeServices()
    services.undo_manager = UndoManager()
    controller.bind_and_wire(services)

    controller.ui.actionModeBBox.trigger()
    assert state.tool.current_tool_mode == "bbox"
    services.undo_manager.push_command(QUndoCommand())
    assert controller.ui.actionUndo.isEnabled()

    project.set_access_mode(
        mode, reason="Project blocked" if mode is ProjectAccessMode.BLOCKED else None
    )
    controller._handle_active_project_changed(project)

    assert not controller._read_only_indicator.isHidden()
    assert controller._read_only_indicator.toolTip() == project.write_block_reason
    expected_title = (
        "Editing blocked" if mode is ProjectAccessMode.BLOCKED else "Read-only"
    )
    assert controller._read_only_label.text() == (
        f"🔒 {expected_title}: {project.write_block_reason}"
    )
    assert controller._read_only_indicator.accessibleName() == expected_title
    assert (
        controller._read_only_indicator.accessibleDescription()
        == project.write_block_reason
    )
    upgrade_button = controller._upgrade_project_button
    assert upgrade_button.isHidden() == (mode is not ProjectAccessMode.UPGRADE_REQUIRED)
    if mode is ProjectAccessMode.UPGRADE_REQUIRED:
        assert controller._read_only_label.text() == (
            "🔒 Read-only: This project uses an older format. "
            "Update it to enable editing."
        )
        upgrade_calls = []
        services.project_controller = SimpleNamespace(
            upgrade_active_project=lambda: upgrade_calls.append(True)
        )
        upgrade_button.click()
        assert upgrade_calls == [True]
    assert (
        controller.ui.verticalLayout.itemAt(0).widget()
        is controller._read_only_indicator
    )
    controller.show()
    controller.statusBar().hide()
    for dock in controller.findChildren(QDockWidget):
        dock.hide()
    QCoreApplication.processEvents()
    assert controller._read_only_indicator.isVisible()
    assert (
        controller._read_only_indicator.geometry().bottom()
        < controller.ui.annotationView.geometry().top()
    )
    controller.statusBar().showMessage("Another status message")
    assert not controller._read_only_indicator.isHidden()
    assert state.tool.current_tool_mode == "pan_zoom"
    assert controller.ui.actionModePan.isChecked()
    assert controller.ui.actionModePan.isEnabled()
    assert controller.ui.actionExport.isEnabled()
    assert not controller.ui.actionImport.isEnabled()
    wizard = controller._require_import_wizard()
    controller.ui.actionImport.trigger()
    controller.show_import_wizard_dialog()
    assert wizard.run_calls == 0
    assert controller.statusBar().currentMessage() == (
        f"Cannot import: {project.write_block_reason}"
    )
    for action in (
        controller.ui.actionModeBBox,
        controller.ui.actionModeKeyPoint,
        controller.ui.actionModePolygon,
        controller.ui.actionModeBrush,
        controller.ui.actionModeEraser,
        controller.ui.actionModeSAM,
        controller.ui.actionUndo,
        controller.ui.actionRedo,
    ):
        assert not action.isEnabled()
    assert controller.ui.actionModeSelect.isEnabled()
    assert not controller.annotation_view_controller.geometry_editable
    controller.ui.actionModeSelect.trigger()
    assert state.tool.current_tool_mode == "select"
    controller._refresh_project_access_ui()
    assert state.tool.current_tool_mode == "select"
    controller.ui.actionModePan.trigger()
    assert all(
        not shortcut.isEnabled() for shortcut in controller._annotation_delete_shortcuts
    )
    accept = controller.sam_dock_controller.accept_push_button
    assert accept is not None and not accept.isEnabled()

    annotations = controller.annotations_tableview_controller
    annotations.set_annotations([("annotation-1", True, "1", "Cat", "bbox", "")])
    annotations.selectRow(0)
    assert annotations.selected_annotation_keys() == ["annotation-1"]
    assert not controller.ui.annotationsDockController.change_annotation_class_button.isEnabled()

    services.undo_manager.undo()
    assert not controller.ui.actionRedo.isEnabled()
    controller.ui.actionModeBBox.trigger()
    controller.ui.actionRedo.trigger()
    assert state.tool.current_tool_mode == "pan_zoom"
    assert services.undo_manager.undo_stack.index() == 0

    state.project.operation_active = True
    state.project.operation_active = False
    assert not controller.ui.actionModeBBox.isEnabled()
    assert not controller.ui.actionRedo.isEnabled()

    project.set_access_mode(ProjectAccessMode.EDITABLE)
    controller._refresh_project_access_ui()
    assert controller._read_only_indicator.isHidden()
    assert controller.annotation_view_controller.geometry_editable
    assert controller.ui.actionModeBBox.isEnabled()
    assert controller.ui.actionRedo.isEnabled()
    assert controller.ui.actionImport.isEnabled()
    controller.ui.actionImport.trigger()
    assert wizard.run_calls == 1
    assert all(
        shortcut.isEnabled() for shortcut in controller._annotation_delete_shortcuts
    )
    assert accept.isEnabled()
    assert controller.ui.annotationsDockController.change_annotation_class_button.isEnabled()
    controller.ui.actionRedo.trigger()
    assert services.undo_manager.undo_stack.index() == 1

    state.project.current_project = None
    controller._handle_active_project_changed(None)
    assert controller._read_only_indicator.isHidden()
    controller.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


@pytest.mark.parametrize("damage", ["malformed", "unreadable"])
@pytest.mark.parametrize(
    "initial_mode",
    [ProjectAccessMode.EDITABLE, ProjectAccessMode.HISTORICAL_READ_ONLY],
)
def test_annotation_load_failure_blocks_project_and_warns(
    monkeypatch, tmp_path: Path, damage: str, initial_mode: ProjectAccessMode
) -> None:
    import builtins

    _ensure_qapplication()
    state = AppState()
    project = Project.create(tmp_path / "project")
    image = project.media_dir / "image.png"
    image.write_bytes(b"image")
    annotation = project.annotation_path_for_image(image)
    original = b'{"annotation_type":"caption","id":1,"caption":"original"}\n'
    annotation.write_bytes(original + (b"{invalid\n" if damage == "malformed" else b""))
    previous_image = project.media_dir / "previous.png"
    previous_image.write_bytes(b"image")
    project.annotation_path_for_image(previous_image).write_bytes(original)
    index = project.get_index()
    try:
        media_id = index.upsert_media(rel_path="media/image.png")
        previous_media_id = index.upsert_media(rel_path="media/previous.png")
    finally:
        index.close()
    project.set_access_mode(initial_mode)
    state.project.current_project = project
    state.selection.selected_image_path = image
    state.workspace_dataset_view = WorkspaceDatasetView(
        provider=ProjectWorkspaceDatasetProvider(project=project),
        writer=ProjectWorkspaceDatasetWriter(project=project),
    )
    state.workspace_dataset_view.select_media(previous_media_id)
    controller = MainWindowController(state)
    monkeypatch.setattr(mw_module, "ImportWizard", _FakeImportWizard)
    services = _FakeRuntimeServices()
    services.undo_manager = UndoManager()
    controller.bind_and_wire(services)
    services.undo_manager.push_command(QUndoCommand())
    services.undo_manager.push_command(QUndoCommand())
    services.undo_manager.undo()
    errors = []
    monkeypatch.setattr(
        mw_module.QMessageBox,
        "critical",
        lambda _parent, title, text: errors.append((title, text)),
    )
    original_open = builtins.open
    read_blocked = True

    def open_with_error(file, *args, **kwargs):
        if damage == "unreadable" and read_blocked and Path(file) == annotation:
            raise PermissionError("test read failure")
        return original_open(file, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", open_with_error)
    controller.annotation_workflow_controller.load_selected_image_data(
        image, media_id=media_id
    )

    assert project.access_mode is ProjectAccessMode.BLOCKED
    assert len(errors) == 1
    assert str(annotation) in errors[0][1]
    assert "reopen" in errors[0][1].lower()
    assert "repair" in errors[0][1].lower() or "restore" in errors[0][1].lower()
    assert not controller._read_only_indicator.isHidden()
    assert not controller.ui.actionModeBBox.isEnabled()
    assert not controller.ui.actionUndo.isEnabled()
    assert not controller.ui.actionRedo.isEnabled()
    assert not controller.annotation_view_controller.geometry_editable
    assert state.workspace_dataset_view.annotations_snapshot is None
    QCoreApplication.processEvents()
    assert services.undo_manager.count() == 0
    assert not state.workspace_dataset_view.replace_annotations(
        annotations=[], reason="test"
    ).ok
    controller._undo()
    controller._redo()
    assert annotation.read_bytes() == original + (
        b"{invalid\n" if damage == "malformed" else b""
    )
    read_blocked = False
    annotation.write_bytes(original)
    assert project.load_annotations(annotation).ok
    assert project.access_mode is ProjectAccessMode.BLOCKED
    assert not state.workspace_dataset_view.replace_annotations(
        annotations=[], reason="test after repair"
    ).ok
    reopened = Project.open(project.path)
    assert reopened.access_mode is ProjectAccessMode.EDITABLE
    assert reopened.load_annotations(annotation).ok
    controller.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def test_missing_annotation_file_does_not_block_project(
    monkeypatch, tmp_path: Path
) -> None:
    _ensure_qapplication()
    state = AppState()
    project = Project.create(tmp_path / "project")
    image = project.media_dir / "image.png"
    image.write_bytes(b"image")
    index = project.get_index()
    try:
        media_id = index.upsert_media(rel_path="media/image.png")
    finally:
        index.close()
    state.project.current_project = project
    state.selection.selected_image_path = image
    state.workspace_dataset_view = WorkspaceDatasetView(
        provider=ProjectWorkspaceDatasetProvider(project=project),
        writer=ProjectWorkspaceDatasetWriter(project=project),
    )
    controller = MainWindowController(state)
    monkeypatch.setattr(mw_module, "ImportWizard", _FakeImportWizard)
    services = _FakeRuntimeServices()
    services.undo_manager = UndoManager()
    controller.bind_and_wire(services)
    errors = []
    monkeypatch.setattr(
        mw_module.QMessageBox, "critical", lambda *args: errors.append(args)
    )

    controller.annotation_workflow_controller.load_selected_image_data(
        image, media_id=media_id
    )

    assert project.access_mode is ProjectAccessMode.EDITABLE
    assert state.project.selected_image_info.id == media_id
    assert state.project.selected_image_annotations == []
    assert errors == []
    controller.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def test_annotation_update_read_failure_warns_and_clears_undo_after_command(
    monkeypatch, tmp_path: Path
) -> None:
    _ensure_qapplication()
    state = AppState()
    project = Project.create(tmp_path / "project")
    image = project.media_dir / "image.png"
    image.write_bytes(b"image")
    annotation = project.annotation_path_for_image(image)
    annotation.write_bytes(
        b'{"annotation_type":"caption","id":1,"caption":"original"}\n'
    )
    index = project.get_index()
    try:
        media_id = index.upsert_media(rel_path="media/image.png")
    finally:
        index.close()
    state.project.current_project = project
    state.selection.selected_image_path = image
    state.workspace_dataset_view = WorkspaceDatasetView(
        provider=ProjectWorkspaceDatasetProvider(project=project),
        writer=ProjectWorkspaceDatasetWriter(project=project),
    )
    controller = MainWindowController(state)
    monkeypatch.setattr(mw_module, "ImportWizard", _FakeImportWizard)
    services = _FakeRuntimeServices()
    services.undo_manager = UndoManager()
    controller.bind_and_wire(services)
    errors = []
    monkeypatch.setattr(
        mw_module.QMessageBox,
        "critical",
        lambda _parent, title, text, *args: errors.append((title, text)),
    )
    workflow = controller.annotation_workflow_controller
    workflow.load_selected_image_data(image, media_id=media_id)
    selected_annotation = state.project.selected_image_annotations[0]
    invalid = b"{invalid\n"
    annotation.write_bytes(invalid)
    results = []

    class UpdateCommand(QUndoCommand):
        def redo(self) -> None:
            results.append(
                workflow._persist_annotation_patch(
                    annotation_key="id:1", annotation=selected_annotation
                )
            )

    services.undo_manager.push_command(UpdateCommand())
    assert results == [False]
    assert project.access_mode is ProjectAccessMode.BLOCKED
    assert len(errors) == 1
    assert str(annotation) in errors[0][1]
    assert "reopen" in errors[0][1].lower()
    assert annotation.read_bytes() == invalid
    QCoreApplication.processEvents()
    assert services.undo_manager.count() == 0
    controller.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


@pytest.mark.parametrize(
    "mode", [ProjectAccessMode.HISTORICAL_READ_ONLY, ProjectAccessMode.BLOCKED]
)
@pytest.mark.parametrize("key", [Qt.Key.Key_Delete, Qt.Key.Key_Backspace])
def test_read_only_media_delete_keys_leave_project_and_undo_unchanged(
    monkeypatch, tmp_path: Path, qtbot, mode: ProjectAccessMode, key: Qt.Key
) -> None:
    _ensure_qapplication()
    state = AppState()
    project = Project.create(tmp_path / "project")
    image_path = project.media_dir / "image.png"
    image_path.write_bytes(b"image")
    annotation_path = project.annotation_path_for_image(image_path)
    annotation_path.write_bytes(b"{}\n")
    index = project.get_index()
    try:
        media_id = index.upsert_media(rel_path="media/image.png")
    finally:
        index.close()
    project.set_access_mode(
        mode, reason="Project blocked" if mode is ProjectAccessMode.BLOCKED else None
    )
    state.project.current_project = project
    controller = MainWindowController(state)
    monkeypatch.setattr(mw_module, "ImportWizard", _FakeImportWizard)
    services = _FakeRuntimeServices()
    services.undo_manager = UndoManager()
    controller.bind_and_wire(services)
    state.selection.selectedImagePathChanged.disconnect(
        controller._handle_selected_image_path_changed
    )
    view = controller.ui.mediaDockWidget.media_list_view
    item = QStandardItem("image.png")
    item.setData(str(image_path), IMAGE_PATH_ROLE)
    item.setData(media_id, MEDIA_ID_ROLE)
    view._model.appendRow(item)
    view.setCurrentIndex(view._model.index(0, 0))
    services.undo_manager.push_command(QUndoCommand())
    assert state.selection.selected_image_path == image_path
    command_type = mw_module.DeleteProjectImageCommand
    constructed = []

    def create_command(**kwargs):
        constructed.append(kwargs["image_path"])
        return command_type(**kwargs)

    monkeypatch.setattr(mw_module, "DeleteProjectImageCommand", create_command)

    qtbot.keyClick(view, key)

    assert constructed == []
    assert view._model.rowCount() == 1
    assert state.selection.selected_image_path == image_path
    assert image_path.read_bytes() == b"image"
    assert annotation_path.read_bytes() == b"{}\n"
    assert services.undo_manager.undo_stack.count() == 1
    assert services.undo_manager.undo_stack.index() == 1
    assert controller.statusBar().currentMessage() == (
        f"Cannot delete media: {project.write_block_reason}"
    )
    index = project.get_index()
    try:
        assert index.get_media(media_id) is not None
    finally:
        index.close()

    project.set_access_mode(ProjectAccessMode.EDITABLE)
    controller._refresh_project_access_ui()
    qtbot.keyClick(view, key)
    assert constructed == [str(image_path)]
    assert view._model.rowCount() == 0
    assert annotation_path.read_bytes() == b"{}\n"
    assert services.undo_manager.undo_stack.count() == 2
    index = project.get_index()
    try:
        assert index.get_media(media_id) is None
    finally:
        index.close()
    controller.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def test_read_only_space_shortcut_does_not_commit_sam(
    monkeypatch, tmp_path: Path
) -> None:
    _ensure_qapplication()
    state = AppState()
    project = Project.create(tmp_path / "project")
    project.set_access_mode(ProjectAccessMode.HISTORICAL_READ_ONLY)
    state.project.current_project = project
    controller = MainWindowController(state)
    monkeypatch.setattr(mw_module, "ImportWizard", _FakeImportWizard)
    controller.bind_and_wire(_FakeRuntimeServices())
    commits = []
    workflow = SimpleNamespace(commit_sam_preview_annotations=lambda: commits.append(1))

    controller._handle_space_shortcut(workflow)

    assert commits == []
    controller.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def test_archive_and_restore_class_preserves_annotations_and_undo(
    monkeypatch, tmp_path: Path
) -> None:
    from visverity.dataset.project_workspace_dataset_writer import (
        ProjectWorkspaceDatasetWriter,
    )

    _ensure_qapplication()
    state = AppState()
    project = Project.create(tmp_path / "project")
    project.save_classes([{"id": 1, "name": "Person", "color": "#123456"}])
    index = project.get_index()
    media_id = index.upsert_media(rel_path="media/image.png")
    index.close()
    annotation = BBoxAnnotation(id=1, class_id=1, bbox=(0, 0, 3, 3))
    writer = ProjectWorkspaceDatasetWriter(project=project)
    assert writer.replace_annotations(
        media_id=media_id, annotations=[annotation], reason="setup"
    ).ok
    annotation_path = project.annotation_path_for_image(project.media_dir / "image.png")
    before = annotation_path.read_bytes()
    state.project.current_project = project
    controller = MainWindowController(state)
    services = _FakeRuntimeServices()
    services.undo_manager = UndoManager()
    monkeypatch.setattr(mw_module, "ImportWizard", _FakeImportWizard)
    monkeypatch.setattr(
        mw_module.QMessageBox,
        "question",
        lambda *_args: mw_module.QMessageBox.StandardButton.Yes,
    )
    controller.bind_and_wire(services)
    controller._handle_active_project_changed(project)
    dock = controller.classes_dock_controller
    table = dock.findChild(ClassesTableViewController)
    archive = dock.findChild(QPushButton, "removeClassButton")
    show_archived = dock.findChild(QCheckBox, "showArchivedClassesCheckBox")
    assert table is not None and archive is not None and show_archived is not None
    assert table.select_class_id(1)
    archive.click()

    assert project.load_classes()[0]["is_archived"] is True
    assert state.project.classes[0]["is_archived"] is True
    assert annotation_path.read_bytes() == before
    assert table.model().rowCount() == 0
    index = project.get_index()
    assert index.get_media(media_id).annotation_count == 1
    index.close()
    assert not writer.replace_annotations(
        media_id=media_id,
        annotations=[annotation, BBoxAnnotation(id=2, class_id=1, bbox=(1, 1, 2, 2))],
        reason="new assignment",
    ).ok

    show_archived.setChecked(True)
    assert table.select_class_id(1)
    assert dock.selected_class_id() is None
    assert archive.text() == "Restore"
    archive.click()
    assert project.load_classes()[0]["is_archived"] is False
    services.undo_manager.undo()
    assert project.load_classes()[0]["is_archived"] is True
    services.undo_manager.undo()
    assert project.load_classes()[0]["is_archived"] is False
    services.undo_manager.redo()
    assert project.load_classes()[0]["is_archived"] is True
    services.undo_manager.redo()
    assert project.load_classes()[0]["is_archived"] is False
    assert annotation_path.read_bytes() == before
    controller.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def test_archived_annotation_filter_controls_table_and_canvas(
    monkeypatch, tmp_path: Path
) -> None:
    from visverity.annotation.shared.transform_utils import (
        build_annotation_render_entry,
    )
    from visverity.annotation.types import CaptionAnnotation
    from visverity.dataset.project_workspace_dataset_writer import (
        ProjectWorkspaceDatasetWriter,
    )

    _ensure_qapplication()
    state = AppState()
    project = Project.create(tmp_path / "project")
    project.save_classes([{"id": 1, "name": "Dog"}, {"id": 2, "name": "Cat"}])
    image = project.media_dir / "image.png"
    image.write_bytes(b"image")
    index = project.get_index()
    try:
        media_id = index.upsert_media(rel_path="media/image.png")
    finally:
        index.close()
    annotations = [
        BBoxAnnotation(id=1, class_id=1, bbox=(0, 0, 3, 3)),
        BBoxAnnotation(id=2, class_id=2, bbox=(4, 4, 3, 3)),
        CaptionAnnotation(id=3, caption="Animals"),
    ]
    assert (
        ProjectWorkspaceDatasetWriter(project=project)
        .replace_annotations(media_id=media_id, annotations=annotations, reason="setup")
        .ok
    )
    annotation_path = project.annotation_path_for_image(image)
    original = annotation_path.read_bytes()
    state.project.current_project = project
    state.project.selected_image_annotations = annotations
    state.selection.selected_image_path = image
    controller = MainWindowController(state)
    services = _FakeRuntimeServices()
    services.undo_manager = UndoManager()
    monkeypatch.setattr(mw_module, "ImportWizard", _FakeImportWizard)
    monkeypatch.setattr(
        mw_module.QMessageBox,
        "question",
        lambda *_args: mw_module.QMessageBox.StandardButton.Yes,
    )
    controller.bind_and_wire(services)
    workflow = controller.annotation_workflow_controller
    entries = [
        build_annotation_render_entry(annotation, index)
        for index, annotation in enumerate(annotations, start=1)
    ]
    monkeypatch.setattr(workflow, "_ensure_annotation_cache", lambda **_kwargs: entries)
    overlays = []
    monkeypatch.setattr(
        controller.annotation_view_controller,
        "set_bbox_overlays",
        lambda items: overlays.append(items),
    )
    monkeypatch.setattr(
        controller.annotation_view_controller,
        "set_segmentation_overlays",
        lambda *_: None,
    )
    monkeypatch.setattr(
        controller.annotation_view_controller, "set_point_overlays", lambda *_: None
    )
    services.annotation_sync.refresh_annotation_visibility = (
        workflow.render_annotation_visibility
    )
    controller._handle_active_project_changed(project)
    workflow.render_annotation_visibility()
    dock = controller.classes_dock_controller
    classes = dock.findChild(ClassesTableViewController)
    archive = dock.findChild(QPushButton, "removeClassButton")
    show_classes = dock.findChild(QCheckBox, "showArchivedClassesCheckBox")
    show_annotations = controller.findChild(
        QCheckBox, "showArchivedAnnotationsCheckBox"
    )
    assert classes is not None and archive is not None
    assert show_classes is not None and show_annotations is not None
    table = controller.annotations_tableview_controller
    assert show_annotations.isHidden()
    assert table.model().rowCount() == 3
    assert len(overlays[-1]) == 2

    assert classes.select_class_id(2)
    archive.click()
    assert not show_annotations.isHidden()
    assert not show_annotations.isChecked()
    assert table.model().rowCount() == 2
    assert [item[0].id for item in overlays[-1]] == [1]
    assert annotation_path.read_bytes() == original
    index = project.get_index()
    try:
        assert index.get_media(media_id).annotation_count == 3
    finally:
        index.close()

    show_annotations.setChecked(True)
    assert table.model().rowCount() == 3
    assert [item[0].id for item in overlays[-1]] == [1, 2]
    assert any(
        "(archived)" in str(table.model().index(row, 2).data())
        for row in range(table.model().rowCount())
    )
    table.apply_click_selection("id:2", Qt.KeyboardModifier.NoModifier)
    assert state.selection.selected_annotation_keys == ["id:2"]
    show_annotations.setChecked(False)
    assert state.selection.selected_annotation_keys == []
    assert table.selected_annotation_keys() == []
    assert table.model().rowCount() == 2

    state.project.class_visibility[2] = False
    show_annotations.setChecked(True)
    assert table.model().rowCount() == 3
    assert [item[0].id for item in overlays[-1]] == [1]
    state.project.class_visibility[2] = True
    workflow.render_annotation_visibility()
    assert [item[0].id for item in overlays[-1]] == [1, 2]
    state.project.annotation_visibility["id:2"] = False
    show_annotations.setChecked(False)
    show_annotations.setChecked(True)
    assert [item[0].id for item in overlays[-1]] == [1]
    assert state.project.annotation_visibility["id:2"] is False
    state.project.annotation_visibility["id:2"] = True
    workflow.render_annotation_visibility()

    show_classes.setChecked(True)
    assert classes.select_class_id(2)
    archive.click()
    assert show_annotations.isHidden()
    assert not show_annotations.isChecked()
    assert table.model().rowCount() == 3
    assert len(overlays[-1]) == 2
    services.undo_manager.undo()
    assert not show_annotations.isHidden()
    assert table.model().rowCount() == 2
    assert [item[0].id for item in overlays[-1]] == [1]
    assert annotation_path.read_bytes() == original
    show_annotations.setChecked(True)
    other_project = Project.create(tmp_path / "other-project")
    other_project.save_classes([{"id": 2, "name": "Cat", "is_archived": True}])
    state.project.current_project = other_project
    controller._handle_active_project_changed(other_project)
    assert not show_annotations.isHidden()
    assert not show_annotations.isChecked()
    assert not state.project.show_archived_annotations
    controller.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


@pytest.mark.parametrize(
    "mode", [ProjectAccessMode.HISTORICAL_READ_ONLY, ProjectAccessMode.BLOCKED]
)
def test_read_only_classes_remain_selectable_and_visible(
    monkeypatch, tmp_path: Path, mode: ProjectAccessMode
) -> None:
    _ensure_qapplication()
    state = AppState()
    project = Project.create(tmp_path / "project")
    project.save_classes([{"id": 1, "name": "Cat", "color": "#123456"}])
    state.project.current_project = project
    controller = MainWindowController(state)
    monkeypatch.setattr(mw_module, "ImportWizard", _FakeImportWizard)
    controller.bind_and_wire(_FakeRuntimeServices())
    controller._handle_active_project_changed(project)
    table = controller.classes_dock_controller.findChild(ClassesTableViewController)
    add = controller.classes_dock_controller.findChild(QPushButton, "addClassButton")
    remove = controller.classes_dock_controller.findChild(
        QPushButton, "removeClassButton"
    )
    assert table is not None and add is not None and remove is not None
    assert table.select_class_id(1)
    assert add.isEnabled() and remove.isEnabled()

    project.set_access_mode(
        mode, reason="Project blocked" if mode is ProjectAccessMode.BLOCKED else None
    )
    controller._refresh_project_access_ui()
    assert not add.isEnabled() and not remove.isEnabled()
    assert table.selected_class_id() == 1
    assert not table.class_table_model.item(0, 2).isEditable()
    table.class_table_model.item(0, 0).setCheckState(Qt.CheckState.Unchecked)
    assert state.project.class_visibility[1] is False
    monkeypatch.setattr(
        class_table_module.QColorDialog,
        "getColor",
        lambda *_args: pytest.fail("Read-only class color must not be editable"),
    )
    table._on_index_double_clicked(table._proxy_model.index(0, 3))

    def execute(dialog):
        assert not dialog.ui.mapClassesToPaletteButton.isEnabled()
        return 0

    monkeypatch.setattr(mw_module.SettingsDialog, "exec", execute)
    controller.show_settings_dialog()
    project.set_access_mode(ProjectAccessMode.EDITABLE)
    controller._refresh_project_access_ui()
    assert add.isEnabled() and remove.isEnabled()
    assert table.class_table_model.item(0, 2).isEditable()
    controller.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


@pytest.mark.parametrize("field", ["name", "color"])
def test_failed_class_edit_restores_real_table(
    monkeypatch, tmp_path: Path, field: str
) -> None:
    _ensure_qapplication()
    state = AppState()
    project = Project.create(tmp_path / "project")
    project.save_classes([{"id": 1, "name": "Cat", "color": "#123456"}])
    state.project.current_project = project
    controller = MainWindowController(state)
    monkeypatch.setattr(mw_module, "ImportWizard", _FakeImportWizard)
    controller.bind_and_wire(_FakeRuntimeServices())
    controller._handle_active_project_changed(project)
    table = controller.classes_dock_controller.findChild(ClassesTableViewController)
    assert table is not None and table.select_class_id(1)
    original = [dict(entry) for entry in state.project.classes]
    warnings = []

    def fail_save(_classes):
        raise OSError("disk unavailable")

    monkeypatch.setattr(project, "save_classes", fail_save)
    monkeypatch.setattr(
        mw_module.QMessageBox,
        "warning",
        lambda _parent, _title, text: warnings.append(text),
    )
    if field == "name":
        table.class_table_model.item(0, 2).setText("Dog")
    else:
        monkeypatch.setattr(
            class_table_module.QColorDialog,
            "getColor",
            lambda *_args: QColor("#ABCDEF"),
        )
        table._on_index_double_clicked(table._proxy_model.index(0, 3))

    assert table.class_table_model.item(0, 2).text() == "Cat"
    assert (
        table.class_table_model.item(0, 3).data(class_table_module.CLASS_COLOR_ROLE)
        == "#123456"
    )
    assert table.selected_class_id() == 1
    assert state.project.classes == original
    assert project.load_classes() == original
    index = project.get_index()
    try:
        assert [(entry.name, entry.color) for entry in index.list_classes()] == [
            ("Cat", "#123456")
        ]
    finally:
        index.close()
    assert warnings == ["disk unavailable"]
    controller.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


@pytest.mark.parametrize("operation", ["add", "undo", "redo"])
def test_failed_class_command_keeps_state_and_clears_undo_history(
    monkeypatch, tmp_path: Path, operation: str
) -> None:
    _ensure_qapplication()
    state = AppState()
    project = Project.create(tmp_path / "project")
    state.project.current_project = project
    controller = MainWindowController(state)
    monkeypatch.setattr(mw_module, "ImportWizard", _FakeImportWizard)
    services = _FakeRuntimeServices()
    services.undo_manager = UndoManager()
    controller.bind_and_wire(services)
    controller._handle_active_project_changed(project)
    add = controller.classes_dock_controller.findChild(QPushButton, "addClassButton")
    assert add is not None
    warnings = []
    monkeypatch.setattr(
        mw_module.QMessageBox, "warning", lambda *_args: warnings.append(_args[2])
    )
    monkeypatch.setattr(
        "visverity.ui.main_window.class_controller.QInputDialog.getText",
        lambda *_args: ("Cat", True),
    )
    if operation != "add":
        add.click()
        assert len(state.project.classes) == 1
        if operation == "redo":
            controller.ui.actionUndo.trigger()
            assert state.project.classes == []
    original = [dict(entry) for entry in state.project.classes]

    def fail_save(_classes):
        raise OSError("disk unavailable")

    monkeypatch.setattr(project, "save_classes", fail_save)
    if operation == "add":
        add.click()
    elif operation == "undo":
        controller.ui.actionUndo.trigger()
    else:
        controller.ui.actionRedo.trigger()

    assert state.project.classes == original
    index = project.get_index()
    try:
        assert [(entry.id, entry.name) for entry in index.list_classes()] == [
            (entry["id"], entry["name"]) for entry in original
        ]
    finally:
        index.close()
    assert services.undo_manager.undo_stack.count() == 0
    assert len(warnings) == 1 and "Undo history was cleared" in warnings[0]
    controller.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def test_successful_class_edits_update_index_and_state(
    monkeypatch, tmp_path: Path
) -> None:
    _ensure_qapplication()
    state = AppState()
    project = Project.create(tmp_path / "project")
    project.save_classes([{"id": 1, "name": "Cat", "color": "#123456"}])
    state.project.current_project = project
    controller = MainWindowController(state)
    monkeypatch.setattr(mw_module, "ImportWizard", _FakeImportWizard)
    controller.bind_and_wire(_FakeRuntimeServices())
    controller._handle_active_project_changed(project)
    table = controller.classes_dock_controller.findChild(ClassesTableViewController)
    assert table is not None
    table.class_table_model.item(0, 2).setText("Dog")
    monkeypatch.setattr(
        class_table_module.QColorDialog, "getColor", lambda *_args: QColor("#ABCDEF")
    )
    table._on_index_double_clicked(table._proxy_model.index(0, 3))

    assert state.project.classes[0]["name"] == "Dog"
    assert state.project.class_colors[1] == "#ABCDEF"
    assert project.load_classes()[0]["name"] == "Dog"
    assert project.load_classes()[0]["color"] == "#ABCDEF"
    index = project.get_index()
    try:
        assert [(entry.name, entry.color) for entry in index.list_classes()] == [
            ("Dog", "#ABCDEF")
        ]
    finally:
        index.close()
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


def test_window_close_waits_for_failed_brush_save_project_close(monkeypatch) -> None:
    _ensure_qapplication()
    controller = MainWindowController(AppState())
    controller._annotation_workflow_controller = SimpleNamespace()
    monkeypatch.setattr(
        controller.annotation_view_controller,
        "flush_brush_session",
        lambda: setattr(controller, "_annotation_save_close_pending", True),
    )
    assert not controller._confirm_close_with_unsaved_changes()
    controller.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def test_brush_flush_exception_blocks_window_close(monkeypatch) -> None:
    _ensure_qapplication()
    controller = MainWindowController(AppState())
    controller._annotation_workflow_controller = SimpleNamespace()

    def fail_flush():
        raise OSError("disk full")

    monkeypatch.setattr(
        controller.annotation_view_controller, "flush_brush_session", fail_flush
    )
    errors = []
    monkeypatch.setattr(
        mw_module.QMessageBox, "critical", lambda *args: errors.append(args[2])
    )
    assert not controller._confirm_close_with_unsaved_changes()
    assert "disk full" in errors[0]
    assert controller.isEnabled()
    controller.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def test_annotation_save_failure_defers_project_close_until_undo_returns(
    monkeypatch, tmp_path
) -> None:
    from PySide6.QtGui import QUndoCommand, QUndoStack
    from visverity.projects.project import Project, ProjectAccessMode

    _ensure_qapplication()
    state = AppState()
    project = Project.create(tmp_path / "project")
    state.project.current_project = project
    controller = MainWindowController(state)
    calls = []
    stack = QUndoStack()

    state.project.operationActiveChanged.connect(
        lambda active: calls.append(("lock", active))
    )

    def close():
        calls.append("close")
        stack.clear()
        state.project.current_project = None

    controller._services = SimpleNamespace(
        project_controller=SimpleNamespace(close_active_project=close)
    )

    class FailedSaveCommand(QUndoCommand):
        def redo(self):
            controller._annotation_save_failure_started(project)
            controller._annotation_save_close_requested(project)
            calls.append("redo returned")

    stack.push(FailedSaveCommand())
    assert stack.count() == 1
    assert project.access_mode is ProjectAccessMode.BLOCKED
    assert calls == [("lock", True), "redo returned"]
    QCoreApplication.processEvents()
    assert calls == [("lock", True), "redo returned", ("lock", False), "close"]
    assert stack.count() == 0
    controller.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


@pytest.mark.parametrize("operation_active", [False, True])
def test_annotation_save_close_failure_keeps_project_blocked(
    monkeypatch, tmp_path, operation_active
) -> None:
    from visverity.projects.project import Project, ProjectAccessMode

    _ensure_qapplication()
    state = AppState()
    project = Project.create(tmp_path / "project")
    state.project.current_project = project
    controller = MainWindowController(state)
    state.project.operation_active = operation_active
    lock_changes = []

    state.project.operationActiveChanged.connect(lock_changes.append)

    def close():
        raise OSError("close failed")

    controller._services = SimpleNamespace(
        project_controller=SimpleNamespace(close_active_project=close)
    )
    errors = []
    monkeypatch.setattr(
        mw_module.QMessageBox, "critical", lambda *args: errors.append(args[2])
    )
    controller._annotation_save_failure_started(project)
    controller._annotation_save_close_requested(project)
    QCoreApplication.processEvents()

    assert project.access_mode is ProjectAccessMode.BLOCKED
    assert state.project.current_project is project
    assert "close failed" in errors[0]
    assert lock_changes == ([] if operation_active else [True, False])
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


def test_window_close_flushes_without_export(monkeypatch, qtbot, tmp_path) -> None:
    state = AppState()
    project = Project.create(tmp_path / "project")
    state.project.current_project = project
    controller = MainWindowController(state)
    services = _FakeRuntimeServices()
    controller._services = services
    controller._annotation_workflow_controller = SimpleNamespace()
    flushed = []

    def flush() -> None:
        index = project.get_index()
        try:
            index.upsert_class(class_id=1, name="saved edit", color=None)
        finally:
            index.close()
        flushed.append(True)

    monkeypatch.setattr(
        controller.annotation_view_controller, "flush_brush_session", flush
    )
    monkeypatch.setattr(
        project,
        "archive_project_index",
        lambda **kwargs: pytest.fail("Must not export"),
    )
    controller._wire_application_shutdown()
    controller.show()
    assert not controller.close()
    qtbot.waitUntil(lambda: not controller.isVisible())

    index = project.get_index()
    try:
        assert index.list_classes()[0].name == "saved edit"
        assert index.archive_needs_refresh()
    finally:
        index.close()
    assert flushed == [True]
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
    try:
        window.show()
        window.activateWindow()
        _wait_for_sam_window_activation(qtbot, window)
        yield window, state, manager
    finally:
        QApplication.instance().removeEventFilter(escape_filter)
        manager.shutdown()


def _wait_for_sam_window_activation(qtbot, window) -> None:
    start = perf_counter()
    cpu_start = process_time()
    ticks = [start]
    timer = QTimer(window)
    timer.setInterval(100)
    timer.timeout.connect(lambda: ticks.append(perf_counter()))
    timer.start()
    try:
        qtbot.waitUntil(window.isActiveWindow)
    except QtTimeoutError as exc:
        end = perf_counter()
        ticks.append(end)
        max_event_loop_gap = max(b - a for a, b in zip(ticks, ticks[1:]))
        raise QtTimeoutError(
            "SAM window activation timed out: "
            f"wall={end - start:.2f}s, process_cpu={process_time() - cpu_start:.2f}s, "
            f"event_loop_max_gap={max_event_loop_gap:.2f}s, timer_ticks={len(ticks) - 2}, "
            f"platform={QApplication.platformName()}, "
            f"application_state={QApplication.applicationState()}, "
            f"visible={window.isVisible()}, enabled={window.isEnabled()}, "
            f"active_window={QApplication.activeWindow()!r}, "
            f"focus_widget={QApplication.focusWidget()!r}, "
            f"modal_widget={QApplication.activeModalWidget()!r}, "
            f"popup_widget={QApplication.activePopupWidget()!r}"
        ) from exc
    finally:
        timer.stop()


def test_sam_window_activation_timeout_reports_qt_state(qtbot) -> None:
    window = QDialog()
    qtbot.addWidget(window)

    def fail_wait(_condition) -> None:
        raise QtTimeoutError("simulated timeout")

    with pytest.raises(
        QtTimeoutError, match="SAM window activation timed out"
    ) as error:
        _wait_for_sam_window_activation(SimpleNamespace(waitUntil=fail_wait), window)

    message = str(error.value)
    for field in (
        "wall=",
        "process_cpu=",
        "event_loop_max_gap=",
        "timer_ticks=",
        "platform=",
        "application_state=",
        "visible=False",
        "active_window=",
        "focus_widget=",
        "modal_widget=",
        "popup_widget=",
    ):
        assert field in message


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

    project = SimpleNamespace(write_block_reason=None)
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
            self,
            *,
            project: object,
            image_path: str,
            on_after_apply: object,
            media_id: int | None = None,
        ) -> None:
            captured["project"] = project
            captured["image_path"] = image_path
            captured["on_after_apply"] = on_after_apply

    pushed_commands: list[object] = []

    def _push_command(command: object) -> None:
        pushed_commands.append(command)
        callback = captured.get("on_after_apply")
        if callable(callback):
            callback("redo", False)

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


@pytest.mark.parametrize("show_deleted", [False, True])
@pytest.mark.parametrize("missing", [False, True])
def test_delete_undo_warns_only_when_annotation_file_is_missing(
    monkeypatch, tmp_path: Path, show_deleted: bool, missing: bool
) -> None:
    _ensure_qapplication()
    state = AppState()
    project = Project.create(tmp_path / "project")
    image = project.media_dir / "image.png"
    image.write_bytes(b"image")
    annotation = project.annotation_path_for_image(image)
    if not missing:
        annotation.write_bytes(b"existing\n")
    index = project.get_index()
    try:
        media_id = index.upsert_media(rel_path="media/image.png")
    finally:
        index.close()
    state.project.current_project = project
    controller = MainWindowController(state)
    services = _FakeRuntimeServices()
    services.undo_manager = UndoManager()
    controller._services = services
    view = controller.ui.mediaDockWidget.media_list_view
    monkeypatch.setattr(
        type(view), "show_deleted", property(lambda _self: show_deleted)
    )
    monkeypatch.setattr(view, "refresh", lambda: None)
    monkeypatch.setattr(view, "remove_media_id", lambda _id: False)
    monkeypatch.setattr(view, "restore_media_id", lambda _id: None)
    warnings = []
    monkeypatch.setattr(
        mw_module.QMessageBox,
        "warning",
        lambda _parent, title, text: warnings.append((title, text)),
    )

    controller.on_deleteSelectedImage(str(image), media_id=media_id)
    assert not warnings
    services.undo_manager.undo()
    assert len(warnings) == int(missing)
    assert annotation.read_bytes() == (b"" if missing else b"existing\n")
    if missing:
        assert "could not be recovered" in warnings[0][1]
    services.undo_manager.redo()
    services.undo_manager.undo()
    assert len(warnings) == int(missing)
    controller.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


@pytest.mark.parametrize("missing", [False, True])
def test_restore_and_redo_warn_only_when_annotation_file_is_missing(
    monkeypatch, tmp_path: Path, missing: bool
) -> None:
    _ensure_qapplication()
    state = AppState()
    project = Project.create(tmp_path / "project")
    image = project.media_dir / "image.png"
    image.write_bytes(b"image")
    annotation = project.annotation_path_for_image(image)
    if not missing:
        annotation.write_bytes(b"existing\n")
    index = project.get_index()
    try:
        media_id = index.upsert_media(rel_path="media/image.png")
    finally:
        index.close()
    project.delete_image(image)
    state.project.current_project = project
    controller = MainWindowController(state)
    services = _FakeRuntimeServices()
    services.undo_manager = UndoManager()
    controller._services = services
    monkeypatch.setattr(
        controller.ui.mediaDockWidget.media_list_view, "refresh", lambda: None
    )
    warnings = []
    monkeypatch.setattr(
        mw_module.QMessageBox,
        "warning",
        lambda _parent, title, text: warnings.append((title, text)),
    )

    controller._restore_deleted_media(media_id)
    assert len(warnings) == int(missing)
    services.undo_manager.undo()
    annotation.unlink()
    services.undo_manager.redo()
    assert len(warnings) == int(missing) + 1
    assert "could not be recovered" in warnings[-1][1]
    assert annotation.read_bytes() == b""
    services.undo_manager.undo()
    services.undo_manager.redo()
    assert len(warnings) == int(missing) + 1
    controller.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
