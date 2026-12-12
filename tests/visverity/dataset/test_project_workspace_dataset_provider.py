from __future__ import annotations

from pathlib import Path

import orjson
import pytest
from visverity.annotation.codecs import annotation_to_json
from visverity.annotation.types import Annotation, ImageClassAnnotation
from visverity.dataset.domain import DatasetQuery
from visverity.dataset.project_workspace_dataset_provider import (
    ProjectWorkspaceDatasetProvider,
)
from visverity.dataset.workspace_dataset_protocols import WorkspaceDatasetProvider
from visverity.projects.project import Project, ProjectAccessMode
from visverity.projects.project_index import MediaRecord


def _create_project(tmp_path: Path) -> Project:
    project_path = tmp_path / "dataset-provider.slproj"
    project = Project(path=project_path)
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
    annotations: list[Annotation],
) -> int:
    source_path.parent.mkdir(parents=True, exist_ok=True)
    source_path.write_bytes(b"img")

    index = project.get_index()
    try:
        media_id = index.upsert_media(
            rel_path=rel_path,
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
            handle.write(orjson.dumps(annotation_to_json(annotation)).decode("utf-8"))
            handle.write("\n")

    return media_id


def test_project_workspace_dataset_provider_matches_protocol(tmp_path: Path) -> None:
    project = _create_project(tmp_path)

    provider: WorkspaceDatasetProvider = ProjectWorkspaceDatasetProvider(
        project=project
    )

    assert provider.count_media(query=DatasetQuery()) == 0


@pytest.mark.parametrize("failure", ["malformed", "missing"])
def test_annotation_load_failure_blocks_editing(tmp_path: Path, failure: str) -> None:
    project = _create_project(tmp_path)
    media_id = _seed_media(
        project,
        rel_path="media/a.png",
        source_path=project.media_dir / "a.png",
        width=10,
        height=10,
        status="done",
        annotations=[ImageClassAnnotation(id=1, class_id=1)],
    )
    path = project.annotation_path_for_image(project.media_dir / "a.png")
    if failure == "malformed":
        path.write_bytes(path.read_bytes() + b"{invalid\n")
    else:
        path.unlink()
    provider = ProjectWorkspaceDatasetProvider(project=project)

    with pytest.raises(ValueError) as error:
        provider.load_annotations_snapshot(media_id=media_id)

    assert str(path) in str(error.value)
    assert project.access_mode is ProjectAccessMode.BLOCKED


def test_historical_annotation_load_failure_keeps_read_only_mode(
    tmp_path: Path,
) -> None:
    project = _create_project(tmp_path)
    media_id = _seed_media(
        project,
        rel_path="media/a.png",
        source_path=project.media_dir / "a.png",
        width=10,
        height=10,
        status="done",
        annotations=[ImageClassAnnotation(id=1, class_id=1)],
    )
    path = project.annotation_path_for_image(project.media_dir / "a.png")
    path.write_text("{invalid\n")
    project.set_access_mode(ProjectAccessMode.HISTORICAL_READ_ONLY)

    with pytest.raises(ValueError, match="Unable to load annotations"):
        ProjectWorkspaceDatasetProvider(project=project).load_annotations_snapshot(
            media_id=media_id
        )

    assert project.access_mode is ProjectAccessMode.HISTORICAL_READ_ONLY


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
        annotations=[ImageClassAnnotation(id=2, class_id=1)],
    )

    provider = ProjectWorkspaceDatasetProvider(project=project)

    page = provider.get_media_page(limit=10, offset=0, query=DatasetQuery())

    assert [item.media_id for item in page] == [first_id, second_id]
    assert [item.status for item in page] == ["unstarted", "done"]
    assert provider.count_media(query=DatasetQuery()) == 2


def test_media_ids_query_preserves_requested_order(tmp_path: Path) -> None:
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
    query = DatasetQuery.from_ids([second_id, first_id])

    page = provider.get_media_page(limit=10, offset=0, query=query)

    assert [item.media_id for item in page] == [second_id, first_id]
    assert provider.count_media(query=query) == 2


def test_status_query_filters_rows(tmp_path: Path) -> None:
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
        annotations=[ImageClassAnnotation(id=3, class_id=1)],
    )

    provider = ProjectWorkspaceDatasetProvider(project=project)

    page = provider.get_media_page(
        limit=10, offset=0, query=DatasetQuery(statuses=("done",))
    )

    assert [item.media_id for item in page] == [done_id]
    assert provider.count_media(query=DatasetQuery(statuses=("done",))) == 1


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
        annotations=[ImageClassAnnotation(id=7, class_id=9)],
    )

    provider = ProjectWorkspaceDatasetProvider(project=project)

    snapshot = provider.load_annotations_snapshot(media_id=media_id)

    assert snapshot.media_id == media_id
    assert snapshot.media_path == source_path
    assert snapshot.annotation_path == project.annotations_dir / "annotated.png.jsonl"
    assert snapshot.annotations == (ImageClassAnnotation(id=7, class_id=9),)
    assert snapshot.image_info is not None
    assert snapshot.image_info.id == media_id
    assert snapshot.image_info.annotation_status == "done"
    assert snapshot.source_revision is not None


def test_get_media_page_uses_batched_annotation_state_lookup() -> None:
    class _IndexStub:
        def __init__(self) -> None:
            self.get_annotation_states_calls = 0

        def query_media(self, query, *, limit, offset) -> list[MediaRecord]:
            del query, limit, offset
            return [
                MediaRecord(1, "media/a.png", 10, 10, "image"),
                MediaRecord(2, "media/b.png", 20, 20, "image"),
            ]

        def get_annotation_states(self, media_ids: list[int]) -> dict[int, object]:
            self.get_annotation_states_calls += 1
            assert media_ids == [1, 2]
            return {
                1: type("State", (), {"annotation_status": "unstarted"})(),
                2: type("State", (), {"annotation_status": "done"})(),
            }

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

    page = provider.get_media_page(limit=10, offset=0, query=DatasetQuery())

    assert [item.media_id for item in page] == [1, 2]
    assert [item.status for item in page] == ["unstarted", "done"]
    assert index.get_annotation_states_calls == 1
