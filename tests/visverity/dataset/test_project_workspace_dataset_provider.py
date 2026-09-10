from __future__ import annotations

import json
from pathlib import Path

from visverity.dataset.domain import DatasetSlice
from visverity.dataset.project_workspace_dataset_provider import ProjectWorkspaceDatasetProvider
from visverity.dataset.workspace_dataset_protocols import WorkspaceDatasetProvider
from visverity.projects.project import Project
from visverity.projects.project_index import MediaRecord


def _create_project(tmp_path: Path) -> Project:
    project_path = tmp_path / "dataset-provider.slproj"
    project = Project(path=project_path, name="Dataset Provider")
    project.initialize()
    return project


def _seed_media(
    project: Project,
    *,
    rel_path: str,
    source_path: Path,
    width: int,
    height: int,
    status: str,
    annotations: list[dict[str, object]],
) -> int:
    source_path.parent.mkdir(parents=True, exist_ok=True)
    source_path.write_bytes(b"img")

    index = project.get_index()
    try:
        media_id = index.upsert_media(
            storage_mode="reference",
            rel_path=rel_path,
            source_path=str(source_path.resolve()),
            width=width,
            height=height,
        )
        index.set_annotation_state(
            media_id,
            status=status,
            has_annotations=bool(annotations),
            object_count=len(annotations),
        )
    finally:
        index.close()

    annotation_path = project.annotations_dir / f"{source_path.name}.jsonl"
    with open(annotation_path, "w", encoding="utf-8") as handle:
        for annotation in annotations:
            handle.write(json.dumps(annotation))
            handle.write("\n")

    return media_id


def test_project_workspace_dataset_provider_matches_protocol(tmp_path: Path) -> None:
    project = _create_project(tmp_path)

    provider: WorkspaceDatasetProvider = ProjectWorkspaceDatasetProvider(project=project)

    assert provider.count_media(active_slice=DatasetSlice.mirror_all()) == 0


def test_get_media_page_and_count_media_use_project_index(tmp_path: Path) -> None:
    project = _create_project(tmp_path)
    first_id = _seed_media(
        project,
        rel_path="media/a.png",
        source_path=project.path / "media" / "a.png",
        width=640,
        height=480,
        status="unstarted",
        annotations=[],
    )
    second_id = _seed_media(
        project,
        rel_path="media/b.png",
        source_path=project.path / "media" / "b.png",
        width=1280,
        height=720,
        status="done",
        annotations=[{"id": 2}],
    )

    provider = ProjectWorkspaceDatasetProvider(project=project)

    page = provider.get_media_page(limit=10, offset=0, active_slice=DatasetSlice.mirror_all())

    assert [item.media_id for item in page] == [first_id, second_id]
    assert [item.status for item in page] == ["unstarted", "done"]
    assert provider.count_media(active_slice=DatasetSlice.mirror_all()) == 2


def test_id_subset_slice_preserves_requested_order(tmp_path: Path) -> None:
    project = _create_project(tmp_path)
    first_id = _seed_media(
        project,
        rel_path="media/a.png",
        source_path=project.path / "media" / "a.png",
        width=10,
        height=10,
        status="unstarted",
        annotations=[],
    )
    second_id = _seed_media(
        project,
        rel_path="media/b.png",
        source_path=project.path / "media" / "b.png",
        width=10,
        height=10,
        status="review",
        annotations=[],
    )

    provider = ProjectWorkspaceDatasetProvider(project=project)
    active_slice = DatasetSlice.id_subset([second_id, first_id])

    page = provider.get_media_page(limit=10, offset=0, active_slice=active_slice)

    assert [item.media_id for item in page] == [second_id, first_id]


def test_predicate_status_slice_filters_rows(tmp_path: Path) -> None:
    project = _create_project(tmp_path)
    _seed_media(
        project,
        rel_path="media/a.png",
        source_path=project.path / "media" / "a.png",
        width=10,
        height=10,
        status="unstarted",
        annotations=[],
    )
    done_id = _seed_media(
        project,
        rel_path="media/b.png",
        source_path=project.path / "media" / "b.png",
        width=10,
        height=10,
        status="done",
        annotations=[{"id": 3}],
    )

    provider = ProjectWorkspaceDatasetProvider(project=project)

    page = provider.get_media_page(
        limit=10,
        offset=0,
        active_slice=DatasetSlice.predicate("status:done"),
    )

    assert [item.media_id for item in page] == [done_id]
    assert provider.count_media(active_slice=DatasetSlice.predicate("status:done")) == 1


def test_resolve_media_by_id_and_path(tmp_path: Path) -> None:
    project = _create_project(tmp_path)
    source_path = project.path / "media" / "a.png"
    media_id = _seed_media(
        project,
        rel_path="media/a.png",
        source_path=source_path,
        width=50,
        height=20,
        status="review",
        annotations=[],
    )

    provider = ProjectWorkspaceDatasetProvider(project=project)

    resolved_by_id = provider.resolve_media(media_id=media_id)
    resolved_by_path = provider.resolve_media(media_path=source_path)

    assert resolved_by_id is not None
    assert resolved_by_id.media_id == media_id
    assert resolved_by_path is not None
    assert resolved_by_path.media_id == media_id


