from __future__ import annotations

from typing import Any, Callable
from pathlib import Path

from PySide6.QtCore import Slot
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QDialogButtonBox,
    QMainWindow,
    QPlainTextEdit,
    QVBoxLayout,
)

from visverity.services.runtime_jobs import (
    RuntimeJobsService,
    SignalWorker,
    run_tracked_worker_with_progress,
)
from visverity.importers.base import ImportWorkerBase
from visverity.projects.project import ProjectAccessError


class _ImportJob(SignalWorker):
    def __init__(self, worker, manager, window=None):
        super().__init__(cancelable=False)
        self._worker = worker
        self._manager = manager
        self._window = window
        self._payload = {}
        self._targets = iter(())
        self._target_count = 0
        self._completed_targets = 0
        if window is not None:
            worker.duplicate_confirmation_enabled = True
            worker.duplicateSourcesFound.connect(self._confirm_duplicates)

    @Slot(object)
    def _confirm_duplicates(self, paths: list[str]) -> None:
        try:
            dialog = QDialog(QApplication.activeModalWidget() or self._window)
            dialog.setWindowTitle(
                "Some image files are already included in this import or project."
            )
            dialog.resize(640, 300)
            dialog.setMaximumWidth(720)
            layout = QVBoxLayout(dialog)
            path_list = QPlainTextEdit(dialog)
            path_list.setAccessibleName("Duplicate image paths")
            path_list.setReadOnly(True)
            path_list.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
            path_list.setFixedHeight(220)
            path_list.setPlainText("\n".join(paths))
            layout.addWidget(path_list)
            buttons = QDialogButtonBox(dialog)
            buttons.addButton(
                "Import anyway", QDialogButtonBox.ButtonRole.AcceptRole
            )
            buttons.addButton(QDialogButtonBox.StandardButton.Cancel)
            buttons.accepted.connect(dialog.accept)
            buttons.rejected.connect(dialog.reject)
            layout.addWidget(buttons)
            accepted = dialog.exec() == QDialog.DialogCode.Accepted
        except Exception:
            self._worker.respond_to_duplicates(False)
            raise
        self._worker.respond_to_duplicates(accepted)

    def run(self):
        self.progress.emit(0, 0, "Importing files and annotations...")
        self.run_local(
            self._worker, on_finished=self._prepared, on_failed=self.failed.emit
        )

    def _prepared(self, payload):
        self._payload = payload
        if payload.get("canceled"):
            self.finished.emit(payload)
            return
        if self._manager is None:
            self.progress.emit(0, 0, "Import complete.")
            self.finished.emit(payload)
            return
        targets = payload.pop("oxen_stage_paths", [])
        self._targets = iter(targets)
        self._target_count = len(targets)
        if self._manager.active_repo_path is None:
            self._staging_failed("The Oxen repository is unavailable.")
            return
        if self._manager.active_repo_path != Path(payload["project_path"]).resolve():
            self._staging_failed("The active repository changed during import.")
            return
        if not getattr(self._manager, "repository_ready", True):
            self._staging_failed("The Oxen repository is unavailable.")
            return
        self._stage_next({})

    def _stage_next(self, result):
        target = next(self._targets, None)
        if target is None:
            self._payload["oxen_staged"] = True
            self.progress.emit(
                0,
                0,
                f"Import complete. {self._completed_targets} of {self._target_count} staging targets completed.",
            )
            self.finished.emit(self._payload)
            return
        try:
            display_path = (
                Path(target).relative_to(self._payload["project_path"]).as_posix()
            )
        except ValueError:
            display_path = Path(target).name
        self.progress.emit(
            0,
            0,
            f"Staging {display_path} with Oxen...\n"
            f"{self._completed_targets} of {self._target_count} staging targets completed.",
        )
        self._manager.request(
            "add",
            {"path": target},
            on_finished=self._target_completed,
            on_failed=self._staging_failed,
            on_output=lambda text: self.output.emit("stderr", text),
        )

    def _target_completed(self, result):
        self._completed_targets += 1
        self._stage_next(result)

    def _staging_failed(self, message):
        self.failed.emit(
            f"Files were imported, but staging did not finish.\n"
            f"{self._completed_targets} of {self._target_count} staging targets completed. "
            f"Some files may be partially staged.\n{message}"
        )


def run_import_worker(
    window: QMainWindow,
    runtime_jobs: RuntimeJobsService,
    worker: ImportWorkerBase,
    on_finished: Callable[[dict[str, Any]], None],
    on_failed: Callable[[str], None],
) -> None:
    services = getattr(window, "_require_services")()
    project = services.app_state.project.current_project
    if project is None:
        on_failed("Open or create a project first.")
        return
    if worker.project is not project:
        on_failed("The active project changed before the import started.")
        return
    try:
        project.require_editable()
    except ProjectAccessError as exc:
        on_failed(str(exc))
        return
    worker.stage_with_oxen = (project.path / ".oxen").is_dir()
    worker.cancelable = False
    run_tracked_worker_with_progress(
        window=window,
        runtime_jobs=runtime_jobs,
        worker=_ImportJob(
            worker, services.oxen_manager if worker.stage_with_oxen else None, window
        ),
        category="import",
        on_finished=on_finished,
        on_failed=on_failed,
        title="Import",
        preparing_message="Preparing import...",
        canceling_message="Canceling import...",
        show_output_panel=True,
    )
