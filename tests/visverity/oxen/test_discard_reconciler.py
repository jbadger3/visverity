from __future__ import annotations

from pathlib import Path
from uuid import uuid4

import orjson
import pytest

from visverity.oxen.discard_reconciler import (
    DiscardJob,
    DiscardReconciler,
    classify_repo_path,
    media_rel_path_for_annotation,
)
from visverity.oxen.oxen_manager import DiscardResult
from visverity.projects.project import Project, ProjectAccessMode


def _project(tmp_path: Path) -> Project:
    return Project.create(tmp_path / "demo.slproj")


def _reconciler(project: Project) -> DiscardReconciler:
    return DiscardReconciler(project)


def _add_media(project: Project, rel_path: str) -> int:
    index = project.get_index()
    try:
        return index.upsert_media(rel_path=rel_path)
    finally:
        index.close()


def test_classify_and_pair_paths() -> None:
    assert classify_repo_path("media/a/b.png") == "media"
    assert classify_repo_path("annotations/a/b.png.jsonl") == "annotation"
    assert classify_repo_path("metadata/media.csv") == "other"
    assert media_rel_path_for_annotation("annotations/a/b.png.jsonl") == "media/a/b.png"


@pytest.mark.parametrize(
    "mode", [ProjectAccessMode.HISTORICAL_READ_ONLY, ProjectAccessMode.BLOCKED]
)
@pytest.mark.parametrize(
    "items",
    [
        [["media/a.png", "U"]],
        [["media/a.png", "U"], ["annotations/a.png.jsonl", "M"]],
    ],
)
def test_discard_rejects_non_editable_project_before_oxen_request(
    tmp_path: Path, mode: ProjectAccessMode, items: list[list[str]]
) -> None:
    project = _project(tmp_path)
    _add_media(project, "media/a.png")
    media = project.media_dir / "a.png"
    annotation = project.annotations_dir / "a.png.jsonl"
    media.write_bytes(b"image")
    annotation.write_bytes(b"annotation")

    class Manager:
        def request(self, *args, **kwargs):
            pytest.fail("A non-editable discard must not reach Oxen")

    job = DiscardJob(Manager(), project, items)
    failures, finished = [], []
    job.failed.connect(failures.append)
    job.finished.connect(finished.append)
    reason = "Checkout state could not be verified"
    project.set_access_mode(
        mode, reason=reason if mode is ProjectAccessMode.BLOCKED else None
    )
    index_before = project.index_path.read_bytes()

    job.run()

    assert len(failures) == 1
    assert project.write_block_reason in failures[0]
    assert finished == []
    assert media.read_bytes() == b"image"
    assert annotation.read_bytes() == b"annotation"
    assert project.index_path.read_bytes() == index_before


def test_discard_requests_oxen_for_editable_project(tmp_path: Path) -> None:
    project = _project(tmp_path)
    calls = []

    class Manager:
        def request(self, action, data, **kwargs):
            calls.append((action, data))

    job = DiscardJob(Manager(), project, [["media/a.png", "U"]])
    failures = []
    job.failed.connect(failures.append)

    job.run()

    assert failures == []
    assert calls == [("discard_many", {"items": [["media/a.png", "U"]]})]


@pytest.mark.parametrize("letter", ["A", "U"])
def test_discarding_uncommitted_media_purges_row_and_annotation_file(
    tmp_path: Path, letter: str
) -> None:
    project = _project(tmp_path)
    _add_media(project, "media/sub/a.png")
    annotation_path = project.annotations_dir / "sub" / "a.png.jsonl"
    annotation_path.parent.mkdir(parents=True)
    annotation_path.write_text('{"class_id": 0}\n', encoding="utf-8")

    changed = _reconciler(project).reconcile(DiscardResult("media/sub/a.png", letter))

    assert changed is True
    assert not annotation_path.exists()
    index = project.get_index()
    try:
        assert (
            index.find_media_by_rel_path("media/sub/a.png", include_deleted=True)
            is None
        )
    finally:
        index.close()


