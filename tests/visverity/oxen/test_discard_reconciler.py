from __future__ import annotations

from pathlib import Path

import orjson
import pytest

from visverity.oxen.discard_reconciler import (
    DiscardReconciler,
    DiscardJob,
    _PrepareWorker,
    _ReconcileWorker,
    classify_repo_path,
    media_rel_path_for_annotation,
)
from visverity.oxen.oxen_manager import DiscardResult
from visverity.projects.project import Project
from visverity.projects.project_index import ProjectIndex
from visverity.projects.external_mutation import (
    ExternalMutationInProgress,
    ExternalMutationLease,
    check_external_mutation,
)
from visverity.projects.project_index import (
    DISCARD_DELETED_ABSENT,
    DISCARD_DELETED_MEDIA,
    DISCARD_UNCOMMITTED_MEDIA,
)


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
        assert index.find_media_including_deleted("media/sub/a.png") is None
    finally:
        index.close()


def test_discard_sync_failure_preserves_media_and_pending_marker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = _project(tmp_path)
    media_id = _add_media(project, "media/sub/a.png")
    annotation_path = project.annotations_dir / "sub" / "a.png.jsonl"
    annotation_path.parent.mkdir(parents=True)
    annotation_path.write_text('{"class_id": 0}\n', encoding="utf-8")
    synced: list[Path] = []

    def fail_sync(path: Path) -> None:
        synced.append(path)
        assert not annotation_path.exists()
        raise OSError("sync failed")

    monkeypatch.setattr("visverity.oxen.discard_reconciler.sync_directory", fail_sync)
    with pytest.raises(OSError, match="sync failed"):
        _reconciler(project).reconcile(DiscardResult("media/sub/a.png", "U"))

    assert synced == [annotation_path.parent]
    index = ProjectIndex(project.index_path)
    try:
        assert index.find_media_by_rel_path("media/sub/a.png") is not None
        assert index.pending_annotation_media() == [media_id]
    finally:
        index.close()


@pytest.mark.parametrize("letter", ["A", "U"])
@pytest.mark.parametrize("present", [False, True])
def test_annotation_discard_sync_failure_preserves_pending_marker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, letter: str, present: bool
) -> None:
    project = _project(tmp_path)
    media_id = _add_media(project, "media/sub/a.png")
    annotation_path = project.annotations_dir / "sub" / "a.png.jsonl"
    annotation_path.parent.mkdir(parents=True)
    if present:
        annotation_path.write_text('{"class_id": 0}\n', encoding="utf-8")
    synced: list[Path] = []

    def fail_sync(path: Path) -> None:
        synced.append(path)
        raise OSError("sync failed")

    monkeypatch.setattr("visverity.oxen.discard_reconciler.sync_directory", fail_sync)
    with pytest.raises(OSError, match="sync failed"):
        _reconciler(project).reconcile(
            DiscardResult("annotations/sub/a.png.jsonl", letter)
        )
    assert synced == [annotation_path.parent]
    assert annotation_path.exists() is present
    index = ProjectIndex(project.index_path)
    try:
        assert index.find_media_by_rel_path("media/sub/a.png") is not None
        assert index.pending_annotation_media() == [media_id]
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


def test_annotation_load_failure_is_latched_until_successful_reload(
    tmp_path: Path,
) -> None:
    project = _project(tmp_path)
    media_id = _add_media(project, "media/a.png")
    image_path = project.media_dir / "a.png"
    annotation_path = project.annotation_path_for_image(image_path)
    annotation_path.write_bytes(b"bad json\n")
    index = project.get_index()
    try:
        reconciler = _reconciler(project)
        with pytest.raises(ValueError, match="Unable to load annotations"):
            reconciler._apply_annotation_state(
                index, media_id, "media/a.png", restored=True
            )
    finally:
        index.close()

    failed_load = project.load_annotations_for_image(image_path, for_mutation=True)
    assert not failed_load.ok

    annotation_path.write_text("", encoding="utf-8")
    assert not project.load_annotations_for_image(image_path, for_mutation=True).ok
    assert project.load_annotations_for_image(image_path).ok
    assert project.load_annotations_for_image(image_path, for_mutation=True).ok


@pytest.mark.parametrize("letter", ["M", "D"])
def test_missing_restored_annotation_failure_is_propagated_and_latched(
    tmp_path: Path, letter: str
) -> None:
    project = _project(tmp_path)
    _add_media(project, "media/a.png")
    image_path = project.media_dir / "a.png"
    annotation = project.annotation_path_for_image(image_path)
    annotation.write_text("", encoding="utf-8")
    lease = ExternalMutationLease(project.path)
    _PrepareWorker(project, [["annotations/a.png.jsonl", letter]], lease).run()
    annotation.unlink()
    worker = _ReconcileWorker(
        project, [DiscardResult("annotations/a.png.jsonl", letter)]
    )
    try:
        with pytest.raises(ValueError, match="Missing restored annotation") as exc:
            worker.run()
        assert worker.annotation_load_failure == (image_path, str(exc.value))
        job = DiscardJob(None, project, [])
        failures: list[dict[str, object]] = []
        job.annotationLoadFailed.connect(failures.append)
        job._reconcile_failed(worker, str(exc.value))
        assert failures == [
            {
                "project_path": project.path,
                "media_path": image_path,
                "error": str(exc.value),
            }
        ]
    finally:
        lease.end()

    annotation.write_text("", encoding="utf-8")
    assert not project.load_annotations_for_image(image_path, for_mutation=True).ok
    assert project.load_annotations_for_image(image_path).ok
    assert project.load_annotations_for_image(image_path, for_mutation=True).ok
    assert _pending(project) == []


