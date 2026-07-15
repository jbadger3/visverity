from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from visverity.dataset.domain import DatasetSlice
from visverity.extensions.api.app_state import AppStateExtensionFacade
from visverity.extensions.extension_protocols import ExtensionAppStateAPI


class _FakeSignal:
    def __init__(self) -> None:
        self.callbacks: list[object] = []

    def connect(self, callback: object) -> None:
        self.callbacks.append(callback)


class _FakeSelectionState:
    def __init__(self) -> None:
        self.selectedImagePathChanged = _FakeSignal()


class _FakeWorkspaceDatasetView:
    def __init__(self) -> None:
        self.override_calls: list[tuple[object | None, object | None, DatasetSlice | None]] = []

    @contextmanager
    def override(
        self,
        *,
        provider: object | None = None,
        writer: object | None = None,
        active_slice: DatasetSlice | None = None,
    ):
        self.override_calls.append((provider, writer, active_slice))
        yield self


def _build_fake_app_state(project_path: Path | None) -> Any:
    project = None if project_path is None else SimpleNamespace(path=project_path)
    workspace_dataset_view = _FakeWorkspaceDatasetView()
    return SimpleNamespace(
        project=SimpleNamespace(current_project=project),
        selection=_FakeSelectionState(),
        workspace_dataset_view=workspace_dataset_view,
    )


def _build_facade(project_path: Path | None) -> tuple[AppStateExtensionFacade, _FakeWorkspaceDatasetView]:
    state: Any = _build_fake_app_state(project_path)
    return AppStateExtensionFacade(state), state.workspace_dataset_view


def test_app_state_extension_facade_explicitly_inherits_protocol() -> None:
    assert ExtensionAppStateAPI in AppStateExtensionFacade.__mro__


def test_get_project_root_returns_none_when_no_project_open() -> None:
    facade, _ = _build_facade(None)

    assert facade.get_project_root() is None


def test_get_project_root_returns_project_path_when_available(tmp_path: Path) -> None:
    project_root = tmp_path / "example.slproj"
    facade, _ = _build_facade(project_root)

    assert facade.get_project_root() == project_root


def test_get_annotations_dir_returns_none_without_project() -> None:
    facade, _ = _build_facade(None)

    assert facade.get_annotations_dir() is None


def test_get_annotations_dir_returns_none_when_annotations_missing(tmp_path: Path) -> None:
    project_root = tmp_path / "example.slproj"
    project_root.mkdir()
    facade, _ = _build_facade(project_root)

    assert facade.get_annotations_dir() is None


def test_get_annotations_dir_returns_path_when_annotations_exists(tmp_path: Path) -> None:
    project_root = tmp_path / "example.slproj"
    annotations_dir = project_root / "annotations"
    annotations_dir.mkdir(parents=True)
    facade, _ = _build_facade(project_root)

    assert facade.get_annotations_dir() == annotations_dir


def test_subscribe_to_selected_image_path_changed_connects_callback() -> None:
    app_state: Any = _build_fake_app_state(None)
    facade = AppStateExtensionFacade(app_state)
    callback = lambda _path: None

    facade.subscribe_to_selectedImagePathChanged(callback)

    assert app_state.selection.selectedImagePathChanged.callbacks == [callback]


def test_override_workspace_dataset_view_delegates_to_workspace_dataset_view() -> None:
    facade, workspace_dataset_view = _build_facade(None)
    provider: Any = object()
    writer: Any = object()
    active_slice = DatasetSlice.id_subset([7, 8])

    with facade.override_workspace_dataset_view(
        provider=provider,
        writer=writer,
        active_slice=active_slice,
    ) as override_view:
        assert override_view is workspace_dataset_view

    assert workspace_dataset_view.override_calls == [(provider, writer, active_slice)]
