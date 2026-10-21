from __future__ import annotations

from typing import Any

from PySide6.QtGui import QStandardItem, QStandardItemModel
from PySide6.QtWidgets import QMessageBox, QWidget

from visverity.oxen.oxen_exceptions import OxenException
from visverity.oxen.oxen_manager import OxenManager, OxenStatusSnapshot
from visverity.oxen.ui_oxen_widget import Ui_OxenController
from visverity.projects.index_archive_worker import ProjectIndexArchiveWorker
from visverity.projects.project import Project
from visverity.services.app_services import AppServices
from visverity.services.runtime_jobs import run_tracked_worker_with_progress
from visverity.state.app_state import AppState


class OxenController(QWidget):
    """Wraps the Oxen commit/staging UI for use as a tab page in MediaDockController."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ui = Ui_OxenController()
        self.ui.setupUi(self)
        self._services: AppServices | None = None
        self._app_state: AppState | None = None
        self._wired = False

    def bind_and_wire(self, services: AppServices, app_state: AppState) -> None:
        self._services = services
        self._app_state = app_state
        if self._wired:
            return
        self.ui.commitPushButton.clicked.connect(self._on_commit_clicked)
        services.oxen_manager.oxenSnapshotChanged.connect(self._on_snapshot_changed)
        services.project_controller.activeProjectChanged.connect(self._on_active_project_changed)
        self._wired = True

    def showEvent(self, event):
        super().showEvent(event)
        # Refresh the Oxen status snapshot whenever this tab becomes visible.
        self._require_services().oxen_manager.refresh_oxen_snapshot()


    def _on_active_project_changed(self, project: Project | None) -> None:
        if project is None:
            self.ui.statusTreeView.setModel(None)
            return
        self._require_services().oxen_manager.refresh_oxen_snapshot()

    def _on_commit_clicked(self) -> None:
        services = self._require_services()
        app_state = self._require_app_state()
        project = app_state.project.current_project
        message = self.ui.messageLineEdit.text().strip()
        if not message or project is None:
            return

        # The CSVs under metadata/ are the versioned source of truth, so refresh them before staging.
        self.ui.commitPushButton.setEnabled(False)
        run_tracked_worker_with_progress(
            window=services.window,
            runtime_jobs=services.runtime_jobs,
            worker=ProjectIndexArchiveWorker(project),
            category="oxen_commit",
            on_finished=lambda _payload: self._commit_after_archive(project, message),
            on_failed=self._on_archive_failed,
            title="Commit",
            preparing_message="Exporting project index before commit...",
            canceling_message="Canceling commit...",
        )

    def _on_archive_failed(self, error: str) -> None:
        self.ui.commitPushButton.setEnabled(True)
        QMessageBox.warning(self, "Commit", f"Commit not performed. Project index export failed:\n{error}")

    def _commit_after_archive(self, project: Project, message: str) -> None:
        oxen_manager = self._require_services().oxen_manager
        try:
            oxen_manager.add(project.media_dir)
            oxen_manager.add(project.annotations_dir)
            oxen_manager.add(project.metadata_dir)
            oxen_manager.commit(message)
        except OxenException as exc:
            QMessageBox.warning(self, exc.title, exc.user_message)
            return
        finally:
            self.ui.commitPushButton.setEnabled(True)
        self.ui.messageLineEdit.clear()
        self._require_services().window.statusBar().showMessage(f"Committed: {message}", 5000)

    def _on_snapshot_changed(self, snapshot: OxenStatusSnapshot) -> None:
        model = QStandardItemModel(self)
        model.setHorizontalHeaderLabels(["Status"])
        categories = (
            ("Added", snapshot.added),
            ("Removed", snapshot.removed),
            ("Modified", snapshot.modified),
            ("Untracked", snapshot.untracked),
        )
        for label, paths in categories:
            category_item = QStandardItem(f"{label} ({len(paths)})")
            category_item.setEditable(False)
            for path in paths:
                path_item = QStandardItem(str(path))
                path_item.setEditable(False)
                category_item.appendRow(path_item)
            model.appendRow(category_item)
        self.ui.statusTreeView.setModel(model)

    def capture_view_state(self) -> dict[str, Any]:
        # TODO: capture in-progress commit message / expanded tree state for restore on segment switch-back.
        return {}

    def restore_view_state(self, state: dict[str, Any]) -> None:
        # TODO: re-apply commit message / expanded tree state captured by capture_view_state().
        pass

    def _require_services(self) -> AppServices:
        if self._services is None:
            raise RuntimeError("OxenController is not bound to services")
        return self._services

    def _require_app_state(self) -> AppState:
        if self._app_state is None:
            raise RuntimeError("OxenController is not bound to app state")
        return self._app_state
