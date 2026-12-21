from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from visverity.dataset import (
    EmptyWorkspaceDatasetProvider,
    EmptyWorkspaceDatasetWriter,
    WorkspaceDatasetView,
)
from visverity.dataset.folder_dataset_provider import (
    FolderDatasetProvider,
)
from visverity.dataset.folder_dataset_writer import (
    FolderDatasetWriter,
)
from visverity.dataset.index_models import MediaRecord
from visverity.dataset.dataset_controller import DatasetController
from visverity.state.app_state import AppState


class _FakeStatusBar:
    def __init__(self) -> None:
        self.messages: list[tuple[str, int]] = []

    def showMessage(self, message: str, timeout_ms: int) -> None:
        self.messages.append((str(message), int(timeout_ms)))


class _FakeWindow:
    def __init__(self) -> None:
        self._status_bar = _FakeStatusBar()
        self.title = ""

    def setWindowTitle(self, title: str) -> None:
        self.title = str(title)

    def statusBar(self) -> _FakeStatusBar:
        return self._status_bar


class _FakeIndex:
    def __init__(self) -> None:
        self.closed = False

    def query_media(
        self,
        query: Any,
        *,
        limit: int,
        offset: int,
    ) -> list[Any]:
        del query, limit, offset
        return []

    def counts_by_status(self) -> dict[str, int]:
        return {"unstarted": 4, "done": 2}

    def summary_stats(self) -> SimpleNamespace:
        return SimpleNamespace(total_active_media=6)

    def close(self) -> None:
        self.closed = True


class _FakeDataset:
    def __init__(self, path: Path, *, name: str = "Demo") -> None:
        self.path = path
        self.name = name
        self._index = _FakeIndex()

    def get_index(self) -> _FakeIndex:
        return self._index


@dataclass
class _Trace:
    cache_clears: int = 0
    undo_clears: int = 0


class _FakeUndoManager:
    def __init__(self, trace: _Trace) -> None:
        self._trace = trace

    def clear(self) -> None:
        self._trace.undo_clears += 1


class _FakeServices:
    def __init__(self, state: AppState) -> None:
        self.window = _FakeWindow()
        self.app_state = state
        self.trace = _Trace()
        self.recent_datasets = SimpleNamespace(add_dataset=lambda path: None)
        self.workspace_dataset_view = state.workspace_dataset_view
        self.annotation_sync = SimpleNamespace(
            clear_annotation_render_cache=self._clear_annotation_cache,
        )
        self.undo_manager = _FakeUndoManager(self.trace)
        self.oxen_manager = SimpleNamespace(
            repository_ready=False,
            open=lambda path, **callbacks: callbacks["on_finished"]({}),
            close=lambda **callbacks: callbacks["on_finished"]({}),
        )

    def _clear_annotation_cache(self) -> None:
        self.trace.cache_clears += 1


def _build_isolated_state() -> AppState:
    state = AppState()

    # Mirror close-dataset selection orchestration so tests verify coherent state
    # transitions without relying on global app_state wiring.
    def _on_selected_image_changed(path: Path | None) -> None:
        if path is not None:
            return
        state.dataset.selected_annotation_path = None
        state.dataset.selected_image_info = None
        state.dataset.selected_image_annotations = []
        state.selection.selected_annotation_keys = []
        state.dataset.annotation_visibility = {}

    state.selection.selectedImagePathChanged.connect(_on_selected_image_changed)
    return state


def test_dataset_activation_publishes_media_after_dataset_reads_resume(tmp_path):
    from visverity.dataset.dataset import Dataset

    dataset = Dataset.create(tmp_path / "project")
    (dataset.media_dir / "image.png").write_bytes(b"image")
    index = dataset.get_index()
    index.upsert_media(rel_path="media/image.png")
    index.close()
    view = WorkspaceDatasetView(provider=EmptyWorkspaceDatasetProvider())
    state = AppState()
    state.workspace_dataset_view = view
    state.display_name = "Test"
    state.dataset.operationActiveChanged.connect(view.set_suspended)
    services = _FakeServices(state)
    controller = DatasetController(services)
    published_pages, activation_pages = [], []
    view.mediaPageChanged.connect(published_pages.append)
    controller.activeDatasetChanged.connect(
        lambda current: activation_pages.append(view.get_media_page(limit=200))
    )

    controller.set_active_dataset(dataset)

    assert len(activation_pages) == 1
    assert [item.rel_path for item in activation_pages[0]] == ["media/image.png"]
    assert [item.rel_path for item in published_pages[-1]] == ["media/image.png"]


