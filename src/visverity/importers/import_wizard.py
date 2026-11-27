from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtWidgets import (
    QFileDialog,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QMainWindow,
    QMessageBox,
    QRadioButton,
    QVBoxLayout,
    QWidget,
)
from PySide6.QtCore import QObject, Signal

from visverity.importers.coco import CocoImportWorker
from visverity.importers.import_controller import run_import_worker
from visverity.importers.raw import RawImportWorker
from visverity.importers.voc import VocImportWorker
from visverity.services.runtime_jobs import RuntimeJobsService
from visverity.state.app_state import app_state


class ImportWizardDialog(QDialog):
    """Choose what kind of data source to import into the current project."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Import Wizard")
        self.setMinimumWidth(420)

        layout = QFormLayout(self)
        self._raw_images_radio = QRadioButton("Raw images folder")
        self._coco_radio = QRadioButton("COCO dataset (annotations JSON + images)")
        self._voc_radio = QRadioButton("Pascal VOC object detection dataset")
        self._raw_images_radio.setChecked(True)

        source_widget = QWidget(self)
        source_layout = QVBoxLayout(source_widget)
        source_layout.setContentsMargins(0, 0, 0, 0)
        source_layout.addWidget(self._raw_images_radio)
        source_layout.addWidget(self._coco_radio)
        source_layout.addWidget(self._voc_radio)
        layout.addRow("Import source:", source_widget)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        ok_button = buttons.button(QDialogButtonBox.StandardButton.Ok)
        if ok_button is not None:
            ok_button.setText("Next")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addRow(buttons)

    @property
    def import_type(self) -> str:
        if self._coco_radio.isChecked():
            return "coco"
        if self._voc_radio.isChecked():
            return "voc"
        return "raw_images"


class DirectorySelectionDialog(QDialog):
    """Simple dialog wrapper for selecting a directory."""

    def __init__(
        self,
        parent=None,
        title: str = "Select Folder",
        initial_dir: str | None = None,
    ) -> None:
        super().__init__(parent)
        self._selected_directory = ""
        self._title = title
        self._initial_dir = initial_dir if initial_dir else str(Path.home())
        self._parent = parent

    def exec(self) -> int:
        selected_dir = QFileDialog.getExistingDirectory(
            self._parent,
            self._title,
            self._initial_dir,
            QFileDialog.Option.ShowDirsOnly,
        )

        if not selected_dir:
            return QDialog.DialogCode.Rejected

        self._selected_directory = selected_dir
        return QDialog.DialogCode.Accepted

    def selected_directory(self) -> str:
        return self._selected_directory


class ImportWizard(QObject):
    importCompleted = Signal(object)
    importFailed = Signal(str)
    importStarted = Signal()  # a worker is about to write many files

    def __init__(
        self,
        window: QMainWindow,
        runtime_jobs: RuntimeJobsService,
    ) -> None:
        super().__init__()
        self._window = window
        self._runtime_jobs = runtime_jobs
        self._import_type = None

    def on_job_completed(self, payload: dict[str, Any]) -> None:
        payload["import_type"] = self._import_type
        self.importCompleted.emit(payload)

    def on_job_failed(self, message: str) -> None:
        self.importFailed.emit(message)

    def run_import_wizard(self) -> None:
        dialog = ImportWizardDialog(self._window)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return

        if dialog.import_type == "coco":
            self._import_coco_dataset()
            return
        if dialog.import_type == "voc":
            self._import_voc_dataset()
            return
        self._import_raw_images()

    def _import_voc_dataset(self) -> None:
        self._import_type = "voc"
        project = app_state.project.current_project
        if project is None:
            QMessageBox.information(
                self._window, "Import", "Open or create a project first."
            )
            return
        dialog = DirectorySelectionDialog(
            self._window, title="Select Pascal VOC Dataset Folder"
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        source_dir = dialog.selected_directory()
        if not source_dir:
            return
        worker = VocImportWorker(project.path, Path(source_dir))
        self.importStarted.emit()
        run_import_worker(
            self._window,
            self._runtime_jobs,
            worker,
            self.on_job_completed,
            self.on_job_failed,
        )

    def _import_raw_images(self) -> None:
        self._import_type = "raw_images"
        project = app_state.project.current_project
        if project is None:
            QMessageBox.information(
                self._window, "Import", "Open or create a project first."
            )
            return

        dialog = DirectorySelectionDialog(
            self._window,
            title="Select Image Folder to Import",
            initial_dir=str(Path.home()),
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return

        source_dir = dialog.selected_directory()
        if not source_dir:
            return

        source_root = Path(source_dir)

        worker = RawImportWorker(project.path, source_root)
        self.importStarted.emit()
        run_import_worker(
            self._window,
            self._runtime_jobs,
            worker,
            self.on_job_completed,
            self.on_job_failed,
        )

    def _import_coco_dataset(self) -> None:
        self._import_type = "coco"
        project = app_state.project.current_project
        if project is None:
            QMessageBox.information(
                self._window, "Import", "Open or create a project first."
            )
            return

        annotation_path, _ = QFileDialog.getOpenFileName(
            self._window,
            "Select COCO Annotations JSON",
            str(Path.home()),
            "JSON Files (*.json)",
        )
        if not annotation_path:
            return

        coco_json_path = Path(annotation_path)

        dialog = DirectorySelectionDialog(
            self._window,
            title="Select COCO Images Root",
            initial_dir=str(coco_json_path.parent),
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return

        selected_images_root = dialog.selected_directory()
        if not selected_images_root:
            return

        images_root = Path(selected_images_root)

        worker = CocoImportWorker(project.path, coco_json_path, images_root)
        self.importStarted.emit()
        run_import_worker(
            self._window,
            self._runtime_jobs,
            worker,
            self.on_job_completed,
            self.on_job_failed,
        )
