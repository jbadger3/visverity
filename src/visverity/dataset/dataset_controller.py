from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import sqlite3
from typing import Any, Callable

from PySide6.QtWidgets import QDialog, QFileDialog, QMenu, QMessageBox
from PySide6.QtCore import QObject, Signal

from visverity.dataset.empty_workspace_dataset_provider import (
    EmptyWorkspaceDatasetProvider,
)
from visverity.dataset.empty_workspace_dataset_writer import EmptyWorkspaceDatasetWriter
from visverity.oxen.oxen_exceptions import OxenNoUserConfiguredError
from visverity.oxen.oxen_manager import OxenManager
from visverity.dataset.folder_dataset_provider import (
    FolderDatasetProvider,
)
from visverity.dataset.folder_dataset_writer import (
    FolderDatasetWriter,
)
from visverity.services.app_services import AppServices
from visverity.dataset.dataset import Dataset, DatasetAccessMode
from visverity.dataset.format_versions import DATASET_FORMAT_VERSION
from visverity.dataset.index_archive_worker import (
    DatasetIndexArchiveWorker,
    DatasetOpenWorker,
)
from visverity.dataset.recent_datasets_controller import RecentDatasetsController
from visverity.ui.dialogs import NewDatasetDialog, OxenUserConfigInputDialog
from visverity.services.runtime_jobs import (
    SignalWorker,
    run_tracked_worker_with_progress,
)


class _CheckoutPreflightJob(SignalWorker):
    """Inspect a checkout without replacing the active repository."""

    def __init__(self, manager: OxenManager, path: Path) -> None:
        super().__init__(cancelable=False)
        self._manager = manager
        self._path = path.resolve()
        self._probe: OxenManager | None = None
        self._result: dict[str, Any] | None = None
        self._error: str | None = None

    def run(self) -> None:
        if self._manager.active_repo_path == self._path:
            if not self._manager.repository_ready:
                self.failed.emit("The active Oxen repository is unavailable.")
                return
            self._manager.is_detached(on_finished=self._checked, on_failed=self._failed)
            return
        self._probe = OxenManager()
        self._probe.open(
            self._path, on_finished=self._probe_opened, on_failed=self._failed
        )

    def _probe_opened(self, _payload: dict[str, Any]) -> None:
        assert self._probe is not None
        self._probe.is_detached(on_finished=self._checked, on_failed=self._failed)

    def _checked(self, payload: dict[str, Any]) -> None:
        if type(payload.get("value")) is not bool:
            self._failed("Oxen returned an invalid checkout state.")
            return
        self._result = payload
        self._retire_probe()

    def _failed(self, message: str) -> None:
        self._error = message or "Oxen did not report a checkout state."
        self._retire_probe()

    def _retire_probe(self) -> None:
        probe = self._probe
        if probe is not None and probe.worker_running:
            probe.workerStopped.connect(self._complete)
            probe.stop_worker()
        else:
            self._complete()

    def _complete(self) -> None:
        probe, self._probe = self._probe, None
        if probe is not None:
            probe.deleteLater()
        if self._error is not None:
            self.failed.emit(self._error)
        else:
            assert self._result is not None
            self.finished.emit(self._result)


@dataclass
class DatasetSaveRequest:
    """Synchronous request to finish pending edits for a dataset."""

    dataset: Dataset
    approved: bool | None = None


