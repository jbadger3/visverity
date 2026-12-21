from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from visverity.annotation.types import Annotation, BBoxAnnotation
from visverity.dataset.domain import DatasetQuery
from visverity.dataset.workspace_dataset_protocols import WorkspaceDatasetWriteResult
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
        self.override_calls: list[
            tuple[object | None, object | None, DatasetQuery | None]
        ] = []
        self.get_annotations_snapshot_calls: list[int] = []
        self.get_annotations_snapshot_value: object = object()
        self.count_media_value = 0
        self.get_media_page_calls: list[tuple[int, int]] = []
        self.get_media_page_value: list[object] = []
        self.replace_annotations_calls: list[
            tuple[list[dict[str, Any]], str, int | None]
        ] = []
        self.replace_annotations_value = WorkspaceDatasetWriteResult(ok=True)
        self.update_annotation_calls: list[tuple[str, Annotation, int | None]] = []
        self.update_annotation_value = WorkspaceDatasetWriteResult(ok=True)
        self.delete_annotations_calls: list[tuple[list[str], str, int | None]] = []
        self.delete_annotations_value = WorkspaceDatasetWriteResult(ok=True)

    @contextmanager
    def override(
        self,
        *,
        provider: object | None = None,
        writer: object | None = None,
        active_query: DatasetQuery | None = None,
    ):
        self.override_calls.append((provider, writer, active_query))
        yield self

    def count_media(self) -> int:
        return self.count_media_value

    def get_annotations_snapshot(self, *, media_id: int) -> object:
        self.get_annotations_snapshot_calls.append(media_id)
        return self.get_annotations_snapshot_value

    def get_media_page(self, *, limit: int, offset: int = 0) -> list[object]:
        self.get_media_page_calls.append((limit, offset))
        return self.get_media_page_value

    def replace_annotations(
        self,
        *,
        annotations: list[dict[str, Any]],
        reason: str,
        media_id: int | None = None,
    ) -> WorkspaceDatasetWriteResult:
        self.replace_annotations_calls.append((annotations, reason, media_id))
        return self.replace_annotations_value

    def update_annotation(
        self,
        *,
        annotation_key: str,
        annotation: Annotation,
        media_id: int | None = None,
    ) -> WorkspaceDatasetWriteResult:
        self.update_annotation_calls.append((annotation_key, annotation, media_id))
        return self.update_annotation_value

    def delete_annotations(
        self,
        *,
        annotation_keys: list[str],
        reason: str,
        media_id: int | None = None,
    ) -> WorkspaceDatasetWriteResult:
        self.delete_annotations_calls.append((annotation_keys, reason, media_id))
        return self.delete_annotations_value


def _build_fake_app_state(dataset_path: Path | None) -> Any:
    dataset = None if dataset_path is None else SimpleNamespace(path=dataset_path)
    workspace_dataset_view = _FakeWorkspaceDatasetView()
    return SimpleNamespace(
        dataset=SimpleNamespace(current_dataset=dataset),
        selection=_FakeSelectionState(),
        workspace_dataset_view=workspace_dataset_view,
    )


def _build_facade(
    dataset_path: Path | None,
) -> tuple[AppStateExtensionFacade, _FakeWorkspaceDatasetView]:
    state: Any = _build_fake_app_state(dataset_path)
    return AppStateExtensionFacade(state), state.workspace_dataset_view


def test_app_state_extension_facade_explicitly_inherits_protocol() -> None:
    assert ExtensionAppStateAPI in AppStateExtensionFacade.__mro__


def test_get_dataset_root_returns_none_when_no_dataset_open() -> None:
    facade, _ = _build_facade(None)

    assert facade.get_dataset_root() is None


def test_get_dataset_root_returns_dataset_path_when_available(tmp_path: Path) -> None:
    dataset_root = tmp_path / "example.slproj"
    facade, _ = _build_facade(dataset_root)

    assert facade.get_dataset_root() == dataset_root


def test_get_annotations_dir_returns_none_without_dataset() -> None:
    facade, _ = _build_facade(None)

    assert facade.get_annotations_dir() is None


