from __future__ import annotations

from pathlib import Path
from typing import Any

from visverity.annotation.annotation_io_controller import ImageLoadResult
from visverity.dataset.domain import DatasetAnnotationsSnapshot, DatasetMediaItem, DatasetSlice
from visverity.dataset.workspace_data_protocols import WorkspaceWriteResult
from visverity.dataset.workspace_data_view import WorkspaceDataView


class _RecordingProvider:
    def __init__(self) -> None:
        self.page_calls: list[tuple[int, int, DatasetSlice]] = []
        self.count_calls: list[DatasetSlice] = []
        self.snapshot_calls: list[int] = []
        self.media_load_calls: list[tuple[int | None, Path | str | None]] = []

    def get_media_page(
        self,
        *,
        limit: int,
        offset: int,
        active_slice: DatasetSlice,
    ) -> list[DatasetMediaItem]:
        self.page_calls.append((limit, offset, active_slice))
        return [
            DatasetMediaItem(
                media_id=11,
                absolute_path=Path("/tmp/item_0011.png"),
            )
        ]

    def count_media(self, *, active_slice: DatasetSlice) -> int:
        self.count_calls.append(active_slice)
        return 1

    def resolve_media(
        self,
        *,
        media_id: int | None = None,
        media_path: Path | str | None = None,
    ) -> DatasetMediaItem | None:
        if media_id is not None:
            return DatasetMediaItem(media_id=media_id, absolute_path=Path(f"/tmp/item_{media_id:04d}.png"))
        if media_path is None:
            return None
        candidate = Path(media_path)
        if candidate.name.startswith("item_") and candidate.suffix == ".png":
            media_id_text = candidate.stem.split("_", 1)[1]
            if media_id_text.isdigit():
                media_id_value = int(media_id_text)
                return DatasetMediaItem(media_id=media_id_value, absolute_path=candidate)
        return None

    def load_annotations_snapshot(self, *, media_id: int) -> DatasetAnnotationsSnapshot:
        self.snapshot_calls.append(media_id)
        return DatasetAnnotationsSnapshot(
            media_id=media_id,
            media_path=Path(f"/tmp/item_{media_id:04d}.png"),
            annotations=({"id": media_id},),
        )

    def load_media(
        self,
        *,
        media_id: int | None = None,
        media_path: Path | str | None = None,
    ) -> ImageLoadResult:
        self.media_load_calls.append((media_id, media_path))
        if media_id is not None:
            return ImageLoadResult(
                image_path=Path(f"/tmp/item_{int(media_id):04d}.png"),
                pixmap=f"pixmap:{int(media_id)}",  # type: ignore[arg-type]
            )
        if media_path is not None:
            candidate = Path(media_path)
            if candidate.name.startswith("item_") and candidate.suffix == ".png":
                return ImageLoadResult(image_path=candidate, pixmap=f"pixmap:{candidate.name}")  # type: ignore[arg-type]
            return ImageLoadResult(image_path=candidate, pixmap=None, error="not found")
        return ImageLoadResult(image_path=None, pixmap=None)


class _RecordingWriter:
    def __init__(self) -> None:
        self.replace_calls: list[tuple[int, list[dict[str, Any]], str]] = []
        self.update_calls: list[tuple[int, str, dict[str, Any]]] = []
        self.delete_calls: list[tuple[int, list[str], str]] = []

    def replace_annotations(
        self,
        *,
        media_id: int,
        annotations: list[dict[str, Any]],
        reason: str,
    ) -> WorkspaceWriteResult:
        self.replace_calls.append((media_id, annotations, reason))
        return WorkspaceWriteResult(ok=True)

    def update_annotation(
        self,
        *,
        media_id: int,
        annotation_key: str,
        patch: dict[str, Any],
    ) -> WorkspaceWriteResult:
        self.update_calls.append((media_id, annotation_key, patch))
        return WorkspaceWriteResult(ok=True)

    def delete_annotations(
        self,
        *,
        media_id: int,
        annotation_keys: list[str],
        reason: str,
    ) -> WorkspaceWriteResult:
        self.delete_calls.append((media_id, annotation_keys, reason))
        return WorkspaceWriteResult(ok=True)


def test_workspace_data_view_defaults_to_mirror_all_slice() -> None:
    provider = _RecordingProvider()

    view = WorkspaceDataView(provider=provider)

    assert view.active_slice == DatasetSlice.mirror_all()


