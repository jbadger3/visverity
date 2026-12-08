from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import cast
from unittest.mock import Mock

import pytest

from visverity.annotation.types import Annotation, BBoxAnnotation
from visverity.dataset.domain import DatasetQuery
from visverity.dataset.project_workspace_dataset_provider import (
    ProjectWorkspaceDatasetProvider,
)
from visverity.dataset.project_workspace_dataset_writer import (
    ProjectWorkspaceDatasetWriter,
)
from visverity.dataset.workspace_dataset_protocols import WorkspaceDatasetWriteResult
from visverity.projects.project import AnnotationLoadResult, Project, SaveResult


@pytest.mark.parametrize("operation", ["replace", "update", "delete"])
@pytest.mark.parametrize("load_fails", [False, True])
def test_mutations_preflight_and_save_under_lock(
    operation: str, load_fails: bool
) -> None:
    media_path = Path("media/a.png")
    annotation_path = Path("annotations/a.png.jsonl")
    original = BBoxAnnotation(id=1, class_id=1, bbox=(0.0, 0.0, 1.0, 1.0))
    replacement = BBoxAnnotation(id=1, class_id=2, bbox=(1.0, 1.0, 2.0, 2.0))
    events: list[str] = []

    @contextmanager
    def mutation(media_id: int) -> Iterator[None]:
        assert media_id == 7
        events.append("enter")
        try:
            yield
        finally:
            events.append("exit")

    def load(path: Path, *, for_mutation: bool) -> AnnotationLoadResult:
        assert path == media_path
        assert for_mutation
        events.append("load")
        return AnnotationLoadResult(
            annotation_path=annotation_path,
            annotations=[original],
            error="bad JSONL" if load_fails else None,
        )

    def save(media_id: int, annotations: list[Annotation]) -> SaveResult:
        assert media_id == 7
        assert annotations == ([] if operation == "delete" else [replacement])
        events.append("save")
        return SaveResult(annotation_path=annotation_path)

    project = Mock()
    project.annotation_mutation.side_effect = mutation
    project.load_annotations_for_image.side_effect = load
    project.save_media_annotations.side_effect = save
    writer = ProjectWorkspaceDatasetWriter(project=cast(Project, project))
    writer._resolve_media_path = Mock(return_value=media_path)

    if operation == "replace":
        result = writer.replace_annotations(
            media_id=7, annotations=[replacement], reason="test"
        )
    elif operation == "update":
        result = writer.update_annotation(
            media_id=7, annotation_key="id:1", annotation=replacement
        )
    else:
        result = writer.delete_annotations(
            media_id=7, annotation_keys=["id:1"], reason="test"
        )

    assert result.ok is not load_fails
    assert result.error == ("bad JSONL" if load_fails else None)
    assert result.load_failed is load_fails
    assert events == (
        ["enter", "load", "exit"] if load_fails else ["enter", "load", "save", "exit"]
    )


@pytest.mark.parametrize("operation", ["replace", "update", "delete"])
@pytest.mark.parametrize("failure_point", ["lock", "resolve", "load", "save"])
def test_mutation_exceptions_are_error_results(
    operation: str, failure_point: str
) -> None:
    media_path = Path("media/a.png")
    annotation = BBoxAnnotation(id=1, class_id=1, bbox=(0.0, 0.0, 1.0, 1.0))
    project = Mock()

    @contextmanager
    def mutation(media_id: int) -> Iterator[None]:
        if failure_point == "lock":
            raise RuntimeError("lock failed")
        yield

    project.annotation_mutation.side_effect = mutation
    project.load_annotations_for_image.return_value = AnnotationLoadResult(
        annotation_path=Path("annotations/a.png.jsonl"), annotations=[annotation]
    )
    if failure_point == "load":
        project.load_annotations_for_image.side_effect = RuntimeError("load failed")
    if failure_point == "save":
        project.save_media_annotations.side_effect = RuntimeError("save failed")
    writer = ProjectWorkspaceDatasetWriter(project=cast(Project, project))
    writer._resolve_media_path = Mock(return_value=media_path)
    if failure_point == "resolve":
        writer._resolve_media_path.side_effect = RuntimeError("resolve failed")

    if operation == "replace":
        result = writer.replace_annotations(
            media_id=7, annotations=[annotation], reason="test"
        )
    elif operation == "update":
        result = writer.update_annotation(
            media_id=7, annotation_key="id:1", annotation=annotation
        )
    else:
        result = writer.delete_annotations(
            media_id=7, annotation_keys=["id:1"], reason="test"
        )

    assert not result.ok
    assert result.error is not None
    assert f"{failure_point} failed" in result.error
    assert result.load_failed


