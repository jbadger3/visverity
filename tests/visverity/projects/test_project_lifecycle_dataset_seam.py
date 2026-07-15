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
from visverity.dataset.project_workspace_dataset_provider import ProjectWorkspaceDatasetProvider
from visverity.dataset.project_workspace_dataset_writer import ProjectWorkspaceDatasetWriter
from visverity.projects.project_controller import ProjectController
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

    def list_assets(
        self,
        *,
        status: str | None,
        limit: int,
        offset: int,
    ) -> list[Any]:
        del status, limit, offset
        return []

    def counts_by_status(self) -> dict[str, int]:
        return {"unstarted": 4, "done": 2}

    def total_assets(self) -> int:
        return 6

    def close(self) -> None:
        self.closed = True


class _FakeProject:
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
        self.recent_projects = SimpleNamespace()
        self.workspace_dataset_view = WorkspaceDatasetView(
            provider=EmptyWorkspaceDatasetProvider(),
            writer=EmptyWorkspaceDatasetWriter(),
        )
        self.workspace_dataset_writer: Any = EmptyWorkspaceDatasetWriter()
        self.annotation_sync = SimpleNamespace(
            clear_annotation_render_cache=self._clear_annotation_cache,
        )
        self.undo_manager = _FakeUndoManager(self.trace)

    def _clear_annotation_cache(self) -> None:
        self.trace.cache_clears += 1

    def set_workspace_dataset_writer(self, writer: Any) -> None:
        self.workspace_dataset_writer = writer
        self.workspace_dataset_view.set_writer(writer)


def _build_isolated_state() -> AppState:
    state = AppState()

    # Mirror close-project selection orchestration so tests verify coherent state
    # transitions without relying on global app_state wiring.
    def _on_selected_image_changed(path: Path | None) -> None:
        if path is not None:
            return
        state.project.selected_annotation_path = None
        state.project.selected_image_info = None
        state.project.selected_image_annotations = []
        state.selection.selected_annotation_key = None
        state.project.annotation_visibility = {}

    state.selection.selectedImagePathChanged.connect(_on_selected_image_changed)
    return state


def test_open_project_activates_project_provider_writer_and_resets_selection_state() -> None:
    state = _build_isolated_state()
    services = _FakeServices(state)
    controller = ProjectController(services)  # type: ignore[arg-type]
    project = _FakeProject(Path("/tmp/demo.slproj"), name="Demo")

    state.selection.selected_image_path = Path("/tmp/old.png")
    state.project.selected_annotation_path = Path("/tmp/old.json")
    state.project.selected_image_info = {"asset_id": 9}
    state.project.selected_image_annotations = [{"id": 9}]
    state.selection.selected_annotation_key = "id:9"
    state.project.annotation_visibility = {"id:9": True}
    state.project.is_dirty = True

    controller.set_active_project(project)  # type: ignore[arg-type]

    provider = getattr(services.workspace_dataset_view, "_provider")
    writer = getattr(services.workspace_dataset_view, "_writer")

    assert isinstance(provider, ProjectWorkspaceDatasetProvider)
    assert isinstance(writer, ProjectWorkspaceDatasetWriter)
    assert services.workspace_dataset_writer is writer
    assert state.project.current_project is project
    assert state.selection.selected_image_path is None
    assert state.project.selected_annotation_path is None
    assert state.project.selected_image_info is None
    assert state.project.selected_image_annotations == []
    assert state.selection.selected_annotation_key is None
    assert state.project.annotation_visibility == {}
    assert state.project.is_dirty is False
    assert services.trace.cache_clears == 1
    assert services.window.title == "VisVerity - Demo"
    assert "Opened project" in services.window.statusBar().messages[0][0]


def test_close_project_restores_empty_provider_writer_and_clears_selected_media_state() -> None:
    state = _build_isolated_state()
    services = _FakeServices(state)
    controller = ProjectController(services)  # type: ignore[arg-type]
    project = _FakeProject(Path("/tmp/demo.slproj"), name="Demo")

    controller.set_active_project(project)  # type: ignore[arg-type]

    state.selection.selected_image_path = Path("/tmp/frame.png")
    state.project.selected_annotation_path = Path("/tmp/frame.png.json")
    state.project.selected_image_info = {"asset_id": 42}
    state.project.selected_image_annotations = [{"id": 1}]
    state.selection.selected_annotation_key = "id:1"
    state.project.annotation_visibility = {"id:1": True}
    state.project.is_dirty = True

    controller.close_active_project()

    provider = getattr(services.workspace_dataset_view, "_provider")
    writer = getattr(services.workspace_dataset_view, "_writer")

    assert isinstance(provider, EmptyWorkspaceDatasetProvider)
    assert isinstance(writer, EmptyWorkspaceDatasetWriter)
    assert services.workspace_dataset_writer is writer
    assert state.project.current_project is None
    assert state.selection.selected_image_path is None
    assert state.project.selected_annotation_path is None
    assert state.project.selected_image_info is None
    assert state.project.selected_image_annotations == []
    assert state.selection.selected_annotation_key is None
    assert state.project.annotation_visibility == {}
    assert state.project.is_dirty is False
    assert services.trace.undo_clears == 1
    assert services.window.title == "VisVerity"
    assert "Closed project" in services.window.statusBar().messages[-1][0]
