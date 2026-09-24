from __future__ import annotations

from typing import Any

from PySide6.QtGui import QStandardItem, QStandardItemModel
from PySide6.QtWidgets import QMessageBox, QWidget

from visverity.oxen.oxen_exceptions import OxenException
from visverity.oxen.oxen_manager import OxenManager, OxenStatusSnapshot
from visverity.oxen.ui_oxen_widget import Ui_OxenController
from visverity.projects.project import Project
from visverity.services.app_services import AppServices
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
        oxen_manager = services.oxen_manager
        try:
            oxen_manager.add(project.media_dir)
            oxen_manager.add(project.annotations_dir)
            oxen_manager.add(project.metadata_dir)
            oxen_manager.commit(message)
        except OxenException as exc:
            QMessageBox.warning(self, exc.title, exc.user_message)
            return
        self.ui.messageLineEdit.clear()
        oxen_manager.refresh_oxen_snapshot()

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