def test_open_dataset_activates_dataset_provider_writer_and_resets_selection_state() -> (
    None
):
    state = _build_isolated_state()
    services = _FakeServices(state)
    controller = DatasetController(services)  # type: ignore[arg-type]
    dataset = _FakeDataset(Path("/tmp/demo.slproj"), name="Demo")

    state.selection.selected_image_path = Path("/tmp/old.png")
    state.dataset.selected_annotation_path = Path("/tmp/old.json")
    state.dataset.selected_image_info = MediaRecord(
        id=9, rel_path=None, width=None, height=None, media_type="image"
    )
    state.dataset.selected_image_annotations = [{"id": 9}]
    state.selection.selected_annotation_keys = ["id:9"]
    state.dataset.annotation_visibility = {"id:9": True}
    state.dataset.is_dirty = True

    controller.set_active_dataset(dataset)  # type: ignore[arg-type]

    provider = getattr(services.workspace_dataset_view, "_provider")
    writer = getattr(services.workspace_dataset_view, "_writer")

    assert isinstance(provider, FolderDatasetProvider)
    assert isinstance(writer, FolderDatasetWriter)
    assert state.dataset.current_dataset is dataset
    assert state.selection.selected_image_path is None
    assert state.dataset.selected_annotation_path is None
    assert state.dataset.selected_image_info is None
    assert state.dataset.selected_image_annotations == []
    assert state.selection.selected_annotation_keys == []
    assert state.dataset.annotation_visibility == {}
    assert state.dataset.is_dirty is False
    assert services.trace.cache_clears == 1
    assert services.window.title == "Demo - VisVerity"
    assert "Opened dataset" in services.window.statusBar().messages[0][0]


def test_close_dataset_restores_empty_provider_writer_and_clears_selected_media_state() -> (
    None
):
    state = _build_isolated_state()
    services = _FakeServices(state)
    controller = DatasetController(services)  # type: ignore[arg-type]
    controller.datasetSaveRequested.connect(
        lambda request: setattr(request, "approved", True)
    )
    dataset = _FakeDataset(Path("/tmp/demo.slproj"), name="Demo")

    controller.set_active_dataset(dataset)  # type: ignore[arg-type]

    state.selection.selected_image_path = Path("/tmp/frame.png")
    state.dataset.selected_annotation_path = Path("/tmp/frame.png.json")
    state.dataset.selected_image_info = MediaRecord(
        id=42, rel_path=None, width=None, height=None, media_type="image"
    )
    state.dataset.selected_image_annotations = [{"id": 1}]
    state.selection.selected_annotation_keys = ["id:1"]
    state.dataset.annotation_visibility = {"id:1": True}
    state.dataset.is_dirty = True

    controller.close_active_dataset()

    provider = getattr(services.workspace_dataset_view, "_provider")
    writer = getattr(services.workspace_dataset_view, "_writer")

    assert isinstance(provider, EmptyWorkspaceDatasetProvider)
    assert isinstance(writer, EmptyWorkspaceDatasetWriter)
    assert state.dataset.current_dataset is None
    assert state.selection.selected_image_path is None
    assert state.dataset.selected_annotation_path is None
    assert state.dataset.selected_image_info is None
    assert state.dataset.selected_image_annotations == []
    assert state.selection.selected_annotation_keys == []
    assert state.dataset.annotation_visibility == {}
    assert state.dataset.is_dirty is False
    assert services.trace.undo_clears == 1
    assert services.window.title == "VisVerity"
    assert "Closed dataset" in services.window.statusBar().messages[-1][0]