def test_discarding_removed_media_undeletes_row(tmp_path: Path) -> None:
    project = _project(tmp_path)
    _add_media(project, "media/a.png")
    project.delete_image(project.media_dir / "a.png")

    changed = _reconciler(project).reconcile(DiscardResult("media/a.png", "D"))

    assert changed is True
    index = project.get_index()
    try:
        assert index.find_media_by_rel_path("media/a.png") is not None
    finally:
        index.close()


def test_discarding_modified_media_is_not_a_media_set_change(tmp_path: Path) -> None:
    project = _project(tmp_path)
    _add_media(project, "media/a.png")

    assert _reconciler(project).reconcile(DiscardResult("media/a.png", "M")) is False


def test_discarding_uncommitted_annotation_resets_counts_and_status(
    tmp_path: Path,
) -> None:
    project = _project(tmp_path)
    media_id = _add_media(project, "media/a.png")
    index = project.get_index()
    try:
        index.upsert_class(class_id=0, name="object", color=None)
        index.set_annotation_state(media_id, status="in_progress")
        index.replace_media_class_counts(media_id, {("bbox", 0): 2})
    finally:
        index.close()

    changed = _reconciler(project).reconcile(
        DiscardResult("annotations/a.png.jsonl", "U")
    )

    assert changed is False
    index = project.get_index()
    try:
        record = index.find_media_by_rel_path("media/a.png")
        assert record is not None
        assert record.annotation_status == "unstarted"
        assert record.annotation_count == 0
    finally:
        index.close()


def test_discard_reconciles_linked_annotation_without_a_source_mapping(
    tmp_path: Path,
) -> None:
    project = _project(tmp_path)
    import_id = str(uuid4())
    index = project.get_index()
    try:
        media_id = index.upsert_media(rel_path="train/dog.jpg")
        index._get_connection().execute(
            "UPDATE media SET is_linked = 1, import_id = ? WHERE id = ?",
            (import_id, media_id),
        )
        index.replace_media_class_counts(media_id, {("caption", -1): 2})
        media = index.get_media(media_id)
        assert media is not None
    finally:
        index.close()

    annotation = project.annotation_path_for_media(media)
    annotation.parent.mkdir(parents=True)
    annotation.write_text('{"id": 1, "annotation_type": "caption", "caption": "dog"}\n')
    relative = annotation.relative_to(project.path).as_posix()
    assert _reconciler(project).reconcile(DiscardResult(relative, "M")) is False

    index = project.get_index()
    try:
        media = index.get_media(media_id)
        assert media is not None
        assert media.annotation_count == 1
        assert media.annotation_status == "done"
    finally:
        index.close()


def test_discard_reconciles_only_the_matching_linked_import(tmp_path: Path) -> None:
    project = _project(tmp_path)
    index = project.get_index()
    try:
        records = [
            index.insert_imported_media(
                import_id=uuid4(),
                logical_path="images/dog.jpg",
                is_linked=True,
                source_relative_path="dog.jpg",
            )
            for _ in range(2)
        ]
        for record in records:
            index.replace_media_class_counts(record.id, {("caption", -1): 2})
    finally:
        index.close()
    annotation = project.annotation_path_for_media(records[1])
    annotation.parent.mkdir(parents=True)
    annotation.write_text('{"id": 1, "annotation_type": "caption", "caption": "dog"}\n')
    _reconciler(project).reconcile(
        DiscardResult(annotation.relative_to(project.path).as_posix(), "M")
    )
    index = project.get_index()
    try:
        assert index.get_media(records[0].id).annotation_count == 2
        assert index.get_media(records[1].id).annotation_count == 1
    finally:
        index.close()


def test_discard_project_media_does_not_remove_linked_media_with_same_relative_path(
    tmp_path: Path,
) -> None:
    project = _project(tmp_path)
    index = project.get_index()
    try:
        media_id = index.upsert_media(rel_path="media/train/dog.jpg")
        index._get_connection().execute(
            "UPDATE media SET is_linked = 1, import_id = ? WHERE id = ?",
            (str(uuid4()), media_id),
        )
    finally:
        index.close()

    assert (
        _reconciler(project).reconcile(DiscardResult("media/train/dog.jpg", "U"))
        is False
    )
    index = project.get_index()
    try:
        assert index.get_media(media_id) is not None
    finally:
        index.close()


