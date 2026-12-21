from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QVBoxLayout,
    QWidget,
)

from visverity.exporters.coco import (
    CocoExportTask,
    CocoExportTaskDiscoveryWorker,
    CocoExportWorker,
)
from visverity.exporters.export_controller import run_export_worker
from visverity.dataset.domain import DatasetQuery
from visverity.dataset.project_workspace_dataset_provider import (
    ProjectWorkspaceDatasetProvider,
)
from visverity.projects.project import Project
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


_TASK_LABELS = {
    CocoExportTask.BOXES: "Bounding boxes",
    CocoExportTask.SEGMENTATION: "Segmentation",
    CocoExportTask.KEYPOINTS: "Keypoints",
    CocoExportTask.CAPTIONS: "Captions",
}


class ExportWizardDialog(QDialog):
    """Choose an export format."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Export Wizard")
        self.setMinimumWidth(420)

        layout = QFormLayout(self)
        formats = QWidget(self)
        formats_layout = QVBoxLayout(formats)
        formats_layout.setContentsMargins(0, 0, 0, 0)
        self._coco_radio = QRadioButton("COCO dataset")
        self._coco_radio.setChecked(True)
        formats_layout.addWidget(self._coco_radio)
        layout.addRow("Export format:", formats)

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
    def export_format(self) -> str:
        if self._coco_radio.isChecked():
            return "coco"
        raise RuntimeError("No export format is selected.")


class CocoExportOptionsDialog(QDialog):
    """Collect COCO export options in a single dialog."""

    def __init__(
        self,
        project_name: str,
        default_root: Path,
        tasks: list[CocoExportTask],
        parent=None,
        *,
        all_count: int,
        view_count: int | None,
        view_tasks: list[CocoExportTask],
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("COCO Export Options")
        self.setMinimumWidth(560)

        layout = QFormLayout(self)

        self._all_tasks = tasks
        self._view_tasks = view_tasks
        scope_widget = QWidget(self)
        scope_layout = QVBoxLayout(scope_widget)
        scope_layout.setContentsMargins(0, 0, 0, 0)
        self._all_radio = QRadioButton(f"All active images ({all_count})")
        self._all_radio.setChecked(True)
        self._view_radio = QRadioButton(
            f"Current filtered view ({view_count})"
            if view_count is not None
            else "Current filtered view (unavailable for this dataset)"
        )
        self._view_radio.setEnabled(view_count is not None)
        self._view_radio.setToolTip(
            "Deleted images are excluded. Counts are before the empty-image option."
            if view_count is not None
            else "Exporting extension-provided views is not supported."
        )
        scope_layout.addWidget(self._all_radio)
        scope_layout.addWidget(self._view_radio)
        layout.addRow("Images:", scope_widget)
        layout.addRow(QLabel("Counts exclude deleted images and include empty images."))

        self._task_combo = QComboBox(self)
        self._populate_tasks(tasks)
        self._view_radio.toggled.connect(self._scope_changed)
        layout.addRow("Task:", self._task_combo)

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

        self._exclude_empty_checkbox = QCheckBox(
            "Exclude images without annotations for this task", self
        )
        layout.addRow("", self._exclude_empty_checkbox)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        ok_button = buttons.button(QDialogButtonBox.StandardButton.Ok)
        if ok_button is not None:
            ok_button.setText("Export")
        buttons.accepted.connect(self._accept_with_validation)
        buttons.rejected.connect(self.reject)
        layout.addRow(buttons)

    def _populate_tasks(self, tasks: list[CocoExportTask]) -> None:
        self._task_combo.clear()
        if len(tasks) != 1:
            self._task_combo.addItem(
                "Select a task" if tasks else "No supported tasks in this scope", None
            )
        for task in tasks:
            self._task_combo.addItem(_TASK_LABELS[task], task.value)

    def _scope_changed(self, current_view: bool) -> None:
        self._populate_tasks(self._view_tasks if current_view else self._all_tasks)

    def _browse_location(self) -> None:
        selected = QFileDialog.getExistingDirectory(
            self,
            "Select Export Location",
            self._location_edit.text().strip() or str(Path.home()),
        )
        if selected:
            self._location_edit.setText(selected)

    def _accept_with_validation(self) -> None:
        if self._task_combo.currentData() is None:
            QMessageBox.warning(self, "Export", "Choose an export task.")
            return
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

    @property
    def exclude_empty(self) -> bool:
        return self._exclude_empty_checkbox.isChecked()

    @property
    def current_view(self) -> bool:
        return self._view_radio.isChecked()

    @property
    def task(self) -> CocoExportTask:
        return CocoExportTask(self._task_combo.currentData())


def _on_coco_export_finished(
    window: QMainWindow,
    payload: dict[str, Any],
) -> None:
    exported_images = int(payload.get("exported_images", 0))
    copied_images = int(payload.get("copied_images", 0))
    canceled = bool(payload.get("canceled", False))
    output_path = str(payload.get("output_path", ""))
    dataset_path = str(payload.get("dataset_path", ""))
    include_images = bool(payload.get("include_images", False))

    if canceled:
        if payload.get("json_written") is True:
            message = (
                f"Export canceled. The annotations file contains {exported_images} "
                "images."
            )
            if include_images:
                message += f" Images copied: {copied_images}."
            message += f"\n\nPartial output may exist in {dataset_path}."
        elif payload.get("output_started") is True:
            message = f"Export canceled. Partial output may exist in {dataset_path}."
        else:
            message = "Export canceled. No output was written."
        QMessageBox.information(window, "Export Canceled", message)
        return

    annotated_images = int(payload.get("annotated_images", 0))
    message = (
        f"Export complete.\n\n"
        f"Images: {exported_images}\n"
        f"Images with annotations: {annotated_images}\n"
        f"Annotations file: {output_path}"
    )
    if include_images:
        message += f"\nImages copied: {copied_images}\nDataset folder: {dataset_path}"
    QMessageBox.information(window, "Export Complete", message)


def _export_coco_dataset(
    window: QMainWindow,
    app_state: AppState,
    runtime_jobs: RuntimeJobsService,
    project: Project,
) -> None:
    view = app_state.workspace_dataset_view
    provider = view.provider
    query = (
        view.active_query
        if type(provider) is ProjectWorkspaceDatasetProvider
        and provider.project is project
        else None
    )

    def tasks_discovered(payload: dict[str, Any]) -> None:
        if payload.get("canceled") is True:
            return
        raw_tasks = payload.get("tasks")
        raw_view_tasks = payload.get("view_tasks")
        all_count = payload.get("all_count")
        view_count = payload.get("view_count")
        if (
            not isinstance(raw_tasks, list)
            or not isinstance(raw_view_tasks, list)
            or not isinstance(all_count, int)
            or (query is not None and not isinstance(view_count, int))
            or (query is None and view_count is not None)
        ):
            QMessageBox.critical(window, "Export", "Invalid export task list.")
            return
        try:
            tasks = [CocoExportTask(value) for value in raw_tasks]
            view_tasks = [CocoExportTask(value) for value in raw_view_tasks]
        except (ValueError, TypeError):
            QMessageBox.critical(window, "Export", "Invalid export task list.")
            return
        if app_state.project.current_project is not project:
            QMessageBox.warning(
                window, "Export", "The active project changed before export."
            )
            return
        if not tasks:
            QMessageBox.information(
                window, "Export", "No supported annotations are available to export."
            )
            return
        _show_coco_export_options(
            window,
            app_state,
            runtime_jobs,
            project,
            tasks,
            query,
            provider,
            all_count,
            view_count,
            view_tasks,
        )

    run_export_worker(
        window,
        runtime_jobs,
        CocoExportTaskDiscoveryWorker(project, query),
        tasks_discovered,
    )


def _show_coco_export_options(
    window: QMainWindow,
    app_state: AppState,
    runtime_jobs: RuntimeJobsService,
    project: Project,
    tasks: list[CocoExportTask],
    query: DatasetQuery | None,
    provider: object,
    all_count: int,
    view_count: int | None,
    view_tasks: list[CocoExportTask],
) -> None:
    options_dialog = CocoExportOptionsDialog(
        project.name,
        Path.home(),
        tasks,
        window,
        all_count=all_count,
        view_count=view_count,
        view_tasks=view_tasks,
    )
    if options_dialog.exec() != QDialog.DialogCode.Accepted:
        return
    if app_state.project.current_project is not project:
        QMessageBox.warning(
            window, "Export", "The active project changed before the export started."
        )
        return

    if options_dialog.current_view and (
        query is None
        or app_state.workspace_dataset_view.provider is not provider
        or app_state.workspace_dataset_view.active_query != query
    ):
        QMessageBox.warning(
            window, "Export", "The current view changed. Please start the export again."
        )
        return

    worker = CocoExportWorker(
        project,
        Path(options_dialog.export_root_text),
        options_dialog.dataset_folder_name,
        options_dialog.annotations_file_name,
        options_dialog.include_images,
        task=options_dialog.task,
        exclude_empty=options_dialog.exclude_empty,
        query=query if options_dialog.current_view else None,
    )
    run_export_worker(
        window,
        runtime_jobs,
        worker,
        lambda result: _on_coco_export_finished(window, result),
    )


def run_export_wizard(
    window: QMainWindow,
    app_state: AppState,
    *,
    runtime_jobs: RuntimeJobsService,
) -> None:
    project = app_state.project.current_project
    if project is None:
        QMessageBox.information(window, "Export", "Open or create a project first.")
        return
    dialog = ExportWizardDialog(window)
    if dialog.exec() != QDialog.DialogCode.Accepted:
        return
    if app_state.project.current_project is not project:
        QMessageBox.warning(
            window, "Export", "The active project changed before export."
        )
        return
    if dialog.export_format == "coco":
        _export_coco_dataset(window, app_state, runtime_jobs, project)
        return
    QMessageBox.critical(
        window, "Export", f"Unsupported export format: {dialog.export_format}"
    )
