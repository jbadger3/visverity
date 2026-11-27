from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QInputDialog,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QWidget,
)

from visverity.exporters.coco import CocoExportWorker
from visverity.exporters.voc import VOC_EXPORT_NOTICE, VocExportWorker
from visverity.exporters.export_controller import run_export_worker
from visverity.state.app_state import AppState
from visverity.services.runtime_jobs import RuntimeJobsService


def _is_simple_relative_name(value: str) -> bool:
    name = value.strip()
    if not name:
        return False
    as_path = Path(name)
    if as_path.is_absolute():
        return False
    return all(part not in ("", ".", "..") for part in as_path.parts)


class CocoExportOptionsDialog(QDialog):
    """Collect COCO export options in a single dialog."""

    def __init__(self, project_name: str, default_root: Path, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("COCO Export Options")
        self.setMinimumWidth(560)

        layout = QFormLayout(self)

        location_widget = QWidget(self)
        location_layout = QHBoxLayout(location_widget)
        location_layout.setContentsMargins(0, 0, 0, 0)
        self._location_edit = QLineEdit(str(default_root), location_widget)
        browse_button = QPushButton("Browse...", location_widget)
        browse_button.clicked.connect(self._browse_location)
        location_layout.addWidget(self._location_edit)
        location_layout.addWidget(browse_button)
        layout.addRow("Export location:", location_widget)

        self._dataset_folder_edit = QLineEdit(f"{project_name}_coco", self)
        layout.addRow("Dataset folder:", self._dataset_folder_edit)

        self._annotations_name_edit = QLineEdit("annotations.json", self)
        layout.addRow("Annotations file:", self._annotations_name_edit)

        self._include_images_checkbox = QCheckBox("Include images in export", self)
        self._include_images_checkbox.setChecked(False)
        layout.addRow("", self._include_images_checkbox)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        ok_button = buttons.button(QDialogButtonBox.StandardButton.Ok)
        if ok_button is not None:
            ok_button.setText("Export")
        buttons.accepted.connect(self._accept_with_validation)
        buttons.rejected.connect(self.reject)
        layout.addRow(buttons)

    def _browse_location(self) -> None:
        selected = QFileDialog.getExistingDirectory(
            self,
            "Select Export Location",
            self._location_edit.text().strip() or str(Path.home()),
        )
        if selected:
            self._location_edit.setText(selected)

    def _accept_with_validation(self) -> None:
        if not self.export_root_text:
            QMessageBox.warning(self, "Export", "Choose an export location.")
            return
        if not _is_simple_relative_name(self.dataset_folder_name):
            QMessageBox.warning(
                self,
                "Export",
                "Enter a valid dataset folder name (no absolute paths or '..').",
            )
            return
        if not _is_simple_relative_name(self.annotations_file_name):
            QMessageBox.warning(
                self,
                "Export",
                "Enter a valid annotations filename (no absolute paths or '..').",
            )
            return
        self.accept()

    @property
    def export_root_text(self) -> str:
        return self._location_edit.text().strip()

    @property
    def dataset_folder_name(self) -> str:
        return self._dataset_folder_edit.text().strip()

    @property
    def annotations_file_name(self) -> str:
        return self._annotations_name_edit.text().strip()

    @property
    def include_images(self) -> bool:
        return self._include_images_checkbox.isChecked()


def _on_coco_export_finished(
    window: QMainWindow,
    payload: dict[str, Any],
) -> None:
    exported_images = int(payload.get("exported_images", 0))
    exported_annotations = int(payload.get("exported_annotations", 0))
    copied_images = int(payload.get("copied_images", 0))
    canceled = bool(payload.get("canceled", False))
    output_path = str(payload.get("output_path", ""))
    dataset_path = str(payload.get("dataset_path", ""))
    include_images = bool(payload.get("include_images", False))

    if canceled:
        window.statusBar().showMessage(
            (
                f"Export canceled. Prepared {exported_images} images and "
                f"{exported_annotations} annotations."
            ),
            10000,
        )
        return

    window.statusBar().showMessage(
        (
            f"Export complete. Wrote {exported_images} images and "
            f"{exported_annotations} annotations to {output_path}"
            + (
                f" (copied {copied_images} images to {dataset_path})"
                if include_images
                else ""
            )
        ),
        12000,
    )


def _export_coco_dataset(
    window: QMainWindow,
    app_state: AppState,
    runtime_jobs: RuntimeJobsService,
) -> None:
    project = app_state.project.current_project
    if project is None:
        QMessageBox.information(window, "Export", "Open or create a project first.")
        return

    options_dialog = CocoExportOptionsDialog(
        project.name,
        project.path,
        window,
    )
    if options_dialog.exec() != QDialog.DialogCode.Accepted:
        return

    export_root = Path(options_dialog.export_root_text)

    worker = CocoExportWorker(
        project.path,
        export_root,
        options_dialog.dataset_folder_name,
        options_dialog.annotations_file_name,
        options_dialog.include_images,
    )
    run_export_worker(
        window,
        runtime_jobs,
        worker,
        lambda payload: _on_coco_export_finished(window, payload),
    )


def run_export_wizard(
    window: QMainWindow,
    app_state: AppState,
    *,
    runtime_jobs: RuntimeJobsService,
) -> None:
    if app_state.project.current_project is None:
        QMessageBox.information(window, "Export", "Open or create a project first.")
        return
    format_name, accepted = QInputDialog.getItem(
        window, "Export Dataset", "Format:", ["COCO", "Pascal VOC"], 0, False
    )
    if not accepted:
        return
    if format_name == "COCO":
        _export_coco_dataset(window, app_state, runtime_jobs)
    else:
        _export_voc_dataset(window, app_state, runtime_jobs)


def _export_voc_dataset(
    window: QMainWindow,
    app_state: AppState,
    runtime_jobs: RuntimeJobsService,
) -> None:
    project = app_state.project.current_project
    if project is None:
        return
    if (
        QMessageBox.warning(
            window,
            "Pascal VOC export",
            "Pascal VOC detection XML stores bounding boxes, not instance masks, "
            "keypoints, captions or image classifications. "
            f"{VOC_EXPORT_NOTICE} Unsupported or invalid annotations are rejected "
            "rather than discarded. Continue?",
            QMessageBox.StandardButton.Ok | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        != QMessageBox.StandardButton.Ok
    ):
        return
    root = QFileDialog.getExistingDirectory(
        window, "Select Export Location (outside project)", str(project.path.parent)
    )
    if not root:
        return
    name, accepted = QInputDialog.getText(
        window, "Pascal VOC export", "New dataset folder:", text=f"{project.name}_voc"
    )
    if not accepted:
        return
    if not _is_simple_relative_name(name) or Path(name).name != name:
        QMessageBox.warning(window, "Export", "Enter a single valid folder name.")
        return
    worker = VocExportWorker(project.path, Path(root) / name)
    run_export_worker(
        window,
        runtime_jobs,
        worker,
        lambda payload: _on_coco_export_finished(window, payload),
    )
