from __future__ import annotations

from pathlib import Path

import pytest

from visverity.annotation.types import (
    BBoxAnnotation,
    CaptionAnnotation,
    ImageClassAnnotation,
    MaskAnnotation,
    RLEMask,
)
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


def test_shared_annotation_classes_and_archived_assignments(tmp_path: Path) -> None:
    project = Project.create(tmp_path / "project")
    project.save_classes([{"id": 1, "name": "person"}])
    index = project.get_index()
    try:
        media_id = index.upsert_media(rel_path="media/a.png")
    finally:
        index.close()
    writer = ProjectWorkspaceDatasetWriter(project=project)
    original = BBoxAnnotation(id=10, class_id=1, bbox=(0, 0, 1, 1))
    caption = CaptionAnnotation(id=11, caption="test")
    image_label = ImageClassAnnotation(id=12, class_id=1)
    mask = MaskAnnotation(
        id=13, class_id=1, segmentation=RLEMask(size=(1, 1), counts="1")
    )
    assert writer.replace_annotations(
        media_id=media_id,
        annotations=[original, caption, image_label, mask],
        reason="setup",
    ).ok
    index = project.get_index()
    try:
        rows = index._get_connection().execute(
            "SELECT annotation_type, class_id, count FROM media_class_counts "
            "WHERE media_id = ? ORDER BY annotation_type",
            (media_id,),
        )
        assert [tuple(row) for row in rows] == [
            ("bbox", 1, 1),
            ("caption", -1, 1),
            ("image_class", 1, 1),
            ("mask", 1, 1),
        ]
        assert index.get_media(media_id).annotation_count == 4
        assert index.summary_stats().total_annotations == 4
        assert "annotation_count" not in {
            row[1]
            for row in index._get_connection().execute("PRAGMA table_info(media)")
        }
    finally:
        index.close()
    path = project.annotation_path_for_image(project.media_dir / "a.png")
    before = path.read_bytes()

    wrong = BBoxAnnotation(id=10, class_id=999, bbox=(0, 0, 1, 1))
    result = writer.replace_annotations(
        media_id=media_id, annotations=[wrong], reason="test"
    )
    assert not result.ok and "class does not exist" in result.error
    assert path.read_bytes() == before

    project.save_classes([{"id": 1, "name": "person", "is_archived": True}])
    assert writer.replace_annotations(
        media_id=media_id, annotations=[original, caption], reason="existing"
    ).ok
    result = writer.replace_annotations(
        media_id=media_id,
        annotations=[original, BBoxAnnotation(id=13, class_id=1, bbox=(0, 0, 1, 1))],
        reason="new",
    )
    assert not result.ok and "archived class" in result.error
    assert writer.replace_annotations(
        media_id=media_id, annotations=[caption], reason="delete"
    ).ok
    with project._allow_undo_annotation_assignments(path, (original,)):
        assert not writer.replace_annotations(
            media_id=media_id,
            annotations=[
                original,
                BBoxAnnotation(id=14, class_id=1, bbox=(0, 0, 1, 1)),
            ],
            reason="undo must not permit new assignments",
        ).ok
        assert writer.replace_annotations(
            media_id=media_id,
            annotations=[original, caption],
            reason="undo delete",
        ).ok


def test_undo_assignments_are_scoped_and_still_validate(tmp_path: Path) -> None:
    project = Project.create(tmp_path / "project")
    project.save_classes([{"id": 1, "name": "person", "is_archived": True}])
    index = project.get_index()
    try:
        first_id = index.upsert_media(rel_path="media/a.png")
        second_id = index.upsert_media(rel_path="media/b.png")
    finally:
        index.close()
    writer = ProjectWorkspaceDatasetWriter(project=project)
    original = BBoxAnnotation(id=10, class_id=1, bbox=(0, 0, 1, 1))
    missing = BBoxAnnotation(id=11, class_id=999, bbox=(0, 0, 1, 1))
    path = project.annotation_path_for_image(project.media_dir / "a.png")

    with pytest.raises(RuntimeError, match="interrupted"):
        with project._allow_undo_annotation_assignments(path, (original, missing)):
            other = writer.replace_annotations(
                media_id=second_id, annotations=[original], reason="other media"
            )
            assert not other.ok and "archived class" in other.error
            unknown = writer.replace_annotations(
                media_id=first_id, annotations=[missing], reason="missing class"
            )
            assert not unknown.ok and "class does not exist" in unknown.error
            project.set_access_mode(ProjectAccessMode.HISTORICAL_READ_ONLY)
            blocked = writer.replace_annotations(
                media_id=first_id, annotations=[original], reason="read only"
            )
            assert not blocked.ok
            project.set_access_mode(ProjectAccessMode.EDITABLE)
            raise RuntimeError("interrupted")

    result = writer.replace_annotations(
        media_id=first_id, annotations=[original], reason="after undo"
    )
    assert not result.ok and "archived class" in result.error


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