def test_discarding_uncommitted_annotation_resets_counts_and_status(
    tmp_path: Path,
) -> None:
    project = _project(tmp_path)
    media_id = _add_media(project, "media/a.png")
    index = project.get_index()
    try:
        index.set_annotation_state(
            media_id, status="in_progress", has_annotations=True, object_count=2
        )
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
        assert record.object_count == 0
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
            [(0, 1)],
            id="bounding-box",
        ),
        pytest.param(
            {"annotation_type": "caption", "caption": "A test image"},
            [],
            id="caption-without-class",
        ),
    ],
)
def test_discarding_modified_annotation_restores_counts_and_committed_status(
    tmp_path: Path,
    annotation_payload: dict[str, object],
    expected_class_counts: list[tuple[int, int]],
) -> None:
    project = _project(tmp_path)
    media_id = _add_media(project, "media/a.png")
    index = project.get_index()
    try:
        index.upsert_class(class_id=0, name="object", color=None)
        index.set_annotation_state(
            media_id, status="review", has_annotations=True, object_count=1
        )
    finally:
        index.close()
    project.archive_project_index()

    index = project.get_index()
    try:
        index.set_annotation_state(
            media_id, status="done", has_annotations=True, object_count=5
        )
        index.replace_media_class_counts(media_id, {0: 5}, object_count=5)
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
        assert record.object_count == 1
        assert record.has_annotations is True
        class_counts = (
            index._get_connection()
            .execute(
                "SELECT class_id, count FROM media_class_counts WHERE media_id = ?",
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
        for name in ("a", "b"):
            record = index.find_media_by_rel_path(f"media/{name}.png")
            index.set_annotation_state(
                record.id, status="in_progress", has_annotations=True, object_count=3
            )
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
        assert index.find_media_including_deleted("media/c.png") is None
    finally:
        index.close()
    assert reconciler._committed_states is None


def _pending(project: Project) -> list[int]:
    index = ProjectIndex(project.index_path)
    try:
        return index.pending_annotation_media()
    finally:
        index.close()


@pytest.mark.parametrize("contents", [b"not json\n", None])
def test_discard_preflight_blocks_invalid_or_missing_annotations(
    tmp_path: Path, contents: bytes | None
) -> None:
    project = _project(tmp_path)
    media_id = _add_media(project, "media/a.png")
    index = project.get_index()
    index.set_annotation_state(
        media_id, status="done", has_annotations=True, object_count=1
    )
    index.close()
    if contents is not None:
        (project.annotations_dir / "a.png.jsonl").write_bytes(contents)
    lease = ExternalMutationLease(project.path)
    worker = _PrepareWorker(project, [["annotations/a.png.jsonl", "M"]], lease)
    with pytest.raises(ValueError):
        worker.run()
    assert _pending(project) == []
    check_external_mutation(project.path)


def test_discard_marks_before_file_changes_and_keeps_marker_on_failure(
    tmp_path: Path,
) -> None:
    project = _project(tmp_path)
    media_id = _add_media(project, "media/a.png")
    lease = ExternalMutationLease(project.path)
    _PrepareWorker(project, [["annotations/a.png.jsonl", "U"]], lease).run()
    try:
        assert _pending(project) == [media_id]
        with pytest.raises(ExternalMutationInProgress):
            check_external_mutation(project.path)
        with pytest.raises(ExternalMutationInProgress):
            ExternalMutationLease(project.path).begin()
    finally:
        lease.end()
    check_external_mutation(project.path)
    assert _pending(project) == [media_id]


def test_reconciliation_failure_rolls_back_batch_and_preserves_markers(
    tmp_path: Path,
) -> None:
    project = _project(tmp_path)
    ids = [_add_media(project, f"media/{name}.png") for name in ("a", "b")]
    for name in ("a", "b"):
        (project.annotations_dir / f"{name}.png.jsonl").write_bytes(
            orjson.dumps(
                {"id": 1, "image_id": 1, "annotation_type": "caption", "caption": name}
            )
            + b"\n"
        )
    lease = ExternalMutationLease(project.path)
    _PrepareWorker(
        project,
        [["annotations/a.png.jsonl", "M"], ["annotations/b.png.jsonl", "M"]],
        lease,
    ).run()
    assert _pending(project) == ids
    (project.annotations_dir / "b.png.jsonl").write_text("bad", encoding="utf-8")
    worker = _ReconcileWorker(
        project,
        [DiscardResult(f"annotations/{name}.png.jsonl", "M") for name in ("a", "b")],
    )
    try:
        with pytest.raises(ValueError):
            worker.run()
    finally:
        lease.end()
    assert _pending(project) == ids
    index = ProjectIndex(project.index_path)
    try:
        assert [index.get_media(media_id).object_count for media_id in ids] == [0, 0]
    finally:
        index.close()


def test_discard_reconciles_and_clears_marker_after_success(tmp_path: Path) -> None:
    project = _project(tmp_path)
    media_id = _add_media(project, "media/a.png")
    annotation = project.annotations_dir / "a.png.jsonl"
    annotation.write_bytes(
        orjson.dumps(
            {
                "id": 1,
                "image_id": media_id,
                "annotation_type": "caption",
                "caption": "old",
            }
        )
        + b"\n"
    )
    lease = ExternalMutationLease(project.path)
    _PrepareWorker(project, [["annotations/a.png.jsonl", "U"]], lease).run()
    try:
        assert _pending(project) == [media_id]
        annotation.unlink()
        _ReconcileWorker(project, [DiscardResult("annotations/a.png.jsonl", "U")]).run()
    finally:
        lease.end()
    assert _pending(project) == []


def test_job_releases_lease_on_manager_failure(tmp_path: Path) -> None:
    project = _project(tmp_path)
    media_id = _add_media(project, "media/a.png")

    class Manager:
        def request(self, action, data, *, on_finished, on_failed):
            assert action == "discard_many"
            assert _pending(project) == [media_id]
            with pytest.raises(ExternalMutationInProgress):
                check_external_mutation(project.path)
            on_failed("partial failure")

    job = DiscardJob(Manager(), project, [["annotations/a.png.jsonl", "U"]])
    _PrepareWorker(project, job._items, job._lease).run()
    errors = []
    job.failed.connect(errors.append)
    job._prepared({})
    assert len(errors) == 1
    assert "partial failure" in errors[0]
    check_external_mutation(project.path)
    assert _pending(project) == [media_id]


def test_lease_failure_does_not_release_another_owner(tmp_path: Path) -> None:
    owner = ExternalMutationLease(tmp_path)
    other = ExternalMutationLease(tmp_path / ".")
    owner.begin()
    try:
        with pytest.raises(ExternalMutationInProgress):
            other.begin()
        other.end()
        with pytest.raises(ExternalMutationInProgress):
            check_external_mutation(tmp_path)
    finally:
        owner.end()


def test_tracked_annotation_deletion_requires_repair_and_successful_reload(
    tmp_path: Path,
) -> None:
    project = _project(tmp_path)
    media_id = _add_media(project, "media/a.png")
    index = project.get_index()
    try:
        index.set_annotation_state(
            media_id, status="done", has_annotations=True, object_count=1
        )
    finally:
        index.close()
    path = project.annotations_dir / "a.png.jsonl"
    media_path = project.media_dir / "a.png"
    lease = ExternalMutationLease(project.path)
    worker = _PrepareWorker(project, [["annotations/a.png.jsonl", "D"]], lease)

    with pytest.raises(ValueError, match="Missing required annotation"):
        worker.run()
    assert _pending(project) == []

    path.write_bytes(
        orjson.dumps(
            {
                "id": 1,
                "image_id": media_id,
                "annotation_type": "caption",
                "caption": "repaired",
            }
        )
        + b"\n"
    )
    # Repair alone is insufficient: a non-mutation reload must clear the error.
    with pytest.raises(ValueError, match="Missing required annotation"):
        worker.run()
    assert project.load_annotations_for_image(media_path).ok
    worker.run()
    try:
        assert _pending(project) == [media_id]
        _ReconcileWorker(project, [DiscardResult("annotations/a.png.jsonl", "D")]).run()
        assert _pending(project) == []
    finally:
        lease.end()


def test_tracked_annotation_deletion_without_indexed_objects_can_be_restored(
    tmp_path: Path,
) -> None:
    project = _project(tmp_path)
    media_id = _add_media(project, "media/a.png")
    lease = ExternalMutationLease(project.path)
    _PrepareWorker(project, [["annotations/a.png.jsonl", "D"]], lease).run()
    try:
        assert _pending(project) == [media_id]
        (project.annotations_dir / "a.png.jsonl").write_text("", encoding="utf-8")
        _ReconcileWorker(project, [DiscardResult("annotations/a.png.jsonl", "D")]).run()
        assert _pending(project) == []
    finally:
        lease.end()


@pytest.mark.parametrize("letter", ["M", "U"])
def test_annotation_discard_reconciles_deleted_media_without_undeleting(
    tmp_path: Path, letter: str
) -> None:
    project = _project(tmp_path)
    media_id = _add_media(project, "media/a.png")
    annotation = project.annotations_dir / "a.png.jsonl"
    annotation.write_bytes(
        orjson.dumps(
            {
                "id": 1,
                "image_id": media_id,
                "annotation_type": "bbox",
                "class_id": 0,
                "bbox": [1.0, 2.0, 3.0, 4.0],
            }
        )
        + b"\n"
    )
    index = project.get_index()
    try:
        index.upsert_class(class_id=0, name="object", color=None)
        index.set_annotation_state(
            media_id, status="done", has_annotations=True, object_count=1
        )
        index.delete_media(media_id)
        before = index.find_media_including_deleted("media/a.png")
    finally:
        index.close()

    lease = ExternalMutationLease(project.path)
    _PrepareWorker(project, [["annotations/a.png.jsonl", letter]], lease).run()
    try:
        assert _pending(project) == [media_id]
        if letter == "U":
            annotation.unlink()
        _ReconcileWorker(
            project, [DiscardResult("annotations/a.png.jsonl", letter)]
        ).run()
    finally:
        lease.end()

    assert _pending(project) == []
    index = project.get_index()
    try:
        after = index.find_media_including_deleted("media/a.png")
        assert after.is_deleted
        assert (
            after.deleted_at,
            after.deleted_in_run_id,
            after.deleted_commit_hash,
            after.deletion_reason,
        ) == (
            before.deleted_at,
            before.deleted_in_run_id,
            before.deleted_commit_hash,
            before.deletion_reason,
        )
        assert after.object_count == (1 if letter == "M" else 0)
        assert index.find_media_by_rel_path("media/a.png") is None
        counts = index._get_connection().execute(
            "SELECT class_id, count FROM media_class_counts WHERE media_id = ?",
            (media_id,),
        )
        assert [tuple(row) for row in counts] == ([(0, 1)] if letter == "M" else [])
    finally:
        index.close()


def test_deleted_media_reconciliation_failure_preserves_marker_and_tombstone(
    tmp_path: Path,
) -> None:
    project = _project(tmp_path)
    media_id = _add_media(project, "media/a.png")
    annotation = project.annotations_dir / "a.png.jsonl"
    annotation.write_text("", encoding="utf-8")
    index = project.get_index()
    try:
        index.delete_media(media_id)
        before = index.find_media_including_deleted("media/a.png")
    finally:
        index.close()
    lease = ExternalMutationLease(project.path)
    _PrepareWorker(project, [["annotations/a.png.jsonl", "M"]], lease).run()
    try:
        annotation.write_text("invalid", encoding="utf-8")
        with pytest.raises(ValueError):
            _ReconcileWorker(
                project, [DiscardResult("annotations/a.png.jsonl", "M")]
            ).run()
    finally:
        lease.end()
    assert _pending(project) == [media_id]
    index = ProjectIndex(project.index_path)
    try:
        after = index.find_media_including_deleted("media/a.png")
        assert after.is_deleted
        assert after.deleted_at == before.deleted_at
        assert after.deletion_reason == before.deletion_reason
        assert after.object_count == before.object_count
    finally:
        index.close()
    with pytest.raises(ValueError, match="Unable to load annotations") as exc_info:
        project.get_index()
    assert str(annotation) in str(exc_info.value)


@pytest.mark.parametrize("letter", ["A", "U"])
@pytest.mark.parametrize("annotation_present", [False, True])
@pytest.mark.parametrize("media_present", [False, True])
@pytest.mark.parametrize("paired", [False, True])
def test_interrupted_uncommitted_media_discard_recovers(
    tmp_path: Path,
    letter: str,
    annotation_present: bool,
    media_present: bool,
    paired: bool,
) -> None:
    project = _project(tmp_path)
    media_id = _add_media(project, "media/a.png")
    media_path = project.media_dir / "a.png"
    media_path.write_bytes(b"image")
    annotation = project.annotations_dir / "a.png.jsonl"
    annotation.write_bytes(
        orjson.dumps(
            {
                "id": 1,
                "image_id": media_id,
                "annotation_type": "caption",
                "caption": "caption",
            }
        )
        + b"\n"
    )
    index = project.get_index()
    try:
        index.set_annotation_state(
            media_id, status="done", has_annotations=True, object_count=1
        )
    finally:
        index.close()
    lease = ExternalMutationLease(project.path)
    items = [["media/a.png", letter]]
    if paired:
        items.insert(0, ["annotations/a.png.jsonl", letter])
    _PrepareWorker(project, items, lease).run()
    if not media_present:
        media_path.unlink()
    if not annotation_present:
        annotation.unlink()
    lease.end()

    if media_present and not annotation_present:
        with pytest.raises(ValueError, match="Missing required annotation"):
            Project(project.path).get_index()
        assert _pending(project) == [media_id]
        assert media_path.exists()
        assert not annotation.exists()
        return

    index = Project(project.path).get_index()
    try:
        assert index.pending_annotation_media() == []
        record = index.get_media(media_id, include_deleted=True)
        if media_present:
            assert record is not None
            assert record.object_count == 1
        else:
            assert record is None
    finally:
        index.close()
    assert media_path.exists() is media_present
    assert annotation.exists() is media_present


@pytest.mark.parametrize(
    "failure", ["media_sync", "unlink", "annotation_sync", "purge"]
)
def test_uncommitted_media_recovery_failure_preserves_intent_and_retries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    project = _project(tmp_path)
    media_id = _add_media(project, "media/a.png")
    media = project.media_dir / "a.png"
    media.write_bytes(b"image")
    annotation = project.annotations_dir / "a.png.jsonl"
    annotation.write_text("", encoding="utf-8")
    lease = ExternalMutationLease(project.path)
    _PrepareWorker(project, [["media/a.png", "U"]], lease).run()
    media.unlink()
    lease.end()

    from visverity.projects import project as project_module

    sync_directory = project_module.sync_directory

    def fail_sync(path: Path) -> None:
        if path == (
            project.media_dir if failure == "media_sync" else project.annotations_dir
        ):
            raise OSError("sync failed")
        sync_directory(path)

    def fail_purge(index: ProjectIndex, rel_path: str) -> bool:
        raise ValueError("purge failed")

    def fail_unlink(path: Path, missing_ok: bool = False) -> None:
        raise OSError("unlink failed")

    with monkeypatch.context() as patch:
        if failure == "purge":
            patch.setattr(ProjectIndex, "purge_media_by_rel_path", fail_purge)
        elif failure == "unlink":
            patch.setattr(Path, "unlink", fail_unlink)
        else:
            patch.setattr(project_module, "sync_directory", fail_sync)
        with pytest.raises(ValueError, match="failed"):
            Project(project.path).get_index()

    index = ProjectIndex(project.index_path)
    try:
        assert index.pending_restore_sha256(media_id) == DISCARD_UNCOMMITTED_MEDIA
        assert index.get_media(media_id) is not None
    finally:
        index.close()
    assert annotation.exists() is (failure in ("media_sync", "unlink"))
    index = Project(project.path).get_index()
    try:
        assert index.get_media(media_id, include_deleted=True) is None
        assert index.pending_annotation_media() == []
    finally:
        index.close()


@pytest.mark.parametrize("failure", ["malformed", "missing_media_target"])
def test_uncommitted_media_recovery_rejects_unreadable_surviving_data(
    tmp_path: Path, failure: str
) -> None:
    project = _project(tmp_path)
    media_id = _add_media(project, "media/a.png")
    media = project.media_dir / "a.png"
    media.write_bytes(b"image")
    annotation = project.annotations_dir / "a.png.jsonl"
    annotation.write_text("", encoding="utf-8")
    lease = ExternalMutationLease(project.path)
    _PrepareWorker(project, [["media/a.png", "U"]], lease).run()
    lease.end()
    if failure == "malformed":
        annotation.write_text("invalid", encoding="utf-8")
    else:
        media.unlink()
        try:
            media.symlink_to(project.media_dir / "missing.png")
        except OSError:
            pytest.skip("symlinks are unavailable")

    with pytest.raises(ValueError, match="Cannot recover uncommitted media discard"):
        Project(project.path).get_index()
    index = ProjectIndex(project.index_path)
    try:
        assert index.pending_restore_sha256(media_id) == DISCARD_UNCOMMITTED_MEDIA
        assert index.get_media(media_id) is not None
    finally:
        index.close()
    assert annotation.exists()


def test_uncommitted_media_recovery_reconciles_unannotated_surviving_media(
    tmp_path: Path,
) -> None:
    project = _project(tmp_path)
    media_id = _add_media(project, "media/a.png")
    (project.media_dir / "a.png").write_bytes(b"image")
    lease = ExternalMutationLease(project.path)
    _PrepareWorker(project, [["media/a.png", "A"]], lease).run()
    lease.end()

    index = Project(project.path).get_index()
    try:
        assert index.get_media(media_id) is not None
        assert index.pending_annotation_media() == []
    finally:
        index.close()


def _delete_annotated_media(project: Project) -> tuple[int, Path, bytes]:
    media_id = _add_media(project, "media/a.png")
    media_path = project.media_dir / "a.png"
    media_path.write_bytes(b"image")
    annotation = project.annotations_dir / "a.png.jsonl"
    payload = (
        orjson.dumps(
            {
                "id": 1,
                "image_id": media_id,
                "annotation_type": "bbox",
                "class_id": 0,
                "bbox": [1.0, 2.0, 3.0, 4.0],
            }
        )
        + b"\n"
    )
    annotation.write_bytes(payload)
    index = project.get_index()
    try:
        index.upsert_class(class_id=0, name="object", color=None)
        index.replace_media_class_counts(media_id, {0: 1}, object_count=1)
    finally:
        index.close()
    project.delete_image(media_path)
    return media_id, annotation, payload


@pytest.mark.parametrize("published", [False, True])
def test_deleted_source_discard_recovers_across_restart(
    tmp_path: Path, published: bool
) -> None:
    project = _project(tmp_path)
    media_id, annotation, payload = _delete_annotated_media(project)
    lease = ExternalMutationLease(project.path)
    _PrepareWorker(project, [["annotations/a.png.jsonl", "D"]], lease).run()
    index = ProjectIndex(project.index_path)
    try:
        assert index.pending_restore_sha256(media_id) == DISCARD_DELETED_ABSENT
    finally:
        index.close()
    if published:
        annotation.write_bytes(payload)
    lease.end()

    index = Project(project.path).get_index()
    try:
        record = index.get_media(media_id, include_deleted=True)
        assert record.is_deleted
        assert record.object_count == int(published)
        assert index.pending_annotation_media() == []
        counts = (
            index._get_connection()
            .execute(
                "SELECT class_id, count FROM media_class_counts WHERE media_id = ?",
                (media_id,),
            )
            .fetchall()
        )
        assert [tuple(row) for row in counts] == ([(0, 1)] if published else [])
    finally:
        index.close()


@pytest.mark.parametrize("published", [False, True])
def test_paired_media_discard_interruption_recovery(
    tmp_path: Path, published: bool
) -> None:
    project = _project(tmp_path)
    media_id, annotation, payload = _delete_annotated_media(project)
    media_path = project.media_dir / "a.png"
    media_path.unlink()
    lease = ExternalMutationLease(project.path)
    _PrepareWorker(
        project, [["media/a.png", "D"], ["annotations/a.png.jsonl", "D"]], lease
    ).run()
    if published:
        media_path.write_bytes(b"restored")
        annotation.write_bytes(payload)
    lease.end()

    index = Project(project.path).get_index()
    try:
        assert index.pending_annotation_media() == []
        assert (
            index.get_media(media_id, include_deleted=True).is_deleted is not published
        )
        assert index.get_media(media_id, include_deleted=True).object_count == int(
            published
        )
        counts = index._get_connection().execute(
            "SELECT class_id, count FROM media_class_counts WHERE media_id = ?",
            (media_id,),
        )
        assert [tuple(row) for row in counts] == ([(0, 1)] if published else [])
    finally:
        index.close()


def test_paired_media_discard_with_preexisting_media_remains_ambiguous(
    tmp_path: Path,
) -> None:
    project = _project(tmp_path)
    media_id, annotation, payload = _delete_annotated_media(project)
    lease = ExternalMutationLease(project.path)
    _PrepareWorker(
        project, [["media/a.png", "D"], ["annotations/a.png.jsonl", "D"]], lease
    ).run()
    annotation.write_bytes(payload)
    lease.end()
    with pytest.raises(ValueError, match="Pending media discard"):
        Project(project.path).get_index()
    index = ProjectIndex(project.index_path)
    try:
        assert index.pending_restore_sha256(media_id) == DISCARD_DELETED_MEDIA
        assert index.get_media(media_id, include_deleted=True).is_deleted
    finally:
        index.close()


@pytest.mark.parametrize("published_file", ["media", "annotation"])
def test_paired_media_discard_partial_publication_stays_pending(
    tmp_path: Path, published_file: str
) -> None:
    project = _project(tmp_path)
    media_id, annotation, payload = _delete_annotated_media(project)
    media_path = project.media_dir / "a.png"
    media_path.unlink()
    lease = ExternalMutationLease(project.path)
    _PrepareWorker(
        project, [["media/a.png", "D"], ["annotations/a.png.jsonl", "D"]], lease
    ).run()
    if published_file == "media":
        media_path.write_bytes(b"restored")
    else:
        annotation.write_bytes(payload)
    lease.end()
    with pytest.raises(ValueError, match="Pending media discard"):
        Project(project.path).get_index()
    assert _pending(project) == [media_id]


def test_paired_media_discard_recovery_rolls_back_on_invalid_annotation(
    tmp_path: Path,
) -> None:
    project = _project(tmp_path)
    media_id, annotation, _ = _delete_annotated_media(project)
    media_path = project.media_dir / "a.png"
    media_path.unlink()
    lease = ExternalMutationLease(project.path)
    _PrepareWorker(
        project, [["media/a.png", "D"], ["annotations/a.png.jsonl", "D"]], lease
    ).run()
    media_path.write_bytes(b"restored")
    annotation.write_bytes(b"bad json\n")
    lease.end()
    with pytest.raises(ValueError, match="Pending media discard"):
        project.get_index()
    index = ProjectIndex(project.index_path)
    try:
        assert index.get_media(media_id, include_deleted=True).is_deleted
        assert index.get_media(media_id, include_deleted=True).object_count == 1
        assert index.pending_annotation_media() == [media_id]
    finally:
        index.close()


def test_paired_media_discard_recovery_clear_failure_rolls_back(
    tmp_path: Path,
) -> None:
    project = _project(tmp_path)
    media_id, annotation, payload = _delete_annotated_media(project)
    media_path = project.media_dir / "a.png"
    media_path.unlink()
    lease = ExternalMutationLease(project.path)
    _PrepareWorker(
        project, [["media/a.png", "D"], ["annotations/a.png.jsonl", "D"]], lease
    ).run()
    media_path.write_bytes(b"restored")
    annotation.write_bytes(payload)
    lease.end()
    index = ProjectIndex(project.index_path)
    try:
        index._get_connection().execute(
            "CREATE TRIGGER fail_pending_clear BEFORE DELETE ON "
            "pending_annotation_reconciliation BEGIN "
            "SELECT RAISE(ABORT, 'clear failed'); END"
        )
    finally:
        index.close()
    with pytest.raises(ValueError, match="clear failed"):
        project.get_index()
    index = ProjectIndex(project.index_path)
    try:
        assert index.get_media(media_id, include_deleted=True).is_deleted
        assert index.get_media(media_id, include_deleted=True).object_count == 1
        assert index.pending_annotation_media() == [media_id]
    finally:
        index.close()


def test_paired_unpublished_discard_clear_failure_preserves_tombstone(
    tmp_path: Path,
) -> None:
    project = _project(tmp_path)
    media_id, _, _ = _delete_annotated_media(project)
    (project.media_dir / "a.png").unlink()
    lease = ExternalMutationLease(project.path)
    _PrepareWorker(
        project, [["media/a.png", "D"], ["annotations/a.png.jsonl", "D"]], lease
    ).run()
    lease.end()
    index = ProjectIndex(project.index_path)
    try:
        index._get_connection().execute(
            "CREATE TRIGGER fail_pending_clear BEFORE DELETE ON "
            "pending_annotation_reconciliation BEGIN "
            "SELECT RAISE(ABORT, 'clear failed'); END"
        )
    finally:
        index.close()
    with pytest.raises(ValueError, match="clear failed"):
        project.get_index()
    index = ProjectIndex(project.index_path)
    try:
        assert index.get_media(media_id, include_deleted=True).is_deleted
        assert index.get_media(media_id, include_deleted=True).object_count == 1
        assert index.pending_annotation_media() == [media_id]
    finally:
        index.close()


def test_paired_media_and_annotation_discard_finishes_normally(tmp_path: Path) -> None:
    project = _project(tmp_path)
    media_id, annotation, payload = _delete_annotated_media(project)
    items = [["media/a.png", "D"], ["annotations/a.png.jsonl", "D"]]
    lease = ExternalMutationLease(project.path)
    _PrepareWorker(project, items, lease).run()
    try:
        annotation.write_bytes(payload)
        _ReconcileWorker(
            project, [DiscardResult(path, status) for path, status in items]
        ).run()
    finally:
        lease.end()
    index = project.get_index()
    try:
        assert not index.get_media(media_id).is_deleted
        assert index.get_media(media_id).object_count == 1
        assert index.pending_annotation_media() == []
    finally:
        index.close()


def test_deleted_annotation_discard_finishes_transactionally(tmp_path: Path) -> None:
    project = _project(tmp_path)
    media_id, annotation, payload = _delete_annotated_media(project)
    lease = ExternalMutationLease(project.path)
    _PrepareWorker(project, [["annotations/a.png.jsonl", "D"]], lease).run()
    try:
        annotation.write_bytes(payload)
        _ReconcileWorker(project, [DiscardResult("annotations/a.png.jsonl", "D")]).run()
    finally:
        lease.end()
    index = project.get_index()
    try:
        assert index.get_media(media_id, include_deleted=True).is_deleted
        assert index.get_media(media_id, include_deleted=True).object_count == 1
        assert index.pending_annotation_media() == []
    finally:
        index.close()


def test_deleted_media_only_discard_rejects_missing_required_annotations(
    tmp_path: Path,
) -> None:
    project = _project(tmp_path)
    media_id, annotation, _ = _delete_annotated_media(project)
    lease = ExternalMutationLease(project.path)
    with pytest.raises(ValueError, match="Missing required annotation"):
        _PrepareWorker(project, [["media/a.png", "D"]], lease).run()
    assert _pending(project) == []
    assert not annotation.exists()
    index = project.get_index()
    try:
        assert index.get_media(media_id, include_deleted=True).object_count == 1
    finally:
        index.close()


def test_deleted_media_reconcile_rolls_back_if_required_file_disappears(
    tmp_path: Path,
) -> None:
    project = _project(tmp_path)
    media_id, annotation, payload = _delete_annotated_media(project)
    annotation.write_bytes(payload)
    lease = ExternalMutationLease(project.path)
    _PrepareWorker(project, [["media/a.png", "D"]], lease).run()
    try:
        annotation.unlink()
        with pytest.raises(ValueError, match="Missing restored annotation"):
            _ReconcileWorker(project, [DiscardResult("media/a.png", "D")]).run()
    finally:
        lease.end()
    index = ProjectIndex(project.index_path)
    try:
        assert index.get_media(media_id, include_deleted=True).is_deleted
        assert index.get_media(media_id, include_deleted=True).object_count == 1
        assert index.pending_annotation_media() == [media_id]
    finally:
        index.close()


def test_deleted_discard_previously_present_file_missing_stays_pending(
    tmp_path: Path,
) -> None:
    project = _project(tmp_path)
    media_id, annotation, payload = _delete_annotated_media(project)
    annotation.write_bytes(payload)
    lease = ExternalMutationLease(project.path)
    _PrepareWorker(project, [["annotations/a.png.jsonl", "D"]], lease).run()
    annotation.unlink()
    lease.end()
    with pytest.raises(ValueError, match="requires"):
        Project(project.path).get_index()
    assert _pending(project) == [media_id]


@pytest.mark.parametrize("intent", ["discard-deleted-absent", "a" * 64])
def test_pending_deleted_intent_dangling_symlink_stays_pending(
    tmp_path: Path, intent: str
) -> None:
    project = _project(tmp_path)
    media_id, annotation, _ = _delete_annotated_media(project)
    index = project.get_index()
    try:
        index.mark_annotation_pending(media_id, restore_sha256=intent)
    finally:
        index.close()
    annotation.symlink_to(annotation.parent / "missing-target")
    with pytest.raises(ValueError, match="pending|Pending"):
        Project(project.path).get_index()
    assert _pending(project) == [media_id]


def test_deleted_discard_recovery_malformed_file_stays_pending(tmp_path: Path) -> None:
    project = _project(tmp_path)
    media_id, annotation, _ = _delete_annotated_media(project)
    lease = ExternalMutationLease(project.path)
    _PrepareWorker(project, [["annotations/a.png.jsonl", "D"]], lease).run()
    annotation.write_bytes(b"bad json\n")
    lease.end()
    with pytest.raises(ValueError, match="Unable to load annotations"):
        Project(project.path).get_index()
    index = ProjectIndex(project.index_path)
    try:
        assert index.get_media(media_id, include_deleted=True).object_count == 1
        assert index.pending_annotation_media() == [media_id]
    finally:
        index.close()


def test_deleted_discard_recovery_clear_failure_rolls_back_counts(
    tmp_path: Path,
) -> None:
    project = _project(tmp_path)
    media_id, _, _ = _delete_annotated_media(project)
    lease = ExternalMutationLease(project.path)
    _PrepareWorker(project, [["annotations/a.png.jsonl", "D"]], lease).run()
    lease.end()
    index = ProjectIndex(project.index_path)
    try:
        index._get_connection().execute(
            "CREATE TRIGGER fail_pending_clear BEFORE DELETE ON "
            "pending_annotation_reconciliation BEGIN "
            "SELECT RAISE(ABORT, 'clear failed'); END"
        )
    finally:
        index.close()
    with pytest.raises(ValueError, match="clear failed"):
        Project(project.path).get_index()
    index = ProjectIndex(project.index_path)
    try:
        assert index.get_media(media_id, include_deleted=True).object_count == 1
        assert index.pending_annotation_media() == [media_id]
        assert (
            index._get_connection()
            .execute(
                "SELECT count FROM media_class_counts WHERE media_id = ?", (media_id,)
            )
            .fetchone()[0]
            == 1
        )
    finally:
        index.close()


def test_unrecognized_pending_intent_stays_pending(tmp_path: Path) -> None:
    project = _project(tmp_path)
    media_id, _, _ = _delete_annotated_media(project)
    index = project.get_index()
    try:
        index.mark_annotation_pending(media_id, restore_sha256="unknown")
    finally:
        index.close()
    with pytest.raises(ValueError, match="Unknown pending annotation intent"):
        Project(project.path).get_index()
    assert _pending(project) == [media_id]


def test_deleted_discard_rejects_dangling_symlink_and_stale_error(
    tmp_path: Path,
) -> None:
    project = _project(tmp_path)
    media_id, annotation, payload = _delete_annotated_media(project)
    annotation.write_bytes(b"bad json\n")
    assert not project.load_annotations_for_image(project.media_dir / "a.png").ok
    annotation.unlink()
    lease = ExternalMutationLease(project.path)
    worker = _PrepareWorker(project, [["annotations/a.png.jsonl", "D"]], lease)
    with pytest.raises(ValueError, match="Unable to load"):
        worker.run()
    annotation.symlink_to(annotation.parent / "missing-target")
    with pytest.raises(OSError):
        worker.run()
    annotation.unlink()
    annotation.write_bytes(payload)
    assert project.load_annotations_for_image(project.media_dir / "a.png").ok
    worker.run()
    lease.end()
    assert _pending(project) == [media_id]


def test_deleted_discard_inspection_error_does_not_mark(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = _project(tmp_path)
    media_id, annotation, _ = _delete_annotated_media(project)
    original = Path.lstat

    def fail_lstat(path: Path):
        if path == annotation:
            raise PermissionError("inspection denied")
        return original(path)

    monkeypatch.setattr(Path, "lstat", fail_lstat)
    lease = ExternalMutationLease(project.path)
    with pytest.raises(PermissionError, match="inspection denied"):
        _PrepareWorker(project, [["annotations/a.png.jsonl", "D"]], lease).run()
    assert _pending(project) == []
    assert media_id > 0


def test_unknown_discard_status_does_not_mark(tmp_path: Path) -> None:
    project = _project(tmp_path)
    _delete_annotated_media(project)
    lease = ExternalMutationLease(project.path)
    with pytest.raises(ValueError, match="Unknown discard status"):
        _PrepareWorker(project, [["media/a.png", "?"]], lease).run()
    assert _pending(project) == []


def test_dangling_annotation_link_is_not_an_empty_load(tmp_path: Path) -> None:
    project = _project(tmp_path)
    _add_media(project, "media/a.png")
    annotation = project.annotations_dir / "a.png.jsonl"
    annotation.symlink_to(annotation.parent / "missing-target")
    result = project.load_annotations_for_image(project.media_dir / "a.png")
    assert not result.ok
    assert str(annotation) in result.error
    assert "Unable to load" in result.error


@pytest.mark.parametrize("intent", [None, DISCARD_DELETED_ABSENT, "a" * 64])
def test_dangling_ancestor_is_not_a_missing_pending_file(
    tmp_path: Path, intent: str | None
) -> None:
    project = _project(tmp_path)
    media_id = _add_media(project, "media/sub/a.png")
    index = project.get_index()
    try:
        index.delete_media(media_id)
        index.mark_annotation_pending(media_id, restore_sha256=intent)
    finally:
        index.close()
    (project.annotations_dir / "sub").symlink_to(
        project.annotations_dir / "missing-dir", target_is_directory=True
    )
    with pytest.raises(ValueError, match="pending|Pending"):
        project.get_index()
    assert _pending(project) == [media_id]


def test_dangling_ancestor_rejected_by_load_and_discard(tmp_path: Path) -> None:
    project = _project(tmp_path)
    media_id = _add_media(project, "media/sub/a.png")
    link = project.annotations_dir / "sub"
    link.symlink_to(project.annotations_dir / "missing-dir", target_is_directory=True)
    result = project.load_annotations_for_image(project.media_dir / "sub" / "a.png")
    assert not result.ok
    assert str(link / "a.png.jsonl") in result.error
    index = project.get_index()
    try:
        index.delete_media(media_id)
    finally:
        index.close()
    with pytest.raises(OSError):
        _PrepareWorker(
            project,
            [["annotations/sub/a.png.jsonl", "D"]],
            ExternalMutationLease(project.path),
        ).run()
    assert _pending(project) == []
