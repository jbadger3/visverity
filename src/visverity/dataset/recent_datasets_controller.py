"""Recent dataset persistence for VisVerity."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QSettings

from visverity.dataset.dataset import Dataset, UnsupportedDatasetVersionError
from visverity.services.settings import settings_defaults as defaults


class RecentDatasetsController:
    """Stores and retrieves recent VisVerity dataset folders via QSettings."""

    SETTINGS_KEY = "recentDatasets"

    def __init__(self, max_items: int = defaults.RECENT_DATASETS_MAX_ITEMS) -> None:
        self._settings = QSettings("DabblingBadgerLLC", "VisVerity")
        self._max_items = max_items

    def add_dataset(self, dataset_path: Path | str) -> None:
        """Insert a dataset at the top of the recent list."""
        dataset = Path(dataset_path).expanduser().resolve()
        as_str = str(dataset)

        current = [str(path) for path in self.get_recent_datasets()]
        if as_str in current:
            current.remove(as_str)

        current.insert(0, as_str)
        self._settings.setValue(self.SETTINGS_KEY, current[: self._max_items])

    def get_recent_datasets(self) -> list[Path]:
        """Return valid recent VisVerity dataset folders in most-recent-first order."""
        raw_value = self._settings.value(
            self.SETTINGS_KEY, list(defaults.RECENT_DATASETS)
        )

        if isinstance(raw_value, str):
            raw_paths = [raw_value]
        elif isinstance(raw_value, list):
            raw_paths = [str(item) for item in raw_value]
        else:
            raw_paths = []

        datasets: list[Path] = []
        for raw_path in raw_paths:
            path = Path(raw_path)
            if not path.exists() or not path.is_dir():
                continue
            try:
                Dataset(path=path).validate_dataset_folder()
            except UnsupportedDatasetVersionError:
                pass
            except ValueError:
                continue
            datasets.append(path)

        # Persist cleaned list to remove stale entries.
        cleaned = [str(path) for path in datasets[: self._max_items]]
        self._settings.setValue(self.SETTINGS_KEY, cleaned)
        return datasets[: self._max_items]

    def clear(self) -> None:
        """Clear all recent datasets."""
        self._settings.remove(self.SETTINGS_KEY)
