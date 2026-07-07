from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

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


def _build_fake_app_state(project_path: Path | None) -> object:
    project = None if project_path is None else SimpleNamespace(path=project_path)
    return SimpleNamespace(
        project=SimpleNamespace(current_project=project),
        selection=_FakeSelectionState(),
    )


def test_app_state_extension_facade_explicitly_inherits_protocol() -> None:
    assert ExtensionAppStateAPI in AppStateExtensionFacade.__mro__


def test_get_project_root_returns_none_when_no_project_open() -> None:
    facade = AppStateExtensionFacade(_build_fake_app_state(None))

    assert facade.get_project_root() is None


def test_get_project_root_returns_project_path_when_available(tmp_path: Path) -> None:
    project_root = tmp_path / "example.slproj"
    facade = AppStateExtensionFacade(_build_fake_app_state(project_root))

    assert facade.get_project_root() == project_root


def test_get_annotations_dir_returns_none_without_project() -> None:
    facade = AppStateExtensionFacade(_build_fake_app_state(None))

    assert facade.get_annotations_dir() is None


def test_get_annotations_dir_returns_none_when_annotations_missing(tmp_path: Path) -> None:
    project_root = tmp_path / "example.slproj"
    project_root.mkdir()
    facade = AppStateExtensionFacade(_build_fake_app_state(project_root))

    assert facade.get_annotations_dir() is None


def test_get_annotations_dir_returns_path_when_annotations_exists(tmp_path: Path) -> None:
    project_root = tmp_path / "example.slproj"
    annotations_dir = project_root / "annotations"
    annotations_dir.mkdir(parents=True)
    facade = AppStateExtensionFacade(_build_fake_app_state(project_root))

    assert facade.get_annotations_dir() == annotations_dir


def test_subscribe_to_selected_image_path_changed_connects_callback() -> None:
    app_state = _build_fake_app_state(None)
    facade = AppStateExtensionFacade(app_state)
    callback = lambda _path: None

    facade.subscribe_to_selectedImagePathChanged(callback)

    assert app_state.selection.selectedImagePathChanged.callbacks == [callback]