@pytest.mark.parametrize(
    ("annotation_payload", "expected_class_counts"),
    [
        pytest.param(
            {
                "annotation_type": "bbox",
                "class_id": 0,
                "bbox": [10.0, 20.0, 30.0, 40.0],
            },
            [("bbox", 0, 1)],
            id="bounding-box",
        ),
        pytest.param(
            {"annotation_type": "caption", "caption": "A test image"},
            [("caption", -1, 1)],
            id="caption-without-class",
        ),
    ],
)
def test_discarding_modified_annotation_restores_counts_and_committed_status(
    tmp_path: Path,
    annotation_payload: dict[str, object],
    expected_class_counts: list[tuple[str, int, int]],
) -> None:
    project = _project(tmp_path)
    media_id = _add_media(project, "media/a.png")
    index = project.get_index()
    try:
        index.upsert_class(class_id=0, name="object", color=None)
        index.set_annotation_state(media_id, status="review")
        index.replace_media_class_counts(media_id, {("bbox", 0): 1})
    finally:
        index.close()
    project.archive_project_index()

    index = project.get_index()
    try:
        index.set_annotation_state(media_id, status="done")
        index.replace_media_class_counts(media_id, {("bbox", 0): 5})
    finally:
        index.close()
    annotation_path = project.annotations_dir / "a.png.jsonl"
    annotation_path.write_bytes(
        orjson.dumps(
            {
                "id": 1,
                "image_id": media_id,
                **annotation_payload,
            }
        )
        + b"\n"
    )

    _reconciler(project).reconcile(DiscardResult("annotations/a.png.jsonl", "M"))

    index = project.get_index()
    try:
        record = index.find_media_by_rel_path("media/a.png")
        assert record is not None
        assert record.annotation_status == "review"
        assert record.annotation_count == 1
        assert record.has_annotations is True
        class_counts = (
            index._get_connection()
            .execute(
                "SELECT annotation_type, class_id, count FROM media_class_counts WHERE media_id = ?",
                (media_id,),
            )
            .fetchall()
        )
        assert [tuple(row) for row in class_counts] == expected_class_counts
    finally:
        index.close()


def test_reconcile_many_handles_a_batch_and_reads_the_committed_csv_once(
    tmp_path: Path, monkeypatch
) -> None:
    project = _project(tmp_path)
    for name in ("a", "b", "c"):
        _add_media(project, f"media/{name}.png")
    index = project.get_index()
    try:
        index.upsert_class(class_id=0, name="object", color=None)
        for name in ("a", "b"):
            record = index.find_media_by_rel_path(f"media/{name}.png")
            index.set_annotation_state(record.id, status="in_progress")
            index.replace_media_class_counts(record.id, {("bbox", 0): 3})
    finally:
        index.close()
    uncommitted = project.annotations_dir / "c.png.jsonl"
    uncommitted.parent.mkdir(parents=True, exist_ok=True)
    uncommitted.write_text('{"class_id": 0}\n', encoding="utf-8")

    reconciler = _reconciler(project)
    loads: list[int] = []
    original = reconciler._load_committed_states
    monkeypatch.setattr(
        reconciler, "_load_committed_states", lambda: (loads.append(1), original())[1]
    )

    changed = reconciler.reconcile_many(
        [
            DiscardResult("annotations/a.png.jsonl", "U"),
            DiscardResult("annotations/b.png.jsonl", "U"),
            DiscardResult("media/c.png", "U"),
        ]
    )

    assert changed is True
    assert loads == [1]
    assert not uncommitted.exists()
    index = project.get_index()
    try:
        assert (
            index.find_media_by_rel_path("media/a.png").annotation_status == "unstarted"
        )
        assert (
            index.find_media_by_rel_path("media/b.png").annotation_status == "unstarted"
        )
        assert index.find_media_by_rel_path("media/c.png", include_deleted=True) is None
    finally:
        index.close()
    assert reconciler._committed_states is None
