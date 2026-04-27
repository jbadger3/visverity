from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from PySide6.QtWidgets import (
    QCheckBox,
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

from simplylabel.importers.coco import CocoImportWorker
from simplylabel.importers.import_controller import _run_import_worker
from simplylabel.importers.raw import RawImportWorker
from simplylabel.state import AppState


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

        self._copy_checkbox = QCheckBox("Copy images into project")
        self._copy_checkbox.setChecked(False)
        layout.addRow(self._copy_checkbox)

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
    def should_copy_images(self) -> bool:
        return self._copy_checkbox.isChecked()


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

    def should_copy_images(self) -> bool:
        return self._copy_checkbox.isChecked() if self._copy_checkbox else False


def _on_raw_import_finished(
    window: QMainWindow,
    app_state: AppState,
    payload: dict[str, Any],
    ensure_image_list_controller: Callable[[QMainWindow, AppState], Any],
    update_selected_image: Callable[[QMainWindow, AppState, Path | None], None],
    refresh_annotation_visibility: Callable[[QMainWindow, AppState], None],
) -> None:
    project = app_state.current_project
    if project is None:
        return

    counts = payload.get("counts", {})
    total_assets = int(payload.get("total_assets", 0))
    imported_count = int(payload.get("imported_count", 0))
    copied_count = int(payload.get("copied_count", 0))
    referenced_count = int(payload.get("referenced_count", 0))
    canceled = bool(payload.get("canceled", False))
    prefix = "Import canceled. " if canceled else "Import complete. "

    window.statusBar().showMessage(
        (
            f"{prefix}Processed {imported_count} images "
            f"({referenced_count} referenced, {copied_count} copied). "
            f"Total assets: {total_assets}, Unstarted: {counts.get('unstarted', 0)}, "
            f"Done: {counts.get('done', 0)}"
        ),
        12000,
    )

    ensure_image_list_controller(window, app_state).set_project(project)
    refresh_annotation_visibility(window, app_state)


def _on_coco_import_finished(
    window: QMainWindow,
    app_state: AppState,
    payload: dict[str, Any],
    set_categories_in_state: Callable[[QMainWindow, AppState, list[dict[str, Any]]], None],
    set_modalities_in_state: Callable[[QMainWindow, AppState, list[str]], None],
    ensure_image_list_controller: Callable[[QMainWindow, AppState], Any],
    update_selected_image: Callable[[QMainWindow, AppState, Path | None], None],
    refresh_annotation_visibility: Callable[[QMainWindow, AppState], None],
) -> None:
    project = app_state.current_project
    if project is None:
        return

    project.load_metadata()

    imported_categories = payload.get("categories", [])
    if isinstance(imported_categories, list):
        project.categories = [item for item in imported_categories if isinstance(item, dict)]
        set_categories_in_state(window, app_state, project.categories)

    set_modalities_in_state(window, app_state, project.modalities)

    counts = payload.get("counts", {})
    total_assets = int(payload.get("total_assets", 0))
    imported_count = int(payload.get("imported_count", 0))
    copied_count = int(payload.get("copied_count", 0))
    referenced_count = int(payload.get("referenced_count", 0))
    missing_count = int(payload.get("missing_count", 0))
    canceled = bool(payload.get("canceled", False))
    prefix = "Import canceled. " if canceled else "Import complete. "

    window.statusBar().showMessage(
        (
            f"{prefix}Processed COCO images: {imported_count} "
            f"({referenced_count} referenced, {copied_count} copied, {missing_count} missing). "
            f"Total assets: {total_assets}, Unstarted: {counts.get('unstarted', 0)}, "
            f"Done: {counts.get('done', 0)}"
        ),
        12000,
    )

    ensure_image_list_controller(window, app_state).set_project(project)
    refresh_annotation_visibility(window, app_state)


def _import_raw_images(
    window: QMainWindow,
    app_state: AppState,
    copy_images: bool,
    ensure_image_list_controller: Callable[[QMainWindow, AppState], Any],
    update_selected_image: Callable[[QMainWindow, AppState, Path | None], None],
    refresh_annotation_visibility: Callable[[QMainWindow, AppState], None],
) -> None:
    project = app_state.current_project
    if project is None:
        QMessageBox.information(window, "Import", "Open or create a project first.")
        return

    dialog = DirectorySelectionDialog(
        window,
        title="Select Image Folder to Import",
        initial_dir=str(Path.home()),
    )
    if dialog.exec() != QDialog.DialogCode.Accepted:
        return

    source_dir = dialog.selected_directory()
    if not source_dir:
        return

    source_root = Path(source_dir)

    worker = RawImportWorker(project.path, source_root, copy_images)
    _run_import_worker(
        window,
        worker,
        lambda payload: _on_raw_import_finished(
            window,
            app_state,
            payload,
            ensure_image_list_controller,
            update_selected_image,
            refresh_annotation_visibility,
        ),
    )


def _import_coco_dataset(
    window: QMainWindow,
    app_state: AppState,
    copy_images: bool,
    set_categories_in_state: Callable[[QMainWindow, AppState, list[dict[str, Any]]], None],
    set_modalities_in_state: Callable[[QMainWindow, AppState, list[str]], None],
    ensure_image_list_controller: Callable[[QMainWindow, AppState], Any],
    update_selected_image: Callable[[QMainWindow, AppState, Path | None], None],
    refresh_annotation_visibility: Callable[[QMainWindow, AppState], None],
) -> None:
    project = app_state.current_project
    if project is None:
        QMessageBox.information(window, "Import", "Open or create a project first.")
        return

    annotation_path, _ = QFileDialog.getOpenFileName(
        window,
        "Select COCO Annotations JSON",
        str(Path.home()),
        "JSON Files (*.json)",
    )
    if not annotation_path:
        return

    coco_json_path = Path(annotation_path)

    dialog = DirectorySelectionDialog(
        window,
        title="Select COCO Images Root",
        initial_dir=str(coco_json_path.parent),
    )
    if dialog.exec() != QDialog.DialogCode.Accepted:
        return

    selected_images_root = dialog.selected_directory()
    if not selected_images_root:
        return

    images_root = Path(selected_images_root)

    worker = CocoImportWorker(project.path, coco_json_path, images_root, copy_images)
    _run_import_worker(
        window,
        worker,
        lambda payload: _on_coco_import_finished(
            window,
            app_state,
            payload,
            set_categories_in_state,
            set_modalities_in_state,
            ensure_image_list_controller,
            update_selected_image,
            refresh_annotation_visibility,
        ),
    )


def _run_import_wizard(
    window: QMainWindow,
    app_state: AppState,
    *,
    set_categories_in_state: Callable[[QMainWindow, AppState, list[dict[str, Any]]], None],
    set_modalities_in_state: Callable[[QMainWindow, AppState, list[str]], None],
    ensure_image_list_controller: Callable[[QMainWindow, AppState], Any],
    update_selected_image: Callable[[QMainWindow, AppState, Path | None], None],
    refresh_annotation_visibility: Callable[[QMainWindow, AppState], None],
) -> None:
    dialog = ImportWizardDialog(window)
    if dialog.exec() != QDialog.DialogCode.Accepted:
        return

    copy_images = dialog.should_copy_images

    if dialog.import_type == "coco":
        _import_coco_dataset(
            window,
            app_state,
            copy_images,
            set_categories_in_state,
            set_modalities_in_state,
            ensure_image_list_controller,
            update_selected_image,
            refresh_annotation_visibility,
        )
        return

    _import_raw_images(
        window,
        app_state,
        copy_images,
        ensure_image_list_controller,
        update_selected_image,
        refresh_annotation_visibility,
    )
