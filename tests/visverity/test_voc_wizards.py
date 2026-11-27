from pathlib import Path
from types import SimpleNamespace

from PySide6.QtWidgets import QDialog, QMainWindow, QMessageBox

from visverity.exporters import export_wizard
from visverity.importers import import_wizard
from visverity.ui.main_window.main_window_controller import MainWindowController


def test_import_dialog_offers_voc_separately_from_raw_images(qtbot):
    dialog = import_wizard.ImportWizardDialog()
    qtbot.addWidget(dialog)
    assert dialog.import_type == "raw_images"
    dialog._voc_radio.setChecked(True)
    assert dialog.import_type == "voc"
    dialog._coco_radio.setChecked(True)
    assert dialog.import_type == "coco"


def test_voc_import_dispatches_selected_root(qtbot, monkeypatch, tmp_path: Path):
    window = QMainWindow()
    qtbot.addWidget(window)
    project = SimpleNamespace(path=tmp_path / "project")
    monkeypatch.setattr(import_wizard.app_state.project, "current_project", project)
    monkeypatch.setattr(
        import_wizard.DirectorySelectionDialog, "exec", lambda self: QDialog.Accepted
    )
    monkeypatch.setattr(
        import_wizard.DirectorySelectionDialog,
        "selected_directory",
        lambda self: str(tmp_path / "voc"),
    )
    created = []
    monkeypatch.setattr(
        import_wizard, "VocImportWorker", lambda *args: created.append(args) or object()
    )
    dispatched = []
    monkeypatch.setattr(
        import_wizard, "run_import_worker", lambda *args: dispatched.append(args)
    )
    wizard = import_wizard.ImportWizard(window, object())
    started = []
    wizard.importStarted.connect(lambda: started.append(True))
    wizard._import_voc_dataset()
    assert created == [(project.path, tmp_path / "voc")]
    assert len(dispatched) == 1
    assert started == [True]
    assert wizard._import_type == "voc"


def test_voc_export_warns_and_dispatches(qtbot, monkeypatch, tmp_path: Path):
    window = QMainWindow()
    qtbot.addWidget(window)
    state = SimpleNamespace(
        project=SimpleNamespace(
            current_project=SimpleNamespace(path=tmp_path, name="p")
        )
    )
    monkeypatch.setattr(
        export_wizard.QMessageBox, "warning", lambda *args: QMessageBox.Ok
    )
    monkeypatch.setattr(
        export_wizard.QFileDialog, "getExistingDirectory", lambda *args: str(tmp_path)
    )
    monkeypatch.setattr(
        export_wizard.QInputDialog, "getText", lambda *args, **kwargs: ("out", True)
    )
    created = []
    monkeypatch.setattr(
        export_wizard, "VocExportWorker", lambda *args: created.append(args) or object()
    )
    dispatched = []
    monkeypatch.setattr(
        export_wizard, "run_export_worker", lambda *args: dispatched.append(args)
    )
    export_wizard._export_voc_dataset(window, state, object())
    assert created == [(tmp_path, tmp_path / "out")]
    assert len(dispatched) == 1


def test_voc_export_cancel_stops_before_selecting_destination(qtbot, monkeypatch):
    window = QMainWindow()
    qtbot.addWidget(window)
    state = SimpleNamespace(
        project=SimpleNamespace(
            current_project=SimpleNamespace(path=Path("."), name="p")
        )
    )
    monkeypatch.setattr(
        export_wizard.QMessageBox, "warning", lambda *args: QMessageBox.Cancel
    )
    monkeypatch.setattr(
        export_wizard.QFileDialog,
        "getExistingDirectory",
        lambda *args: (_ for _ in ()).throw(AssertionError("unexpected file dialog")),
    )
    export_wizard._export_voc_dataset(window, state, object())


def test_export_wizard_dispatches_selected_format(qtbot, monkeypatch):
    window = QMainWindow()
    qtbot.addWidget(window)
    state = SimpleNamespace(project=SimpleNamespace(current_project=object()))
    monkeypatch.setattr(
        export_wizard.QInputDialog,
        "getItem",
        lambda *args: ("Pascal VOC", True),
    )
    dispatched = []
    monkeypatch.setattr(
        export_wizard,
        "_export_voc_dataset",
        lambda *args: dispatched.append(args),
    )
    jobs = object()
    export_wizard.run_export_wizard(window, state, runtime_jobs=jobs)
    assert dispatched == [(window, state, jobs)]


def test_voc_import_completion_refreshes_labeled_dataset():
    project = SimpleNamespace(path=Path("/project"))
    calls = []
    controller = SimpleNamespace(
        _app_state=SimpleNamespace(project=SimpleNamespace(current_project=project)),
        _handle_coco_import_payload=calls.append,
    )
    payload = {"project_path": "/project", "import_type": "voc"}
    MainWindowController._handle_import_payload(controller, payload)
    assert calls == [payload]


def test_canceled_voc_import_does_not_replace_project_classes():
    project = SimpleNamespace(
        save_classes=lambda classes: (_ for _ in ()).throw(
            AssertionError("canceled import changed classes")
        )
    )
    controller = SimpleNamespace(
        _app_state=SimpleNamespace(project=SimpleNamespace(current_project=project)),
        statusBar=lambda: SimpleNamespace(showMessage=lambda *args: None),
        ui=SimpleNamespace(
            mediaDockWidget=SimpleNamespace(
                media_view_widget_controller=SimpleNamespace(set_project=lambda p: None)
            )
        ),
        _require_services=lambda: SimpleNamespace(
            annotation_sync=SimpleNamespace(refresh_annotation_visibility=lambda: None)
        ),
    )
    MainWindowController._handle_coco_import_payload(
        controller, {"import_type": "voc", "classes": [], "canceled": True}
    )