def test_load_annotations_snapshot_returns_expected_payload(tmp_path: Path) -> None:
    project = _create_project(tmp_path)
    source_path = project.path / "media" / "annotated.png"
    media_id = _seed_media(
        project,
        rel_path="media/annotated.png",
        source_path=source_path,
        width=320,
        height=240,
        status="done",
        annotations=[{"id": 7, "category_id": 9}],
    )

    provider = ProjectWorkspaceDatasetProvider(project=project)

    snapshot = provider.load_annotations_snapshot(media_id=media_id)

    assert snapshot.media_id == media_id
    assert snapshot.media_path == source_path
    assert snapshot.annotation_path == project.annotations_dir / "annotated.png.jsonl"
    assert snapshot.annotations == ({"id": 7, "category_id": 9},)
    assert snapshot.image_info is not None
    assert snapshot.image_info["media_id"] == media_id
    assert snapshot.image_info["status"] == "done"
    assert snapshot.source_revision is not None


def test_count_media_mirror_all_uses_total_media_not_list_scan() -> None:
    class _IndexStub:
        def __init__(self) -> None:
            self.total_media_calls = 0

        def total_media(self) -> int:
            self.total_media_calls += 1
            return 123

        def list_media(self, *, status, limit, offset):  # pragma: no cover - must not be called
            del status, limit, offset
            raise AssertionError("list_media should not be called for mirror_all count")

        def close(self) -> None:
            return

    class _ProjectStub:
        def __init__(self, index: _IndexStub) -> None:
            self.path = Path("/tmp/provider-count.slproj")
            self._index = index

        def get_index(self) -> _IndexStub:
            return self._index

    index = _IndexStub()
    project = _ProjectStub(index)
    provider = ProjectWorkspaceDatasetProvider(project=project)  # type: ignore[arg-type]

    count = provider.count_media(active_slice=DatasetSlice.mirror_all())

    assert count == 123
    assert index.total_media_calls == 1


def test_count_media_status_predicate_uses_counts_by_status() -> None:
    class _IndexStub:
        def __init__(self) -> None:
            self.counts_by_status_calls = 0

        def counts_by_status(self) -> dict[str, int]:
            self.counts_by_status_calls += 1
            return {
                "unstarted": 4,
                "in_progress": 1,
                "done": 2,
                "skipped": 0,
                "review": 3,
            }

        def list_media(self, *, status, limit, offset):  # pragma: no cover - must not be called
            del status, limit, offset
            raise AssertionError("list_media should not be called for status count")

        def close(self) -> None:
            return

    class _ProjectStub:
        def __init__(self, index: _IndexStub) -> None:
            self.path = Path("/tmp/provider-count.slproj")
            self._index = index

        def get_index(self) -> _IndexStub:
            return self._index

    index = _IndexStub()
    project = _ProjectStub(index)
    provider = ProjectWorkspaceDatasetProvider(project=project)  # type: ignore[arg-type]

    count = provider.count_media(active_slice=DatasetSlice.predicate("status:review"))

    assert count == 3
    assert index.counts_by_status_calls == 1


def test_get_media_page_uses_batched_annotation_state_lookup() -> None:
    class _IndexStub:
        def __init__(self) -> None:
            self.get_annotation_states_calls = 0

        def list_media(self, *, status, limit, offset) -> list[MediaRecord]:
            del status, limit, offset
            return [
                MediaRecord(1, "reference", "media/a.png", "/tmp/a.png", 10, 10, None, "now"),
                MediaRecord(2, "reference", "media/b.png", "/tmp/b.png", 20, 20, None, "now"),
            ]

        def get_annotation_states(self, media_ids: list[int]) -> dict[int, object]:
            self.get_annotation_states_calls += 1
            assert media_ids == [1, 2]
            return {
                1: type("State", (), {"status": "unstarted"})(),
                2: type("State", (), {"status": "done"})(),
            }

        def get_annotation_state(self, media_id: int):  # pragma: no cover - must not be called
            del media_id
            raise AssertionError("get_annotation_state should not be called for paged conversion")

        def close(self) -> None:
            return

    class _ProjectStub:
        def __init__(self, index: _IndexStub) -> None:
            self.path = Path("/tmp/provider-page.slproj")
            self._index = index

        def get_index(self) -> _IndexStub:
            return self._index

    index = _IndexStub()
    provider = ProjectWorkspaceDatasetProvider(project=_ProjectStub(index))  # type: ignore[arg-type]

    page = provider.get_media_page(limit=10, offset=0, active_slice=DatasetSlice.mirror_all())

    assert [item.media_id for item in page] == [1, 2]
    assert [item.status for item in page] == ["unstarted", "done"]
    assert index.get_annotation_states_calls == 1


def test_get_media_page_status_slice_uses_status_hint_without_state_lookup() -> None:
    class _IndexStub:
        def list_media(self, *, status, limit, offset) -> list[MediaRecord]:
            del limit, offset
            assert status == "review"
            return [
                MediaRecord(8, "reference", "media/r.png", "/tmp/r.png", 30, 30, None, "now"),
            ]

        def get_annotation_states(self, media_ids: list[int]):  # pragma: no cover - must not be called
            del media_ids
            raise AssertionError("get_annotation_states should not be needed for status-sliced page")

        def close(self) -> None:
            return

    class _ProjectStub:
        def __init__(self, index: _IndexStub) -> None:
            self.path = Path("/tmp/provider-page.slproj")
            self._index = index

        def get_index(self) -> _IndexStub:
            return self._index

    provider = ProjectWorkspaceDatasetProvider(project=_ProjectStub(_IndexStub()))  # type: ignore[arg-type]

    page = provider.get_media_page(
        limit=10,
        offset=0,
        active_slice=DatasetSlice.predicate("status:review"),
    )

    assert [item.media_id for item in page] == [8]
    assert [item.status for item in page] == ["review"]