class DatasetController(QObject):
    """Coordinates dataset lifecycle actions for the main window."""

    activeDatasetChanged = Signal(object)  # Dataset | None
    oxenTrackingChanged = Signal(object)  # Dataset
    datasetSaveRequested = Signal(object)  # DatasetSaveRequest

    def __init__(self, services: AppServices) -> None:
        super().__init__()
        self._services = services
        self._lifecycle_active = False

    @property
    def services(self) -> AppServices:
        return self._services

    def set_active_dataset(self, dataset: Dataset) -> bool:
        self._ensure_dataset_idle()
        if not self._prepare_dataset_save():
            return False
        self._ensure_dataset_idle()
        self._begin_lifecycle()
        self._release_previous_repository(lambda: self._open_selected_dataset(dataset))
        return True

    def _prepare_dataset_save(self) -> bool:
        dataset = self._services.app_state.dataset.current_dataset
        if dataset is None:
            return True
        request = DatasetSaveRequest(dataset)
        self.datasetSaveRequested.emit(request)
        if request.approved is None:
            raise RuntimeError("Dataset save preparation is not connected.")
        return (
            request.approved
            and self._services.app_state.dataset.current_dataset is dataset
        )

    def _release_previous_repository(self, continuation: Callable[[], None]) -> None:
        manager = self._services.oxen_manager
        if manager.repository_ready:
            manager.close(
                on_finished=lambda payload: continuation(),
                on_failed=self._lifecycle_failed,
            )
        else:
            continuation()

    def _open_selected_dataset(self, dataset: Dataset) -> None:
        if not (dataset.path / ".oxen").is_dir():
            self._activate_dataset(dataset)
            return
        self._services.oxen_manager.open(
            dataset.path,
            on_finished=lambda payload: self._activate_dataset(dataset),
            on_failed=self._lifecycle_failed,
        )

    def _activate_dataset(self, dataset: Dataset) -> None:
        services = self._services
        window = services.window
        app_state = services.app_state
        self._end_lifecycle()
        app_state.workspace_dataset_view.set_provider(
            FolderDatasetProvider(
                dataset=dataset,
            )
        )
        app_state.workspace_dataset_view.set_writer(
            FolderDatasetWriter(
                dataset=dataset,
            )
        )
        app_state.dataset.current_dataset = dataset
        app_state.selection.selected_image_path = None
        app_state.dataset.selected_annotation_path = None
        app_state.dataset.selected_image_info = None
        app_state.dataset.selected_image_annotations = []
        app_state.selection.selected_annotation_keys = []
        app_state.dataset.annotation_visibility = {}
        services.annotation_sync.clear_annotation_render_cache()
        app_state.dataset.is_dirty = False

        index = dataset.get_index()
        counts = index.counts_by_status()
        total = index.summary_stats().total_active_media
        index.close()

        window.setWindowTitle(f"{dataset.name} - {app_state.display_name}")
        window.statusBar().showMessage(
            (
                f"Opened dataset: {dataset.path} "
                f"| Media: {total}, Unstarted: {counts['unstarted']}, Done: {counts['done']}"
            ),
            7000,
        )
        self.activeDatasetChanged.emit(dataset)
        services.recent_datasets.add_dataset(dataset.path)

    def populate_open_recent_menu(self, menu: QMenu) -> None:
        recent_datasets = self._services.recent_datasets
        menu.clear()
        datasets = recent_datasets.get_recent_datasets()

        if not datasets:
            no_recent = menu.addAction("No recent datasets")
            no_recent.setEnabled(False)
            return

        for dataset_path in datasets:
            action = menu.addAction(dataset_path.name)
            action.setToolTip(str(dataset_path))

            def _on_recent_dataset_triggered(
                _checked: bool = False,
                *,
                path: Path = dataset_path,
            ) -> None:
                self.open_dataset_path(path)

            action.triggered.connect(_on_recent_dataset_triggered)

        menu.addSeparator()
        clear_action = menu.addAction("Clear Recent Datasets")
        clear_action.triggered.connect(lambda: self.clear_recent_and_repopulate(menu))

    def clear_recent_and_repopulate(self, menu: QMenu) -> None:
        recent_datasets: RecentDatasetsController = self._services.recent_datasets
        recent_datasets.clear()
        menu.clear()
        no_recent = menu.addAction("No recent datasets")
        no_recent.setEnabled(False)

    def open_dataset_path(self, dataset_path: Path) -> None:
        self._ensure_dataset_idle()
        services = self._services
        window = services.window
        _recent_datasets = services.recent_datasets

        dataset_path = Path(dataset_path)
        candidate = Dataset(path=dataset_path)
        try:
            descriptor_version = candidate.validate_dataset_folder()
        except ValueError as exc:
            QMessageBox.warning(
                window,
                "Open Dataset",
                f"Unable to open dataset:\n{exc}",
            )
            return
        if not self._prepare_dataset_save():
            return
        self._ensure_dataset_idle()
        oxen_path = candidate.path / ".oxen"
        if oxen_path.exists() or oxen_path.is_symlink():
            self._begin_lifecycle()

            def checked(payload: dict[str, Any]) -> None:
                self._end_lifecycle()
                # The descriptor can change while the preflight runs.
                try:
                    version = candidate.validate_dataset_descriptor()
                except ValueError as exc:
                    QMessageBox.warning(
                        window, "Open Dataset", f"Unable to open dataset:\n{exc}"
                    )
                    return
                self._prepare_dataset_open(
                    candidate, version, historical=payload["value"]
                )

            def failed(message: str) -> None:
                self._end_lifecycle()
                QMessageBox.warning(
                    window,
                    "Open Dataset",
                    f"Unable to verify the Oxen checkout state:\n{message}",
                )

            try:
                services.runtime_jobs.submit_worker(
                    worker=_CheckoutPreflightJob(services.oxen_manager, candidate.path),
                    category="dataset_checkout_preflight",
                    on_finished=checked,
                    on_failed=failed,
                )
            except Exception:
                self._end_lifecycle()
                raise
            return
        self._prepare_dataset_open(candidate, descriptor_version)

    def _prepare_dataset_open(
        self,
        candidate: Dataset,
        descriptor_version: int,
        *,
        historical: bool = False,
        decline_opens_read_only: bool = True,
    ) -> None:
        services = self._services
        window = services.window
        dataset_path = candidate.path
        needs_upgrade = not historical and (
            descriptor_version < DATASET_FORMAT_VERSION or candidate.upgrade_pending
        )
        defer_upgrade = False
        if needs_upgrade and not self._confirm_dataset_upgrade(decline_opens_read_only):
            if not decline_opens_read_only:
                return
            needs_upgrade = False
            defer_upgrade = True
        needs_recovery = (
            not historical and not defer_upgrade and not candidate.dataset_index_valid()
        )
        if (
            needs_recovery
            and QMessageBox.question(
                window,
                "Restore Dataset Index",
                "Restore the missing or corrupt index from a temporary update copy "
                "or metadata CSVs and current annotation JSONL? Newer unarchived index-only changes may be "
                "unrecoverable. Files will be validated before replacing the index.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            != QMessageBox.StandardButton.Yes
        ):
            return

        def failed(message: str) -> None:
            self._end_lifecycle()
            if message != "Job canceled by user.":
                QMessageBox.critical(
                    window, "Open Dataset", f"Unable to open dataset:\n{message}"
                )

        def activate(dataset: Dataset) -> None:
            self._end_lifecycle()
            if (
                dataset.access_mode is DatasetAccessMode.EDITABLE
                and (dataset.path / ".oxen").is_dir()
                and not self.require_oxen_user_configured(dataset)
            ):
                return
            if not self.set_active_dataset(dataset):
                return
            if dataset.recovered_class_notice:
                QMessageBox.warning(
                    window, "Recovered Classes", dataset.recovered_class_notice
                )
            if dataset.was_upgraded and (dataset.path / ".oxen").is_dir():
                QMessageBox.information(
                    window,
                    "Dataset Updated",
                    "Commit the dataset update changes to Oxen before switching revisions.",
                )

        if (
            not historical
            and not needs_recovery
            and not needs_upgrade
            and not defer_upgrade
        ):
            try:
                dataset = Dataset.open(dataset_path)
            except (OSError, ValueError, sqlite3.Error) as exc:
                failed(str(exc))
                return
            activate(dataset)
            return

        self._begin_lifecycle()
        try:
            run_tracked_worker_with_progress(
                window=window,
                runtime_jobs=services.runtime_jobs,
                worker=DatasetOpenWorker(
                    str(dataset_path),
                    allow_upgrade=needs_upgrade,
                    allow_recovery=needs_recovery,
                    historical=historical,
                    defer_upgrade=defer_upgrade,
                ),
                category="dataset_open",
                on_finished=lambda payload: activate(payload["dataset"]),
                on_failed=failed,
                title="Loading dataset ..",
                preparing_message=(
                    "Building read-only historical index; tracked files stay unchanged..."
                    if historical
                    else "Opening dataset read-only; tracked files stay unchanged..."
                    if defer_upgrade
                    else "Preparing dataset index..."
                ),
                canceling_message="Canceling dataset loading...",
            )
        except Exception:
            self._end_lifecycle()
            raise

    def _confirm_dataset_upgrade(self, decline_opens_read_only: bool) -> bool:
        message = (
            "VisVerity needs to update this dataset to enable editing. Older versions "
            "of VisVerity won't be able to open it afterward. Update now?"
        )
        if decline_opens_read_only:
            message += "\n\nChoose No to open the dataset read-only."
        return (
            QMessageBox.question(
                self._services.window,
                "Update Dataset",
                message,
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            == QMessageBox.StandardButton.Yes
        )

    def upgrade_active_dataset(self) -> None:
        """Ask to update the active read-only dataset and reopen it editable."""
        dataset = self._services.app_state.dataset.current_dataset
        if (
            dataset is None
            or dataset.access_mode is not DatasetAccessMode.UPGRADE_REQUIRED
        ):
            return
        self._ensure_dataset_idle()
        candidate = Dataset(path=dataset.path)
        try:
            version = candidate.validate_dataset_folder()
        except ValueError as exc:
            QMessageBox.warning(
                self._services.window,
                "Update Dataset",
                f"Unable to update dataset:\n{exc}",
            )
            return
        self._prepare_dataset_open(candidate, version, decline_opens_read_only=False)

    def open_dataset(self) -> None:
        self._ensure_dataset_idle()
        window = self._services.window
        selected_dir = QFileDialog.getExistingDirectory(
            window,
            "Select a VisVerity dataset folder",
            str(Path.home()),
        )
        if not selected_dir:
            return

        self.open_dataset_path(Path(selected_dir))

    def create_new_dataset(self) -> None:
        self._ensure_dataset_idle()
        services = self._services
        window = services.window
        _recent_datasets = services.recent_datasets

        dialog = NewDatasetDialog(
            window,
            version_using_oxen=services.settings_controller.get_version_new_datasets_using_oxen(),
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return

        if dialog.version_using_oxen and not self.require_oxen_user_configured():
            return
        dataset_name = dialog.dataset_name
        dataset_folder = dialog.dataset_location / dataset_name
        if dataset_folder.exists():
            QMessageBox.warning(
                window,
                "New Dataset",
                f"Dataset folder already exists:\n{dataset_folder}",
            )
            return

        if not self._prepare_dataset_save():
            return
        self._ensure_dataset_idle()

        try:
            dataset = Dataset.create(dataset_folder)
            if dialog.version_using_oxen and not self.require_oxen_user_configured(
                dataset
            ):
                return
            if dialog.version_using_oxen:
                dataset.archive_dataset_index()
        except (OSError, sqlite3.Error) as exc:
            QMessageBox.critical(
                window, "New Dataset", f"Unable to create dataset:\n{exc}"
            )
            return

        if dialog.version_using_oxen:
            self._begin_lifecycle()
            self._release_previous_repository(
                lambda: self._create_initial_oxen_commit(dataset)
            )
        else:
            self.set_active_dataset(dataset)

    def start_oxen_tracking(self) -> None:
        """Initialize and commit the current untracked dataset to Oxen."""
        self._ensure_dataset_idle()
        dataset = self._services.app_state.dataset.current_dataset
        if dataset is None or (dataset.path / ".oxen").exists():
            return
        if not self.require_oxen_user_configured(dataset):
            return
        if not self._prepare_dataset_save():
            return
        self._ensure_dataset_idle()
        try:
            dataset.write_oxenignore()
        except OSError as exc:
            QMessageBox.warning(self._services.window, "Enable Oxen", str(exc))
            return
        self._begin_lifecycle()

        def archived(_payload: dict[str, Any]) -> None:
            self._create_initial_oxen_commit(dataset, already_active=True)

        run_tracked_worker_with_progress(
            window=self._services.window,
            runtime_jobs=self._services.runtime_jobs,
            worker=DatasetIndexArchiveWorker(dataset),
            category="dataset_index_archive",
            on_finished=archived,
            on_failed=self._tracking_failed,
            title="Enable Oxen Tracking",
            preparing_message="Exporting dataset index...",
            canceling_message="Canceling dataset index export...",
        )

    def _create_initial_oxen_commit(
        self, dataset: Dataset, *, already_active: bool = False
    ) -> None:
        """Init the Oxen repo and commit .oxenignore so the branch exists before further add/commit calls."""
        commands = iter(
            [
                ("init", {"path": str(dataset.path)}),
                *[
                    ("add", {"path": str(path)})
                    for path in (
                        dataset.dataset_descriptor_path,
                        dataset.oxenignore_path,
                        dataset.metadata_dir,
                        dataset.annotations_dir,
                        dataset.media_dir,
                    )
                ],
                ("commit", {"message": "Initial dataset commit."}),
            ]
        )

        def advance(payload):
            command = next(commands, None)
            if command is None:
                if already_active:
                    self._end_lifecycle()
                    self.oxenTrackingChanged.emit(dataset)
                else:
                    self._activate_dataset(dataset)
            else:
                action, data = command
                self._services.oxen_manager.request(
                    action,
                    data,
                    on_finished=advance,
                    on_failed=self._tracking_failed
                    if already_active
                    else self._lifecycle_failed,
                )

        advance({})

    def _tracking_failed(self, message: str) -> None:
        self._end_lifecycle()
        dataset = self._services.app_state.dataset.current_dataset
        if dataset is not None:
            self.oxenTrackingChanged.emit(dataset)
        QMessageBox.warning(
            self._services.window,
            "Enable Oxen Failed",
            f"{message}\n\nThe repository was left intact. Check its status before "
            "retrying a commit. If the repository is unavailable, reopen the dataset.",
        )

    def close_active_dataset(self) -> None:
        self._ensure_dataset_idle()
        services = self._services
        window = services.window
        app_state = services.app_state
        dataset = app_state.dataset.current_dataset

        if dataset is None:
            window.statusBar().showMessage("No dataset is currently open.", 3000)
            return

        if not self._prepare_dataset_save():
            return
        self._ensure_dataset_idle()
        self._begin_lifecycle()
        self._release_previous_repository(lambda: self._dataset_closed(dataset.path))

    def _dataset_closed(self, closed_dataset_path: Path) -> None:
        services = self._services
        window = services.window
        app_state = services.app_state
        app_state.workspace_dataset_view.set_provider(EmptyWorkspaceDatasetProvider())
        app_state.workspace_dataset_view.set_writer(EmptyWorkspaceDatasetWriter())
        app_state.dataset.current_dataset = None

        # Clearing selection drives image/sam cleanup through state signal orchestration.
        app_state.selection.selected_image_path = None
        app_state.dataset.is_dirty = False

        services.undo_manager.clear()
        self.activeDatasetChanged.emit(None)
        window.setWindowTitle(app_state.display_name)
        window.statusBar().showMessage(f"Closed dataset: {closed_dataset_path}", 5000)
        self._end_lifecycle()

    def _begin_lifecycle(self) -> None:
        self._lifecycle_active = True
        self._services.app_state.dataset.operation_active = True

    def _end_lifecycle(self) -> None:
        self._lifecycle_active = False
        self._services.app_state.dataset.operation_active = False

    def _lifecycle_failed(self, message: str) -> None:
        def finish(payload=None):
            dataset = self._services.app_state.dataset.current_dataset
            if dataset is not None:
                self._dataset_closed(dataset.path)
            else:
                self._end_lifecycle()
            QMessageBox.warning(
                self._services.window, "Dataset Repository Operation Failed", message
            )

        manager = self._services.oxen_manager
        if manager.repository_ready:
            manager.close(on_finished=finish, on_failed=lambda error: finish())
        else:
            finish()

    def _ensure_dataset_idle(self) -> None:
        if self._lifecycle_active:
            raise RuntimeError("Wait for the current dataset operation to finish.")
        jobs = getattr(self._services, "runtime_jobs", None)
        if jobs is not None and jobs.active_jobs():
            raise RuntimeError("Wait for background jobs before changing datasets.")
        if self._services.app_state.dataset.operation_active:
            raise RuntimeError(
                "Wait for the current repository operation to finish before changing datasets."
            )

    def require_oxen_user_configured(self, dataset: Dataset | None = None) -> bool:
        """
        Checks to make sure that the user has configured Oxen with a name
        and email for tracking commits."""
        oxen_manager = self._services.oxen_manager
        try:
            user = oxen_manager.get_current_user()
        except OxenNoUserConfiguredError:
            config_dialog = OxenUserConfigInputDialog(parent=self._services.window)
            if config_dialog.exec() != QDialog.DialogCode.Accepted:
                return False
            name, email = config_dialog.get_data()
            oxen_manager.set_user_config(name, email)
            user = oxen_manager.get_current_user()

        if dataset is None:
            return True

        index = dataset.get_index()
        try:
            if (
                index.find_user_by_identity(
                    user_id=user.user_id, name=user.name, email=user.email
                )
                is None
            ):
                index.upsert_user(
                    user_id=user.user_id, name=user.name, email=user.email
                )
        finally:
            index.close()
        return True
