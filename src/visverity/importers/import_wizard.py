from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtWidgets import (
    QFileDialog,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QRadioButton,
    QVBoxLayout,
    QWidget,
)
from PySide6.QtCore import QObject, Signal

from visverity.importers.coco import CocoImportWorker
from visverity.importers.base import DatasetSplit
from visverity.importers.import_controller import run_import_worker
from visverity.importers.raw import RawImportWorker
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
        self._raw_images_radio.setChecked(True)

        source_widget = QWidget(self)
        source_layout = QVBoxLayout(source_widget)
        source_layout.setContentsMargins(0, 0, 0, 0)
        source_layout.addWidget(self._raw_images_radio)
        source_layout.addWidget(self._coco_radio)
        layout.addRow("Import source:", source_widget)

        storage_widget = QWidget(self)
        storage_layout = QVBoxLayout(storage_widget)
        storage_layout.setContentsMargins(0, 0, 0, 0)
        self._link_radio = QRadioButton("Link to images")
        self._copy_radio = QRadioButton("Copy images into project folder")
        self._link_radio.setChecked(True)
        storage_layout.addWidget(self._link_radio)
        storage_layout.addWidget(self._copy_radio)
        layout.addRow("Image storage:", storage_widget)

        split_widget = QWidget(self)
        split_layout = QVBoxLayout(split_widget)
        split_layout.setContentsMargins(0, 0, 0, 0)
        self._split_radios: dict[DatasetSplit | None, QRadioButton] = {
            None: QRadioButton("None"),
            "train": QRadioButton("Train"),
            "test": QRadioButton("Test"),
            "val": QRadioButton("Validate"),
        }
        for radio in self._split_radios.values():
            split_layout.addWidget(radio)
        self._split_radios[None].setChecked(True)
        layout.addRow("Dataset split:", split_widget)

        self.guidance = QLabel()
        self.guidance.setWordWrap(True)
        layout.addRow(self.guidance)

        self._coco_radio.toggled.connect(self._update_guidance_text)
        for radio in self._split_radios.values():
            radio.toggled.connect(self._update_guidance_text)
        self._update_guidance_text()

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
        return "coco" if self._coco_radio.isChecked() else "raw_images"

    @property
    def copy_media(self) -> bool:
        return self._copy_radio.isChecked()

    @property
    def split(self) -> DatasetSplit | None:
        for split, radio in self._split_radios.items():
            if radio.isChecked():
                return split
        raise RuntimeError("No dataset split option is selected.")

    def _update_guidance_text(self) -> None:
        self.guidance.setText(
            "Select the folder containing your images. "
            "Images in nested folders are included."
        )


class DirectorySelectionDialog(QDialog):
    """Simple dialog wrapper for selecting a directory."""

    def __init__(
        self,
        parent=None,
        title: str = "Select Folder",
        initial_dir: str | None = None,
        accept_label: str | None = None,
    ) -> None:
        super().__init__(parent)
        self._selected_directory = ""
        self._title = title
        self._initial_dir = initial_dir if initial_dir else str(Path.home())
        self._accept_label = accept_label
        self._parent = parent

    def exec(self) -> int:
        dialog = QFileDialog(self._parent, self._title, self._initial_dir)
        dialog.setFileMode(QFileDialog.FileMode.Directory)
        dialog.setOption(QFileDialog.Option.ShowDirsOnly)
        if self._accept_label is not None:
            dialog.setLabelText(QFileDialog.DialogLabel.Accept, self._accept_label)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return QDialog.DialogCode.Rejected
        selected_files = dialog.selectedFiles()
        if not selected_files or not selected_files[0]:
            return QDialog.DialogCode.Rejected

        self._selected_directory = selected_files[0]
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
            self._import_coco_dataset(copy_media=dialog.copy_media, split=dialog.split)
            return
        self._import_raw_images(copy_media=dialog.copy_media, split=dialog.split)

    def _select_image_folder(
        self, *, split: DatasetSplit | None, initial_dir: Path
    ) -> Path | None:
        label = "Select Images Folder"
        dialog = DirectorySelectionDialog(
            self._window,
            title=label,
            initial_dir=str(initial_dir),
            accept_label=label,
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return None
        selected = dialog.selected_directory()
        return Path(selected) if selected else None

    def _import_raw_images(
        self, *, copy_media: bool, split: DatasetSplit | None = None
    ) -> None:
        self._import_type = "raw_images"
        project = app_state.project.current_project
        if project is None:
            QMessageBox.information(
                self._window, "Import", "Open or create a project first."
            )
            return

        source_root = self._select_image_folder(split=split, initial_dir=Path.home())
        if source_root is None:
            return

        worker = RawImportWorker(
            project, source_root, copy_media=copy_media, split=split
        )
        self.importStarted.emit()
        run_import_worker(
            self._window,
            self._runtime_jobs,
            worker,
            self.on_job_completed,
            self.on_job_failed,
        )

    def _import_coco_dataset(
        self, *, copy_media: bool, split: DatasetSplit | None = None
    ) -> None:
        self._import_type = "coco"
        project = app_state.project.current_project
        if project is None:
            QMessageBox.information(
                self._window, "Import", "Open or create a project first."
            )
            return

        annotation_dialog = QFileDialog(
            self._window,
            "Select COCO Annotations JSON",
            str(Path.home()),
            "JSON Files (*.json)",
        )
        annotation_dialog.setFileMode(QFileDialog.FileMode.ExistingFile)
        annotation_dialog.setAcceptMode(QFileDialog.AcceptMode.AcceptOpen)
        annotation_dialog.setLabelText(
            QFileDialog.DialogLabel.Accept, "Select COCO JSON"
        )
        if annotation_dialog.exec() != QDialog.DialogCode.Accepted:
            return
        selected_files = annotation_dialog.selectedFiles()
        if not selected_files or not selected_files[0]:
            self.importFailed.emit("No COCO annotations file was selected.")
            return
        coco_json_path = Path(selected_files[0])

        images_root = self._select_image_folder(
            split=split, initial_dir=coco_json_path.parent
        )
        if images_root is None:
            return

        worker = CocoImportWorker(
            project,
            coco_json_path,
            images_root,
            copy_media=copy_media,
            split=split,
        )
        self.importStarted.emit()
        run_import_worker(
            self._window,
            self._runtime_jobs,
            worker,
            self.on_job_completed,
            self.on_job_failed,
        )