def test_get_annotations_dir_returns_none_when_annotations_missing(
    tmp_path: Path,
) -> None:
    dataset_root = tmp_path / "example.slproj"
    dataset_root.mkdir()
    facade, _ = _build_facade(dataset_root)

    assert facade.get_annotations_dir() is None


def test_get_annotations_dir_returns_path_when_annotations_exists(
    tmp_path: Path,
) -> None:
    dataset_root = tmp_path / "example.slproj"
    annotations_dir = dataset_root / "annotations"
    annotations_dir.mkdir(parents=True)
    facade, _ = _build_facade(dataset_root)

    assert facade.get_annotations_dir() == annotations_dir


def test_subscribe_to_selected_image_path_changed_connects_callback() -> None:
    app_state: Any = _build_fake_app_state(None)
    facade = AppStateExtensionFacade(app_state)

    def callback(_path: Any) -> None:
        return None

    facade.subscribe_to_selectedImagePathChanged(callback)

    assert app_state.selection.selectedImagePathChanged.callbacks == [callback]


def test_override_workspace_dataset_view_delegates_to_workspace_dataset_view() -> None:
    facade, workspace_dataset_view = _build_facade(None)
    provider: Any = object()
    writer: Any = object()
    active_query = DatasetQuery.from_ids([7, 8])

    with facade.override_workspace_dataset_view(
        provider=provider,
        writer=writer,
        active_query=active_query,
    ) as override_view:
        assert override_view is workspace_dataset_view

    assert workspace_dataset_view.override_calls == [(provider, writer, active_query)]


def test_count_media_delegates_to_workspace_dataset_view() -> None:
    facade, workspace_dataset_view = _build_facade(None)
    workspace_dataset_view.count_media_value = 11

    assert facade.count_media() == 11


def test_get_annotations_snapshot_delegates_to_workspace_dataset_view() -> None:
    facade, workspace_dataset_view = _build_facade(None)

    result = facade.get_annotations_snapshot(media_id=17)

    assert result is workspace_dataset_view.get_annotations_snapshot_value
    assert workspace_dataset_view.get_annotations_snapshot_calls == [17]


def test_get_media_page_delegates_to_workspace_dataset_view() -> None:
    facade, workspace_dataset_view = _build_facade(None)
    workspace_dataset_view.get_media_page_value = [SimpleNamespace(media_id=5)]

    page = facade.get_media_page(limit=25, offset=50)

    assert page == workspace_dataset_view.get_media_page_value
    assert workspace_dataset_view.get_media_page_calls == [(25, 50)]


def test_replace_annotations_delegates_to_workspace_dataset_view() -> None:
    facade, workspace_dataset_view = _build_facade(None)
    workspace_dataset_view.replace_annotations_value = WorkspaceDatasetWriteResult(
        ok=False, error="boom"
    )
    annotations = [{"key": "a1"}]

    result = facade.replace_annotations(
        annotations=annotations, reason="sync", media_id=22
    )

    assert result == WorkspaceDatasetWriteResult(ok=False, error="boom")
    assert workspace_dataset_view.replace_annotations_calls == [
        (annotations, "sync", 22)
    ]


def test_update_annotation_delegates_to_workspace_dataset_view() -> None:
    facade, workspace_dataset_view = _build_facade(None)
    annotation = BBoxAnnotation(
        id="ann-1", image_id=7, class_id=1, bbox=(10.0, 20.0, 30.0, 40.0)
    )

    result = facade.update_annotation(
        annotation_key="ann-1", annotation=annotation, media_id=7
    )

    assert result == workspace_dataset_view.update_annotation_value
    assert workspace_dataset_view.update_annotation_calls == [("ann-1", annotation, 7)]
    assert workspace_dataset_view.update_annotation_calls[0][1] is annotation


def test_delete_annotations_delegates_to_workspace_dataset_view() -> None:
    facade, workspace_dataset_view = _build_facade(None)
    keys = ["k1", "k2"]

    result = facade.delete_annotations(
        annotation_keys=keys, reason="cleanup", media_id=3
    )

    assert result == workspace_dataset_view.delete_annotations_value
    assert workspace_dataset_view.delete_annotations_calls == [(keys, "cleanup", 3)]