@pytest.mark.parametrize("operation", ["replace", "update", "delete"])
@pytest.mark.parametrize("published", [False, True])
@pytest.mark.parametrize("load_failed", [False, True])
def test_save_error_preserves_publication_status(
    operation: str, published: bool, load_failed: bool
) -> None:
    annotation = BBoxAnnotation(id=1, class_id=1, bbox=(0.0, 0.0, 1.0, 1.0))
    project = Mock()

    @contextmanager
    def mutation(media_id: int) -> Iterator[None]:
        yield

    project.annotation_mutation.side_effect = mutation
    project.load_annotations_for_image.return_value = AnnotationLoadResult(
        annotation_path=Path("a.jsonl"), annotations=[annotation]
    )
    project.save_media_annotations.return_value = Mock(
        ok=False, error="save failed", published=published, load_failed=load_failed
    )
    writer = ProjectWorkspaceDatasetWriter(project=cast(Project, project))
    writer._resolve_media_path = Mock(return_value=Path("a.png"))

    if operation == "replace":
        result = writer.replace_annotations(
            media_id=7, annotations=[annotation], reason="test"
        )
    elif operation == "update":
        result = writer.update_annotation(
            media_id=7, annotation_key="id:1", annotation=annotation
        )
    else:
        result = writer.delete_annotations(
            media_id=7, annotation_keys=["id:1"], reason="test"
        )

    assert not result.ok
    assert result.error == "save failed"
    assert result.published is published
    assert result.load_failed is load_failed


@pytest.mark.parametrize("operation", ["replace", "update", "delete"])
def test_failed_preflight_requires_explicit_reload(
    tmp_path: Path, operation: str
) -> None:
    project = Project(path=tmp_path / "writer.slproj")
    project.initialize()
    project.save_classes([{"id": 1, "name": "person", "color": None}])
    media_path = project.path / "media/a.png"
    index = project.get_index()
    try:
        media_id = index.upsert_media(rel_path="media/a.png", width=10, height=10)
    finally:
        index.close()
    annotation = BBoxAnnotation(id=1, class_id=1, bbox=(0.0, 0.0, 1.0, 1.0))
    annotation_path = project.annotation_path_for_image(media_path)
    assert project.save_annotations(annotation_path, [annotation]).ok
    good_data = annotation_path.read_bytes()
    annotation_path.write_bytes(b"not valid JSON\n")
    writer = ProjectWorkspaceDatasetWriter(project=project)

    def mutate() -> WorkspaceDatasetWriteResult:
        if operation == "replace":
            return writer.replace_annotations(
                media_id=media_id, annotations=[annotation], reason="test"
            )
        if operation == "update":
            return writer.update_annotation(
                media_id=media_id, annotation_key="id:1", annotation=annotation
            )
        return writer.delete_annotations(
            media_id=media_id, annotation_keys=["id:1"], reason="test"
        )

    result = mutate()
    assert not result.ok
    assert result.error
    assert annotation_path.read_bytes() == b"not valid JSON\n"

    annotation_path.write_bytes(good_data)
    result = mutate()
    assert not result.ok
    assert result.error
    assert annotation_path.read_bytes() == good_data

    assert project.load_annotations_for_image(media_path).ok
    assert mutate().ok


@pytest.mark.parametrize("operation", ["replace", "update", "delete"])
def test_missing_indexed_annotations_block_mutation(
    tmp_path: Path, operation: str
) -> None:
    project = Project(path=tmp_path / "writer.slproj")
    project.initialize()
    project.save_classes([{"id": 1, "name": "person", "color": None}])
    index = project.get_index()
    try:
        media_id = index.upsert_media(rel_path="media/a.png", width=10, height=10)
    finally:
        index.close()
    annotation = BBoxAnnotation(id=1, class_id=1, bbox=(0.0, 0.0, 1.0, 1.0))
    assert project.save_media_annotations(media_id, [annotation]).ok
    annotation_path = project.annotation_path_for_image(project.path / "media/a.png")
    annotation_path.unlink()
    writer = ProjectWorkspaceDatasetWriter(project=project)

    if operation == "replace":
        result = writer.replace_annotations(
            media_id=media_id, annotations=[annotation], reason="test"
        )
    elif operation == "update":
        result = writer.update_annotation(
            media_id=media_id, annotation_key="id:1", annotation=annotation
        )
    else:
        result = writer.delete_annotations(
            media_id=media_id, annotation_keys=["id:1"], reason="test"
        )

    assert not result.ok
    assert result.error and "Missing required annotation JSONL" in result.error
    assert not annotation_path.exists()


@pytest.mark.parametrize("operation", ["replace", "update", "delete"])
def test_pending_reconciliation_failure_blocks_mutation(
    tmp_path: Path, operation: str
) -> None:
    project = Project(path=tmp_path / "writer.slproj")
    project.initialize()
    project.save_classes([{"id": 1, "name": "person", "color": None}])
    index = project.get_index()
    try:
        media_id = index.upsert_media(rel_path="media/a.png", width=10, height=10)
    finally:
        index.close()
    annotation = BBoxAnnotation(id=1, class_id=1, bbox=(0.0, 0.0, 1.0, 1.0))
    assert project.save_media_annotations(media_id, [annotation]).ok
    annotation_path = project.annotation_path_for_image(project.path / "media/a.png")
    index = project.get_index()
    try:
        index.mark_annotation_pending(media_id)
    finally:
        index.close()
    annotation_path.unlink()
    writer = ProjectWorkspaceDatasetWriter(project=project)

    if operation == "replace":
        result = writer.replace_annotations(
            media_id=media_id, annotations=[annotation], reason="test"
        )
    elif operation == "update":
        result = writer.update_annotation(
            media_id=media_id, annotation_key="id:1", annotation=annotation
        )
    else:
        result = writer.delete_annotations(
            media_id=media_id, annotation_keys=["id:1"], reason="test"
        )

    assert not result.ok
    assert result.load_failed
    assert result.error and "Pending annotation reconciliation failed" in result.error
    assert not annotation_path.exists()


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
