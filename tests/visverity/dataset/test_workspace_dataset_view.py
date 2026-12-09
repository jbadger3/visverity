from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from visverity.annotation.image_loader import ImageLoadResult
from visverity.annotation.types import Annotation, BBoxAnnotation, ImageClassAnnotation
from visverity.dataset.domain import (
    DatasetAnnotationsSnapshot,
    DatasetMediaItem,
    DatasetQuery,
)
from visverity.dataset.workspace_dataset_protocols import WorkspaceDatasetWriteResult
from visverity.dataset.workspace_dataset_view import WorkspaceDatasetView
from visverity.projects.external_mutation import ExternalMutationInProgress


class _RecordingProvider:
    def __init__(self) -> None:
        self.page_calls: list[tuple[int, int, DatasetQuery]] = []
        self.count_calls: list[DatasetQuery] = []
        self.snapshot_calls: list[int] = []
        self.media_load_calls: list[tuple[int | None, Path | str | None]] = []

    def get_media_page(
        self,
        *,
        limit: int,
        offset: int,
        query: DatasetQuery,
    ) -> list[DatasetMediaItem]:
        self.page_calls.append((limit, offset, query))
        return [
            DatasetMediaItem(
                media_id=11,
                absolute_path=Path("/tmp/item_0011.png"),
            )
        ]

    def count_media(self, *, query: DatasetQuery) -> int:
        self.count_calls.append(query)
        return 1

    def resolve_media(
        self,
        *,
        media_id: int | None = None,
        media_path: Path | str | None = None,
    ) -> DatasetMediaItem | None:
        if media_id is not None:
            return DatasetMediaItem(
                media_id=media_id, absolute_path=Path(f"/tmp/item_{media_id:04d}.png")
            )
        if media_path is None:
            return None
        candidate = Path(media_path)
        if candidate.name.startswith("item_") and candidate.suffix == ".png":
            media_id_text = candidate.stem.split("_", 1)[1]
            if media_id_text.isdigit():
                media_id_value = int(media_id_text)
                return DatasetMediaItem(
                    media_id=media_id_value, absolute_path=candidate
                )
        return None

    def load_annotations_snapshot(self, *, media_id: int) -> DatasetAnnotationsSnapshot:
        self.snapshot_calls.append(media_id)
        return DatasetAnnotationsSnapshot(
            media_id=media_id,
            media_path=Path(f"/tmp/item_{media_id:04d}.png"),
            annotations=(ImageClassAnnotation(id=media_id, class_id=1),),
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
                return ImageLoadResult(
                    image_path=candidate, pixmap=f"pixmap:{candidate.name}"
                )  # type: ignore[arg-type]
            return ImageLoadResult(image_path=candidate, pixmap=None, error="not found")
        return ImageLoadResult(image_path=None, pixmap=None)


class _RecordingWriter:
    def __init__(self) -> None:
        self.replace_calls: list[tuple[int, list[Annotation], str]] = []
        self.update_calls: list[tuple[int, str, Annotation]] = []
        self.delete_calls: list[tuple[int, list[str], str]] = []

    def replace_annotations(
        self,
        *,
        media_id: int,
        annotations: list[Annotation],
        reason: str,
    ) -> WorkspaceDatasetWriteResult:
        self.replace_calls.append((media_id, annotations, reason))
        return WorkspaceDatasetWriteResult(ok=True)

    def update_annotation(
        self,
        *,
        media_id: int,
        annotation_key: str,
        annotation: Annotation,
    ) -> WorkspaceDatasetWriteResult:
        self.update_calls.append((media_id, annotation_key, annotation))
        return WorkspaceDatasetWriteResult(ok=True)

    def delete_annotations(
        self,
        *,
        media_id: int,
        annotation_keys: list[str],
        reason: str,
    ) -> WorkspaceDatasetWriteResult:
        self.delete_calls.append((media_id, annotation_keys, reason))
        return WorkspaceDatasetWriteResult(ok=True)


def test_workspace_dataset_view_defaults_to_unfiltered_query() -> None:
    provider = _RecordingProvider()

    view = WorkspaceDatasetView(provider=provider)

    assert view.active_query == DatasetQuery()


def test_suspended_workspace_does_not_read_or_write_project_data() -> None:
    provider = _RecordingProvider()
    writer = _RecordingWriter()
    view = WorkspaceDatasetView(provider=provider, writer=writer)
    view.set_suspended(True)

    assert view.get_media_page(limit=10) == []
    assert view.count_media() == 0
    assert view.resolve_media(media_id=11) is None
    assert view.select_media(11) is None
    assert not view.replace_annotations(media_id=11, annotations=[], reason="test").ok
    replacement = BBoxAnnotation(id=1, class_id=1, bbox=(0.0, 0.0, 1.0, 1.0))
    assert not view.update_annotation(
        media_id=11, annotation_key="1", annotation=replacement
    ).ok
    assert not view.delete_annotations(
        media_id=11, annotation_keys=["1"], reason="test"
    ).ok
    with pytest.raises(RuntimeError, match="unavailable"):
        view.load_media(media_id=11)
    with pytest.raises(RuntimeError, match="unavailable"):
        view.get_annotations_snapshot(media_id=11)
    assert (
        provider.page_calls
        == provider.count_calls
        == provider.snapshot_calls
        == provider.media_load_calls
        == []
    )
    assert writer.replace_calls == writer.update_calls == writer.delete_calls == []

    view.set_suspended(False)
    assert view.count_media() == 1


def test_workspace_dataset_view_query_transition_refreshes_page_and_emits_signal() -> (
    None
):
    provider = _RecordingProvider()
    view = WorkspaceDatasetView(provider=provider, default_page_limit=25)
    seen_queries: list[DatasetQuery] = []

    view.activeQueryChanged.connect(seen_queries.append)

    next_query = DatasetQuery.from_ids([5, 4, 5])
    view.set_active_query(next_query)

    assert view.active_query == next_query
    assert seen_queries == [next_query]
    assert provider.page_calls == [(25, 0, next_query)]


def test_workspace_dataset_view_update_active_query_patches_single_field() -> None:
    provider = _RecordingProvider()
    view = WorkspaceDatasetView(provider=provider)
    view.set_active_query(DatasetQuery(tags=("a",)))

    view.update_active_query(search_text="cat")
    view.update_active_query(search_text="cat")

    assert view.active_query == DatasetQuery(tags=("a",), search_text="cat")
    assert len(provider.page_calls) == 2


def test_workspace_dataset_view_tracks_selected_media_identity() -> None:
    provider = _RecordingProvider()
    view = WorkspaceDatasetView(provider=provider)
    selected_ids: list[int | None] = []

    view.selectedMediaIdChanged.connect(selected_ids.append)

    view.select_media(42)
    view.select_media(None)

    assert selected_ids == [42, None]
    assert view.selected_media_id is None


def test_workspace_dataset_view_loads_snapshot_for_selected_media() -> None:
    provider = _RecordingProvider()
    view = WorkspaceDatasetView(provider=provider)

    snapshot = view.select_media(7)

    assert snapshot is not None
    assert snapshot.media_id == 7
    assert view.annotations_snapshot == snapshot
    assert provider.snapshot_calls == [7]


def test_workspace_dataset_view_load_media_delegates_to_provider() -> None:
    provider = _RecordingProvider()
    view = WorkspaceDatasetView(provider=provider)

    result = view.load_media(media_path=Path("/tmp/item_0009.png"))

    assert result.error is None
    assert result.image_path == Path("/tmp/item_0009.png")
    assert provider.media_load_calls == [(None, Path("/tmp/item_0009.png"))]


def test_workspace_dataset_view_load_media_returns_provider_error_when_unresolved() -> (
    None
):
    provider = _RecordingProvider()
    view = WorkspaceDatasetView(provider=provider)

    result = view.load_media(media_path=Path("/tmp/unknown.png"))

    assert result.pixmap is None
    assert result.error == "not found"


def test_workspace_dataset_view_emits_changed_events_for_slice_and_selection() -> None:
    provider = _RecordingProvider()
    view = WorkspaceDatasetView(provider=provider)
    changed_keys: list[str] = []

    view.changed.connect(changed_keys.append)

    view.set_active_query(DatasetQuery(tags=("review-queue",)))
    view.select_media(3)

    assert "active_query" in changed_keys
    assert "media_page" in changed_keys
    assert "selected_media_id" in changed_keys
    assert "annotations_snapshot" in changed_keys


def test_workspace_dataset_view_set_provider_swaps_source_and_clears_selection() -> (
    None
):
    first_provider = _RecordingProvider()
    second_provider = _RecordingProvider()
    view = WorkspaceDatasetView(provider=first_provider, default_page_limit=12)

    view.select_media(5)
    view.set_provider(second_provider)

    assert view.selected_media_id is None
    assert view.annotations_snapshot is None
    assert second_provider.page_calls == [(12, 0, DatasetQuery())]


def test_workspace_dataset_view_replace_annotations_uses_selected_media_by_default() -> (
    None
):
    provider = _RecordingProvider()
    writer = _RecordingWriter()
    view = WorkspaceDatasetView(provider=provider, writer=writer)
    view.select_media(7)

    result = view.replace_annotations(
        annotations=[BBoxAnnotation(id=1, class_id=1, bbox=(0.0, 0.0, 1.0, 1.0))],
        reason="test replace",
    )

    assert result.ok is True
    assert writer.replace_calls == [
        (
            7,
            [BBoxAnnotation(id=1, class_id=1, bbox=(0.0, 0.0, 1.0, 1.0))],
            "test replace",
        )
    ]


def test_workspace_dataset_view_update_annotation_uses_explicit_media_id_override() -> (
    None
):
    provider = _RecordingProvider()
    writer = _RecordingWriter()
    view = WorkspaceDatasetView(provider=provider, writer=writer)

    result = view.update_annotation(
        media_id=12,
        annotation_key="id:4",
        annotation=BBoxAnnotation(id=4, class_id=9, bbox=(0.0, 0.0, 1.0, 1.0)),
    )

    assert result.ok is True
    assert writer.update_calls == [
        (12, "id:4", BBoxAnnotation(id=4, class_id=9, bbox=(0.0, 0.0, 1.0, 1.0)))
    ]


def test_workspace_dataset_view_delete_annotations_validates_preconditions() -> None:
    provider = _RecordingProvider()
    writer = _RecordingWriter()
    view = WorkspaceDatasetView(provider=provider, writer=writer)

    missing_selection = view.delete_annotations(
        annotation_keys=["id:1"], reason="delete"
    )
    empty_keys = view.delete_annotations(
        media_id=1, annotation_keys=[], reason="delete"
    )

    assert missing_selection.ok is False
    assert missing_selection.error == "No media selected"
    assert empty_keys.ok is False
    assert empty_keys.error == "No annotation keys provided"
    assert writer.delete_calls == []


def test_workspace_dataset_view_override_applies_temporary_provider_writer_and_slice() -> (
    None
):
    base_provider = _RecordingProvider()
    base_writer = _RecordingWriter()
    temp_provider = _RecordingProvider()
    temp_writer = _RecordingWriter()
    view = WorkspaceDatasetView(
        provider=base_provider, writer=base_writer, default_page_limit=9
    )
    view.select_media(3)

    changed_keys: list[str] = []
    selected_ids: list[int | None] = []
    view.changed.connect(changed_keys.append)
    view.selectedMediaIdChanged.connect(selected_ids.append)

    temp_query = DatasetQuery.from_ids([10, 20, 30])
    with view.override(
        provider=temp_provider, writer=temp_writer, active_query=temp_query
    ) as taken_view:
        assert taken_view is view
        assert view.active_query == temp_query
        assert view.selected_media_id is None
        assert view.annotations_snapshot is None
        assert temp_provider.page_calls == [(9, 0, temp_query)]

        replace_result = view.replace_annotations(
            annotations=[BBoxAnnotation(id=99, class_id=1, bbox=(0.0, 0.0, 1.0, 1.0))],
            reason="temp",
        )
        assert replace_result.ok is False
        assert replace_result.error == "No media selected"
        assert temp_writer.replace_calls == []

    assert "provider" in changed_keys
    assert "writer" in changed_keys
    assert selected_ids[0] is None


def test_workspace_dataset_view_override_restores_state_after_exit() -> None:
    base_provider = _RecordingProvider()
    base_writer = _RecordingWriter()
    temp_provider = _RecordingProvider()
    temp_writer = _RecordingWriter()
    view = WorkspaceDatasetView(
        provider=base_provider, writer=base_writer, default_page_limit=6
    )
    baseline_query = DatasetQuery.from_ids([1, 2, 3])
    view.set_active_query(baseline_query)
    baseline_snapshot = view.select_media(2)

    with view.override(
        provider=temp_provider, writer=temp_writer, active_query=DatasetQuery()
    ):
        assert view.selected_media_id is None
        assert view.annotations_snapshot is None

    assert view.active_query == baseline_query
    assert view.selected_media_id == 2
    assert view.annotations_snapshot == baseline_snapshot
    assert base_provider.page_calls[-1] == (6, 0, baseline_query)


def test_workspace_dataset_view_override_restores_on_exception() -> None:
    base_provider = _RecordingProvider()
    temp_provider = _RecordingProvider()
    view = WorkspaceDatasetView(provider=base_provider)
    baseline_query = DatasetQuery(statuses=("done",))
    view.set_active_query(baseline_query)
    baseline_snapshot = view.select_media(4)

    try:
        with view.override(
            provider=temp_provider, active_query=DatasetQuery.from_ids([8])
        ):
            raise RuntimeError("boom")
    except RuntimeError:
        pass

    assert view.active_query == baseline_query
    assert view.selected_media_id == 4
    assert view.annotations_snapshot == baseline_snapshot


def test_workspace_dataset_view_override_supports_nested_contexts() -> None:
    base_provider = _RecordingProvider()
    first_provider = _RecordingProvider()
    second_provider = _RecordingProvider()
    view = WorkspaceDatasetView(provider=base_provider, default_page_limit=4)
    original_query = DatasetQuery.from_ids([1, 3])
    first_query = DatasetQuery.from_ids([10])
    second_query = DatasetQuery.from_ids([20])

    view.set_active_query(original_query)
    view.select_media(1)

    with view.override(provider=first_provider, active_query=first_query):
        assert view.active_query == first_query
        with view.override(provider=second_provider, active_query=second_query):
            assert view.active_query == second_query
        assert view.active_query == first_query

    assert view.active_query == original_query
    assert view.selected_media_id == 1


def test_workspace_dataset_view_select_media_reload_rereads_snapshot_for_same_media() -> (
    None
):
    provider = _RecordingProvider()
    view = WorkspaceDatasetView(provider=provider)
    selected_ids: list[object] = []
    view.selectedMediaIdChanged.connect(selected_ids.append)

    view.select_media(7)
    view.select_media(7)
    assert provider.snapshot_calls == [7]

    view.select_media(7, reload=True)

    assert provider.snapshot_calls == [7, 7]
    assert selected_ids == [7]


def test_failed_selection_invalidates_previous_snapshot() -> None:
    class _FailingProvider(_RecordingProvider):
        def load_annotations_snapshot(
            self, *, media_id: int
        ) -> DatasetAnnotationsSnapshot:
            if media_id == 8:
                raise ValueError("bad annotations")
            return super().load_annotations_snapshot(media_id=media_id)

    view = WorkspaceDatasetView(provider=_FailingProvider())
    snapshots: list[object] = []
    view.annotationsSnapshotChanged.connect(snapshots.append)
    view.select_media(7)
    with pytest.raises(ValueError, match="bad annotations"):
        view.select_media(8)
    assert view.selected_media_id == 8
    assert view.annotations_snapshot is None
    assert snapshots[-1] is None
    assert view.select_media(8) is None


def test_failed_provider_swap_preserves_provider_and_selection() -> None:
    class _FailingProvider(_RecordingProvider):
        def get_media_page(self, **kwargs):
            raise ValueError("unreadable annotation file")

    original = _RecordingProvider()
    view = WorkspaceDatasetView(provider=original)
    snapshot = view.select_media(7)
    changes: list[str] = []
    view.changed.connect(changes.append)
    with pytest.raises(ValueError, match="unreadable annotation file"):
        view.set_provider(_FailingProvider())
    assert view.selected_media_id == 7
    assert view.annotations_snapshot is snapshot
    assert view.get_media_page(limit=5)
    assert changes == []


def test_workspace_dataset_view_emits_write_completed_only_for_successful_writes() -> (
    None
):
    class _FailingWriter(_RecordingWriter):
        def replace_annotations(self, **kwargs):
            return WorkspaceDatasetWriteResult(ok=False, error="nope")

    writes: list[int] = []
    view = WorkspaceDatasetView(
        provider=_RecordingProvider(), writer=_RecordingWriter()
    )
    view.writeCompleted.connect(lambda: writes.append(1))
    view.select_media(7)

    view.replace_annotations(
        annotations=[BBoxAnnotation(id=1, class_id=1, bbox=(0.0, 0.0, 1.0, 1.0))],
        reason="ok",
    )
    assert writes == [1]

    failing = WorkspaceDatasetView(
        provider=_RecordingProvider(), writer=_FailingWriter()
    )
    failing.writeCompleted.connect(lambda: writes.append(1))
    failing.select_media(7)
    failing.replace_annotations(
        annotations=[BBoxAnnotation(id=1, class_id=1, bbox=(0.0, 0.0, 1.0, 1.0))],
        reason="bad",
    )
    assert writes == [1]


def test_published_write_failure_still_notifies_file_change() -> None:
    class _PublishedWriter(_RecordingWriter):
        def replace_annotations(self, **kwargs):
            return WorkspaceDatasetWriteResult(
                ok=False, error="index failed", published=True
            )

    view = WorkspaceDatasetView(
        provider=_RecordingProvider(), writer=_PublishedWriter()
    )
    writes: list[int] = []
    view.writeCompleted.connect(lambda: writes.append(1))
    view.select_media(7)
    result = view.replace_annotations(
        annotations=[BBoxAnnotation(id=1, class_id=1, bbox=(0.0, 0.0, 1.0, 1.0))],
        reason="test",
    )
    assert not result.ok
    assert writes == [1]


@pytest.mark.parametrize("target", [7, 8])
def test_published_failure_invalidates_only_selected_snapshot(target: int) -> None:
    failure = WorkspaceDatasetWriteResult(
        ok=False, error="index failed", published=True
    )

    class _PublishedWriter(_RecordingWriter):
        def replace_annotations(self, **kwargs):
            return failure

    view = WorkspaceDatasetView(
        provider=_RecordingProvider(), writer=_PublishedWriter()
    )
    original = view.select_media(7)
    snapshots: list[object] = []
    changes: list[str] = []
    observed_at_write: list[object] = []
    view.annotationsSnapshotChanged.connect(snapshots.append)
    view.changed.connect(changes.append)
    view.writeCompleted.connect(
        lambda: observed_at_write.append(view.annotations_snapshot)
    )

    result = view.replace_annotations(media_id=target, annotations=[], reason="test")

    assert result is failure
    if target == 7:
        assert view.annotations_snapshot is None
        assert view.select_media(7) is None
        assert snapshots == [None]
        assert changes == ["annotations_snapshot"]
        assert observed_at_write == [None]
        assert view.select_media(7, reload=True) is not None
    else:
        assert view.annotations_snapshot is original
        assert snapshots == []
        assert changes == []
        assert observed_at_write == [original]


@pytest.mark.parametrize(
    "error",
    [
        ValueError("bad annotations"),
        ExternalMutationInProgress("project busy"),
        sqlite3.OperationalError("database unavailable"),
    ],
)
def test_snapshot_refresh_failure_after_write_reports_published_load_failure(
    error: Exception,
) -> None:
    class _Provider(_RecordingProvider):
        broken = False

        def load_annotations_snapshot(
            self, *, media_id: int
        ) -> DatasetAnnotationsSnapshot:
            if self.broken:
                raise error
            return super().load_annotations_snapshot(media_id=media_id)

    provider = _Provider()
    view = WorkspaceDatasetView(provider=provider, writer=_RecordingWriter())
    view.select_media(7)
    provider.broken = True
    result = view.replace_annotations(annotations=[], reason="test")
    assert not result.ok and result.published and result.load_failed
    assert result.error == str(error)
    assert view.annotations_snapshot is None
