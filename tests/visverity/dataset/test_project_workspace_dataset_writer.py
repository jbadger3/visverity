from __future__ import annotations

from pathlib import Path
import sqlite3

import pytest

from visverity.annotation.types import BBoxAnnotation
from visverity.dataset.domain import DatasetQuery
from visverity.dataset.project_workspace_dataset_provider import (
    ProjectWorkspaceDatasetProvider,
)
from visverity.dataset.project_workspace_dataset_writer import (
    ProjectWorkspaceDatasetWriter,
)
from visverity.projects.project import Project, ProjectAccessMode


def test_writes_keep_class_search_in_sync(tmp_path: Path) -> None:
    project = Project(path=tmp_path / "writer.slproj")
    project.initialize()
    project.save_classes([{"id": 1, "name": "person", "color": None}])
    index = project.get_index()
    try:
        media_id = index.upsert_media(rel_path="media/a.png", width=10, height=10)
    finally:
        index.close()

    writer = ProjectWorkspaceDatasetWriter(project=project)
    provider = ProjectWorkspaceDatasetProvider(project=project)
    query = DatasetQuery(search_text="person")
    assert provider.count_media(query=query) == 0

    result = writer.replace_annotations(
        media_id=media_id,
        annotations=[
            BBoxAnnotation(id=1, class_id=1, bbox=(0.0, 0.0, 1.0, 1.0)),
            BBoxAnnotation(id=2, class_id=1, bbox=(1.0, 1.0, 1.0, 1.0)),
        ],
        reason="t",
    )
    assert result.ok
    assert [
        item.media_id
        for item in provider.get_media_page(limit=10, offset=0, query=query)
    ] == [media_id]

    result = writer.delete_annotations(
        media_id=media_id, annotation_keys=["id:1", "id:2"], reason="t"
    )
    assert result.ok
    assert provider.count_media(query=query) == 0


@pytest.mark.parametrize("operation", ["replace", "update", "delete"])
def test_index_failure_after_save_blocks_further_writes(
    tmp_path: Path, monkeypatch, operation: str
) -> None:
    project = Project.create(tmp_path / "project")
    project.save_classes([{"id": 1, "name": "person", "color": None}])
    index = project.get_index()
    try:
        media_id = index.upsert_media(rel_path="media/a.png")
    finally:
        index.close()
    writer = ProjectWorkspaceDatasetWriter(project=project)
    original = BBoxAnnotation(id=1, class_id=1, bbox=(0, 0, 1, 1))
    changed = BBoxAnnotation(id=1, class_id=1, bbox=(1, 1, 2, 2))
    assert writer.replace_annotations(
        media_id=media_id, annotations=[original], reason="setup"
    ).ok
    annotation_path = project.annotation_path_for_image(project.media_dir / "a.png")
    before = annotation_path.read_bytes()

    def fail_sync(*args):
        raise sqlite3.OperationalError("index unavailable")

    monkeypatch.setattr(writer, "_sync_index_counts", fail_sync)
    if operation == "replace":
        result = writer.replace_annotations(
            media_id=media_id, annotations=[changed], reason="test"
        )
    elif operation == "update":
        result = writer.update_annotation(
            media_id=media_id, annotation_key="id:1", annotation=changed
        )
    else:
        result = writer.delete_annotations(
            media_id=media_id, annotation_keys=["id:1"], reason="test"
        )

    assert not result.ok
    assert str(annotation_path) in result.error
    assert str(project.index_path) in result.error
    assert "index unavailable" in result.error
    assert annotation_path.read_bytes() != before
    assert project.access_mode is ProjectAccessMode.BLOCKED
    saved = annotation_path.read_bytes()
    assert not writer.replace_annotations(
        media_id=media_id, annotations=[original], reason="retry"
    ).ok
    assert annotation_path.read_bytes() == saved


@pytest.mark.parametrize("operation", ["update", "delete"])
def test_partial_annotation_load_does_not_modify_file(
    tmp_path: Path, operation: str
) -> None:
    project = Project.create(tmp_path / "project")
    index = project.get_index()
    try:
        media_id = index.upsert_media(rel_path="media/a.png")
    finally:
        index.close()
    path = project.annotation_path_for_image(project.media_dir / "a.png")
    assert project.save_annotations(
        path, [BBoxAnnotation(id=1, class_id=1, bbox=(0, 0, 1, 1))]
    ).ok
    original = path.read_bytes() + b"{invalid\n"
    path.write_bytes(original)
    writer = ProjectWorkspaceDatasetWriter(project=project)
    if operation == "update":
        result = writer.update_annotation(
            media_id=media_id,
            annotation_key="id:1",
            annotation=BBoxAnnotation(id=1, class_id=1, bbox=(1, 1, 2, 2)),
        )
    else:
        result = writer.delete_annotations(
            media_id=media_id, annotation_keys=["id:1"], reason="test"
        )
    assert not result.ok
    assert str(path) in result.error
    assert project.access_mode is ProjectAccessMode.BLOCKED
    assert not writer.replace_annotations(
        media_id=media_id, annotations=[], reason="retry"
    ).ok
    assert path.read_bytes() == original


@pytest.mark.parametrize(
    "mode, reason",
    [
        (ProjectAccessMode.HISTORICAL_READ_ONLY, "individual commit"),
        (ProjectAccessMode.BLOCKED, "Checkout failed"),
    ],
)
def test_annotation_writer_rejects_all_writes_before_reading_index(
    tmp_path: Path, monkeypatch, mode: ProjectAccessMode, reason: str
) -> None:
    project = Project.create(tmp_path / "project")
    project.save_classes([{"id": 1, "name": "person", "color": None}])
    index = project.get_index()
    try:
        media_id = index.upsert_media(rel_path="media/a.png")
    finally:
        index.close()
    writer = ProjectWorkspaceDatasetWriter(project=project)
    original = BBoxAnnotation(id=1, class_id=1, bbox=(0, 0, 1, 1))
    changed = BBoxAnnotation(id=1, class_id=1, bbox=(1, 1, 2, 2))
    assert writer.replace_annotations(
        media_id=media_id, annotations=[original], reason="setup"
    ).ok
    annotation_path = project.annotation_path_for_image(project.media_dir / "a.png")
    before = annotation_path.read_bytes()
    project.set_access_mode(
        mode, reason="Checkout failed" if mode.name == "BLOCKED" else None
    )

    with monkeypatch.context() as patch:
        patch.setattr(
            project,
            "get_index",
            lambda: pytest.fail("A blocked writer must not open the index"),
        )
        results = [
            writer.replace_annotations(
                media_id=media_id, annotations=[changed], reason="replace"
            ),
            writer.update_annotation(
                media_id=media_id, annotation_key="id:1", annotation=changed
            ),
            writer.delete_annotations(
                media_id=media_id, annotation_keys=["id:1"], reason="delete"
            ),
        ]

    assert all(
        not result.ok and reason.lower() in result.error.lower() for result in results
    )
    assert annotation_path.read_bytes() == before
    index = project.get_index()
    try:
        assert index.get_media(media_id).object_count == 1
    finally:
        index.close()
    project.set_access_mode(ProjectAccessMode.EDITABLE)
    assert writer.replace_annotations(
        media_id=media_id, annotations=[changed], reason="resume"
    ).ok
    assert annotation_path.read_bytes() != before