def test_workspace_data_view_slice_transition_refreshes_page_and_emits_signal() -> None:
    provider = _RecordingProvider()
    view = WorkspaceDataView(provider=provider, default_page_limit=25)
    seen_slices: list[DatasetSlice] = []

    view.activeSliceChanged.connect(seen_slices.append)

    next_slice = DatasetSlice.id_subset([5, 4, 5])
    view.set_active_slice(next_slice)

    assert view.active_slice == next_slice
    assert seen_slices == [next_slice]
    assert provider.page_calls == [(25, 0, next_slice)]


def test_workspace_data_view_tracks_selected_media_identity() -> None:
    provider = _RecordingProvider()
    view = WorkspaceDataView(provider=provider)
    selected_ids: list[int | None] = []

    view.selectedMediaIdChanged.connect(selected_ids.append)

    view.select_media(42)
    view.select_media(None)

    assert selected_ids == [42, None]
    assert view.selected_media_id is None


def test_workspace_data_view_loads_snapshot_for_selected_media() -> None:
    provider = _RecordingProvider()
    view = WorkspaceDataView(provider=provider)

    snapshot = view.select_media(7)

    assert snapshot is not None
    assert snapshot.media_id == 7
    assert view.annotations_snapshot == snapshot
    assert provider.snapshot_calls == [7]


def test_workspace_data_view_load_media_delegates_to_provider() -> None:
    provider = _RecordingProvider()
    view = WorkspaceDataView(provider=provider)

    result = view.load_media(media_path=Path("/tmp/item_0009.png"))

    assert result.error is None
    assert result.image_path == Path("/tmp/item_0009.png")
    assert provider.media_load_calls == [(None, Path("/tmp/item_0009.png"))]


def test_workspace_data_view_load_media_returns_provider_error_when_unresolved() -> None:
    provider = _RecordingProvider()
    view = WorkspaceDataView(provider=provider)

    result = view.load_media(media_path=Path("/tmp/unknown.png"))

    assert result.pixmap is None
    assert result.error == "not found"


def test_workspace_data_view_emits_changed_events_for_slice_and_selection() -> None:
    provider = _RecordingProvider()
    view = WorkspaceDataView(provider=provider)
    changed_keys: list[str] = []

    view.changed.connect(changed_keys.append)

    view.set_active_slice(DatasetSlice.predicate("review-queue"))
    view.select_media(3)

    assert "active_slice" in changed_keys
    assert "media_page" in changed_keys
    assert "selected_media_id" in changed_keys
    assert "annotations_snapshot" in changed_keys


def test_workspace_data_view_set_provider_swaps_source_and_clears_selection() -> None:
    first_provider = _RecordingProvider()
    second_provider = _RecordingProvider()
    view = WorkspaceDataView(provider=first_provider, default_page_limit=12)

    view.select_media(5)
    view.set_provider(second_provider)

    assert view.selected_media_id is None
    assert view.annotations_snapshot is None
    assert second_provider.page_calls == [(12, 0, DatasetSlice.mirror_all())]


def test_workspace_data_view_replace_annotations_uses_selected_media_by_default() -> None:
    provider = _RecordingProvider()
    writer = _RecordingWriter()
    view = WorkspaceDataView(provider=provider, writer=writer)
    view.select_media(7)

    result = view.replace_annotations(
        annotations=[{"id": 1}],
        reason="test replace",
    )

    assert result.ok is True
    assert writer.replace_calls == [(7, [{"id": 1}], "test replace")]


def test_workspace_data_view_update_annotation_uses_explicit_media_id_override() -> None:
    provider = _RecordingProvider()
    writer = _RecordingWriter()
    view = WorkspaceDataView(provider=provider, writer=writer)

    result = view.update_annotation(
        media_id=12,
        annotation_key="id:4",
        patch={"category_id": 9},
    )

    assert result.ok is True
    assert writer.update_calls == [(12, "id:4", {"category_id": 9})]


def test_workspace_data_view_delete_annotations_validates_preconditions() -> None:
    provider = _RecordingProvider()
    writer = _RecordingWriter()
    view = WorkspaceDataView(provider=provider, writer=writer)

    missing_selection = view.delete_annotations(annotation_keys=["id:1"], reason="delete")
    empty_keys = view.delete_annotations(media_id=1, annotation_keys=[], reason="delete")

    assert missing_selection.ok is False
    assert missing_selection.error == "No media selected"
    assert empty_keys.ok is False
    assert empty_keys.error == "No annotation keys provided"
    assert writer.delete_calls == []
