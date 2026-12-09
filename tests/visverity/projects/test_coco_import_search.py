from pathlib import Path
import builtins

import orjson
import pytest

from visverity.annotation.types import Annotation, BBoxAnnotation
from visverity.dataset.domain import DatasetQuery
from visverity.importers.coco import CocoImportWorker
from visverity.projects.project import Project, SaveResult
from visverity.projects.project_index import ProjectIndex


@pytest.mark.parametrize("existing_missing_counts", [False, True])
def test_coco_import_indexes_class_names_and_preserves_them_after_rehydrate(
    tmp_path: Path,
    existing_missing_counts: bool,
) -> None:
    project = Project.create(tmp_path / "project")
    images = tmp_path / "images"
    images.mkdir()
    (images / "sample.png").write_bytes(b"image")
    annotations = tmp_path / "coco.json"
    annotations.write_bytes(
        orjson.dumps(
            {
                "images": [
                    {"id": 1, "file_name": "sample.png", "width": 100, "height": 100}
                ],
                "categories": [
                    {"id": 1, "name": "person"},
                    {"id": 2, "name": "bicycle"},
                ],
                "annotations": [
                    {"id": 1, "image_id": 1, "category_id": 1, "bbox": [0, 0, 10, 10]},
                    {
                        "id": 2,
                        "image_id": 1,
                        "category_id": 1,
                        "bbox": [10, 10, 10, 10],
                    },
                    {
                        "id": 3,
                        "image_id": 1,
                        "category_id": 2,
                        "bbox": [20, 20, 10, 10],
                    },
                ],
            }
        )
    )
    if existing_missing_counts:
        annotation_path = project.annotation_path_for_image(
            project.path / "media/images/sample.png"
        )
        annotation_path.parent.mkdir(parents=True, exist_ok=True)
        annotation_path.write_bytes(
            b'{"id":1,"image_id":1,"class_id":1,"annotation_type":"bbox","bbox":[0,0,10,10]}\n'
        )
        index = project.get_index()
        try:
            index.replace_classes(
                [{"id": 1, "name": "person"}, {"id": 2, "name": "bicycle"}]
            )
            media_id = index.upsert_media(rel_path="media/images/sample.png")
            index.set_annotation_state(
                media_id, status="done", has_annotations=True, object_count=3
            )
            assert index.query_media(DatasetQuery(search_text="person")) == []
        finally:
            index.close()
    worker = CocoImportWorker(project.path, annotations, images)
    failures, completed = [], []
    worker.failed.connect(failures.append)
    worker.finished.connect(completed.append)
    worker.run()
    assert failures == []
    assert len(completed) == 1

    for rebuilt in (False, True):
        if rebuilt:
            project.archive_project_index()
            project.rehydrate_project_index()
        index = project.get_index()
        try:
            assert index.total_media() == 1
            for term in ("sample", "person", "bicycle"):
                assert [
                    media.rel_path
                    for media in index.query_media(DatasetQuery(search_text=term))
                ] == [
                    "media/images/sample.png",
                ]
            assert [
                tuple(row)
                for row in index._get_connection().execute(
                    "SELECT class_id, count FROM media_class_counts ORDER BY class_id"
                )
            ] == [(1, 2), (2, 1)]
        finally:
            index.close()


def _import_fixture(
    root: Path,
) -> tuple[Project, Path, Path, Path]:
    project = Project.create(root / "project")
    images = root / "images"
    images.mkdir()
    (images / "sample.png").write_bytes(b"new image")
    coco_path = root / "coco.json"
    coco_path.write_bytes(
        orjson.dumps(
            {
                "images": [{"id": 1, "file_name": "sample.png", "width": 100}],
                "categories": [{"id": 1, "name": "person"}, {"id": 2, "name": "car"}],
                "annotations": [
                    {"image_id": 1, "category_id": 2, "bbox": [0, 0, 10, 10]},
                    {"image_id": 1, "category_id": 2, "bbox": [10, 10, 10, 10]},
                ],
            }
        )
    )
    destination = project.media_dir / "images/sample.png"
    return project, images, coco_path, destination


def test_coco_import_rejects_class_name_conflicts_before_mutation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from visverity.importers import coco as module

    project, images, coco_path, destination = _import_fixture(tmp_path)
    index = project.get_index()
    try:
        index.replace_classes([{"id": 2, "name": "bus", "color": "#123456"}])
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(b"original image")
        media_id = index.upsert_media(rel_path="media/images/sample.png")
        assert project.save_media_annotations(
            media_id, [BBoxAnnotation(id=1, class_id=2, bbox=(0, 0, 5, 5))]
        ).ok
        index.mark_done(media_id)
        annotation_path = project.annotation_path_for_image(destination)
        before = annotation_path.read_bytes()
        classes_before = (
            index._get_connection()
            .execute("SELECT * FROM classes ORDER BY id")
            .fetchall()
        )
        copies = []

        def fail_copy(job):
            copies.append(job)
            raise OSError("injected copy failure")

        monkeypatch.setattr(module, "_copy_coco_image", fail_copy)
        failures, completed = [], []
        worker = CocoImportWorker(project.path, coco_path, images)
        worker.failed.connect(failures.append)
        worker.finished.connect(completed.append)
        worker.run()

        assert len(failures) == 1
        assert "conflict" in failures[0].lower()
        assert "'car'" in failures[0] and "'bus'" in failures[0]
        assert copies == []
        assert completed == []
        assert (
            index._get_connection()
            .execute("SELECT * FROM classes ORDER BY id")
            .fetchall()
            == classes_before
        )
        assert destination.read_bytes() == b"original image"
        assert annotation_path.read_bytes() == before
        media = index.get_media(media_id)
        assert (media.object_count, media.status) == (1, "done")
        assert index.pending_annotation_media() == []
    finally:
        index.close()


def test_coco_import_rejects_conflicting_duplicate_category_ids(
    tmp_path: Path,
) -> None:
    project, images, coco_path, destination = _import_fixture(tmp_path)
    data = orjson.loads(coco_path.read_bytes())
    data["categories"].append({"id": 2, "name": "bus"})
    coco_path.write_bytes(orjson.dumps(data))
    failures, completed = [], []
    worker = CocoImportWorker(project.path, coco_path, images)
    worker.failed.connect(failures.append)
    worker.finished.connect(completed.append)
    worker.run()

    assert len(failures) == 1
    assert "conflict" in failures[0].lower()
    assert completed == []
    assert not destination.exists()
    index = project.get_index()
    try:
        assert index.list_classes() == []
        assert index.total_media() == 0
    finally:
        index.close()


@pytest.mark.parametrize("failure", [None, "copy", "publication"])
def test_coco_import_preserves_existing_class_metadata(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: str | None
) -> None:
    from visverity.importers import coco as module

    project, images, coco_path, destination = _import_fixture(tmp_path)
    data = orjson.loads(coco_path.read_bytes())
    data["categories"][0]["supercategory"] = "human"
    data["categories"][1]["color"] = "#ffffff"
    coco_path.write_bytes(orjson.dumps(data))
    index = project.get_index()
    try:
        index.replace_classes(
            [
                {"id": 3, "name": "bicycle", "color": "#123456"},
                {"id": 2, "name": "car", "color": "#abcdef", "custom": {"keep": True}},
            ]
        )
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(b"original image")
        media_id = index.upsert_media(rel_path="media/images/sample.png")
        assert project.save_media_annotations(
            media_id, [BBoxAnnotation(id=1, class_id=2, bbox=(0, 0, 5, 5))]
        ).ok
        annotation_path = project.annotation_path_for_image(destination)
        before = annotation_path.read_bytes()
        classes_before = (
            index._get_connection()
            .execute("SELECT * FROM classes WHERE id IN (2, 3) ORDER BY id")
            .fetchall()
        )

        if failure == "copy":

            def fail_copy(job):
                raise OSError("injected copy failure")

            monkeypatch.setattr(module, "_copy_coco_image", fail_copy)
        elif failure == "publication":
            monkeypatch.setattr(
                Project,
                "save_annotations",
                lambda _self, path, _annotations: SaveResult(
                    annotation_path=path, error="injected publication failure"
                ),
            )

        failures, completed = [], []
        worker = CocoImportWorker(project.path, coco_path, images)
        worker.failed.connect(failures.append)
        worker.finished.connect(completed.append)
        worker.run()

        if failure is not None:
            assert len(failures) == 1
            assert f"injected {failure} failure" in failures[0]
            assert completed == []
            assert annotation_path.read_bytes() == before
            assert index.get_media(media_id).object_count == 1
        else:
            assert failures == []
            assert len(completed) == 1
            assert [category["id"] for category in completed[0]["classes"]] == [3, 2, 1]
            assert completed[0]["classes"][1]["color"] == "#abcdef"
            new_class = (
                index._get_connection()
                .execute("SELECT jsondata FROM classes WHERE id = 1")
                .fetchone()
            )
            assert orjson.loads(new_class[0])["supercategory"] == "human"
        assert (
            index._get_connection()
            .execute("SELECT * FROM classes WHERE id IN (2, 3) ORDER BY id")
            .fetchall()
            == classes_before
        )
        assert destination.read_bytes() == b"original image"
    finally:
        index.close()


@pytest.mark.parametrize("broken_path", ["malformed", "unreadable", "missing"])
def test_coco_import_preflights_existing_annotations_before_mutation(
    tmp_path: Path,
    broken_path: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project, images, coco_path, destination = _import_fixture(tmp_path)
    coco_data = orjson.loads(coco_path.read_bytes())
    coco_data["categories"] = [{"id": 2, "name": "car"}]
    coco_path.write_bytes(orjson.dumps(coco_data))
    index = project.get_index()
    try:
        index.replace_classes([{"id": 1, "name": "original class"}])
        media_id = index.upsert_media(rel_path="media/images/sample.png", width=20)
        assert project.save_media_annotations(
            media_id, [BBoxAnnotation(id=1, image_id=1, class_id=1, bbox=(0, 0, 5, 5))]
        ).ok
        index.mark_done(media_id)
        annotation_path = project.annotation_path_for_image(destination)
        if broken_path == "malformed":
            annotation_path.write_bytes(b'{"not": "an annotation"}\n')
        elif broken_path == "missing":
            annotation_path.unlink()
        else:
            original_builtin_open = builtins.open

            def unreadable_builtin_open(path, *args, **kwargs):
                if Path(path) == annotation_path:
                    raise PermissionError("test unreadable JSONL")
                return original_builtin_open(path, *args, **kwargs)

            monkeypatch.setattr(builtins, "open", unreadable_builtin_open)

        failures, completed = [], []
        worker = CocoImportWorker(project.path, coco_path, images)
        worker.failed.connect(failures.append)
        worker.finished.connect(completed.append)
        worker.run()

        assert len(failures) == 1
        assert str(annotation_path) in failures[0]
        assert completed == []
        assert not destination.exists()
        assert (images / "sample.png").read_bytes() == b"new image"
        media = index.get_media(media_id)
        assert media is not None
        assert (media.width, media.status, media.object_count) == (20, "done", 1)
        assert [record.name for record in index.list_classes()] == ["original class"]
        assert [
            tuple(row)
            for row in index._get_connection().execute(
                "SELECT class_id, count FROM media_class_counts"
            )
        ] == [(1, 1)]
    finally:
        index.close()


@pytest.mark.parametrize("existing", [False, True])
def test_coco_import_failed_publication_does_not_publish_incoming_counts(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    existing: bool,
) -> None:
    project, images, coco_path, destination = _import_fixture(tmp_path)
    coco_data = orjson.loads(coco_path.read_bytes())
    coco_data["categories"] = [{"id": 2, "name": "car"}]
    coco_path.write_bytes(orjson.dumps(coco_data))
    index = project.get_index()
    try:
        index.replace_classes([{"id": 1, "name": "person"}, {"id": 2, "name": "car"}])
        if existing:
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(b"original image")
            media_id = index.upsert_media(rel_path="media/images/sample.png")
            assert project.save_media_annotations(
                media_id,
                [BBoxAnnotation(id=1, image_id=1, class_id=1, bbox=(0, 0, 5, 5))],
            ).ok
            index.mark_done(media_id)
        annotation_path = project.annotation_path_for_image(destination)
        before = annotation_path.read_bytes() if existing else None

        def fail_save(
            self: Project, path: Path, annotations: list[Annotation]
        ) -> SaveResult:
            assert annotations[0].class_id == 2
            assert not index._get_connection().in_transaction
            return SaveResult(
                annotation_path=path, error="injected publication failure"
            )

        monkeypatch.setattr(Project, "save_annotations", fail_save)
        failures, completed = [], []
        worker = CocoImportWorker(project.path, coco_path, images)
        worker.failed.connect(failures.append)
        worker.finished.connect(completed.append)
        worker.run()

        assert len(failures) == 1
        assert "injected publication failure" in failures[0]
        assert completed == []
        assert worker.published_media_paths == []
        media = index.find_media_by_rel_path("media/images/sample.png")
        assert media is not None
        assert media.object_count == (1 if existing else 0)
        assert media.status == ("done" if existing else "unstarted")
        assert index.pending_annotation_media() == [media.id]
        assert [
            tuple(row)
            for row in index._get_connection().execute(
                "SELECT class_id, count FROM media_class_counts"
            )
        ] == ([(1, 1)] if existing else [])
        if existing:
            assert annotation_path.read_bytes() == before
            assert destination.read_bytes() == b"original image"
        else:
            assert not annotation_path.exists()
    finally:
        index.close()


def test_coco_import_preflights_all_targets_before_copying(
    tmp_path: Path,
) -> None:
    project, images, coco_path, destination = _import_fixture(tmp_path)
    (images / "second.png").write_bytes(b"second image")
    data = orjson.loads(coco_path.read_bytes())
    data["images"].append({"id": 2, "file_name": "second.png"})
    coco_path.write_bytes(orjson.dumps(data))
    annotation_path = project.annotation_path_for_image(
        destination.with_name("second.png")
    )
    annotation_path.parent.mkdir(parents=True, exist_ok=True)
    annotation_path.write_bytes(b"invalid JSON\n")

    failures, completed = [], []
    worker = CocoImportWorker(project.path, coco_path, images)
    worker.failed.connect(failures.append)
    worker.finished.connect(completed.append)
    worker.run()

    assert len(failures) == 1
    assert str(annotation_path) in failures[0]
    assert completed == []
    assert not destination.parent.exists()
    assert annotation_path.read_bytes() == b"invalid JSON\n"
    index = project.get_index()
    try:
        assert index.total_media() == 0
        assert index.list_classes() == []
    finally:
        index.close()


def test_coco_import_invalid_incoming_annotations_do_not_mutate_media(
    tmp_path: Path,
) -> None:
    project, images, coco_path, destination = _import_fixture(tmp_path)
    data = orjson.loads(coco_path.read_bytes())
    data["annotations"][1]["bbox"] = [0, 1]
    coco_path.write_bytes(orjson.dumps(data))
    failures, completed = [], []
    worker = CocoImportWorker(project.path, coco_path, images)
    worker.failed.connect(failures.append)
    worker.finished.connect(completed.append)
    worker.run()
    assert len(failures) == 1
    assert "bbox" in failures[0]
    assert completed == []
    assert not destination.exists()
    index = project.get_index()
    try:
        assert index.total_media() == 0
        assert index.list_classes() == []
    finally:
        index.close()


@pytest.mark.parametrize("existing", [False, True])
def test_coco_import_missing_class_fails_before_mutation(
    tmp_path: Path, existing: bool
) -> None:
    project, images, coco_path, destination = _import_fixture(tmp_path)
    data = orjson.loads(coco_path.read_bytes())
    data["annotations"][1]["category_id"] = 99
    coco_path.write_bytes(orjson.dumps(data))
    index = project.get_index()
    try:
        index.replace_classes([{"id": 1, "name": "original class"}])
        annotation_path = project.annotation_path_for_image(destination)
        if existing:
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(b"original image")
            media_id = index.upsert_media(rel_path="media/images/sample.png", width=20)
            assert project.save_media_annotations(
                media_id,
                [BBoxAnnotation(id=1, image_id=1, class_id=1, bbox=(0, 0, 5, 5))],
            ).ok
            index.mark_done(media_id)
            before = annotation_path.read_bytes()

        failures, completed = [], []
        worker = CocoImportWorker(project.path, coco_path, images)
        worker.failed.connect(failures.append)
        worker.finished.connect(completed.append)
        worker.run()

        assert len(failures) == 1
        assert "missing classes: [99]" in failures[0]
        assert completed == []
        assert [record.name for record in index.list_classes()] == ["original class"]
        assert index.pending_annotation_media() == []
        assert (images / "sample.png").read_bytes() == b"new image"
        if existing:
            assert destination.read_bytes() == b"original image"
            assert annotation_path.read_bytes() == before
            media = index.get_media(media_id)
            assert media is not None
            assert (media.width, media.object_count, media.status) == (20, 1, "done")
            assert [
                tuple(row)
                for row in index._get_connection().execute(
                    "SELECT class_id, count FROM media_class_counts"
                )
            ] == [(1, 1)]
        else:
            assert not destination.exists()
            assert not annotation_path.exists()
            assert index.total_media() == 0
    finally:
        index.close()


def test_coco_import_can_use_existing_class_missing_from_categories(
    tmp_path: Path,
) -> None:
    project, images, coco_path, destination = _import_fixture(tmp_path)
    data = orjson.loads(coco_path.read_bytes())
    data["categories"] = []
    coco_path.write_bytes(orjson.dumps(data))
    index = project.get_index()
    try:
        index.replace_classes([{"id": 2, "name": "existing car"}])
        failures, completed = [], []
        worker = CocoImportWorker(project.path, coco_path, images)
        worker.failed.connect(failures.append)
        worker.finished.connect(completed.append)
        worker.run()
        assert failures == []
        assert len(completed) == 1
        assert project.load_annotations_for_image(destination).ok
        assert index.pending_annotation_media() == []
        assert [
            tuple(row)
            for row in index._get_connection().execute(
                "SELECT class_id, count FROM media_class_counts"
            )
        ] == [(2, 2)]
    finally:
        index.close()


def test_coco_import_preserves_counts_for_unrelated_unreadable_annotations(
    tmp_path: Path,
) -> None:
    project, images, coco_path, _ = _import_fixture(tmp_path)
    data = orjson.loads(coco_path.read_bytes())
    data["categories"] = [{"id": 2, "name": "car"}]
    coco_path.write_bytes(orjson.dumps(data))
    index = project.get_index()
    try:
        index.replace_classes([{"id": 1, "name": "original class"}])
        media_id = index.upsert_media(rel_path="media/unrelated.png")
        assert project.save_media_annotations(
            media_id, [BBoxAnnotation(id=1, image_id=1, class_id=1, bbox=(0, 0, 5, 5))]
        ).ok
        index.mark_done(media_id)
        annotation_path = project.annotation_path_for_image(
            project.media_dir / "unrelated.png"
        )
        annotation_path.write_bytes(b"broken JSON\n")
        assert not project.load_annotations_for_image(
            project.media_dir / "unrelated.png"
        ).ok

        failures, completed = [], []
        worker = CocoImportWorker(project.path, coco_path, images)
        worker.failed.connect(failures.append)
        worker.finished.connect(completed.append)
        worker.run()

        assert failures == []
        assert len(completed) == 1
        assert {category["id"] for category in completed[0]["classes"]} == {1, 2}
        media = index.get_media(media_id)
        assert media is not None
        assert (media.object_count, media.status) == (1, "done")
        assert [
            tuple(row)
            for row in index._get_connection().execute(
                "SELECT class_id, count FROM media_class_counts WHERE media_id = ?",
                (media_id,),
            )
        ] == [(1, 1)]
        assert annotation_path.read_bytes() == b"broken JSON\n"
    finally:
        index.close()


def test_coco_import_state_failure_after_publication_returns_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project, images, coco_path, destination = _import_fixture(tmp_path)

    def fail_state(self: ProjectIndex, media_id: int, **kwargs) -> None:
        raise OSError("injected state failure")

    monkeypatch.setattr(ProjectIndex, "set_annotation_state", fail_state)
    failures, completed = [], []
    worker = CocoImportWorker(project.path, coco_path, images)
    worker.failed.connect(failures.append)
    worker.finished.connect(completed.append)
    worker.run()
    assert len(failures) == 1
    assert "injected state failure" in failures[0]
    assert completed == []
    assert worker.published_media_paths == [destination]
    loaded = project.load_annotations_for_image(destination)
    assert loaded.ok
    assert len(loaded.annotations) == 2
    index = project.get_index()
    try:
        media = index.find_media_by_rel_path("media/images/sample.png")
        assert media is not None
        assert (media.object_count, media.status) == (2, "unstarted")
        assert index.pending_annotation_media() == []
    finally:
        index.close()


def test_coco_import_tracks_all_published_media_before_later_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, images, coco_path, destination = _import_fixture(tmp_path)
    (images / "second.png").write_bytes(b"image")
    data = orjson.loads(coco_path.read_bytes())
    data["images"].append({"id": 2, "file_name": "second.png"})
    coco_path.write_bytes(orjson.dumps(data))
    original = ProjectIndex.set_annotation_state
    calls = 0

    def fail_second(self: ProjectIndex, media_id: int, **kwargs) -> None:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise OSError("second state failed")
        original(self, media_id, **kwargs)

    monkeypatch.setattr(ProjectIndex, "set_annotation_state", fail_second)
    worker = CocoImportWorker(project.path, coco_path, images)
    failures: list[str] = []
    worker.failed.connect(failures.append)
    worker.run()
    assert failures and "second state failed" in failures[0]
    assert worker.published_media_paths == [
        destination,
        destination.with_name("second.png"),
    ]


def test_coco_import_replaces_existing_annotations_with_published_counts(
    tmp_path: Path,
) -> None:
    project, images, coco_path, destination = _import_fixture(tmp_path)
    index = project.get_index()
    try:
        index.replace_classes([{"id": 1, "name": "person"}, {"id": 2, "name": "car"}])
        media_id = index.upsert_media(rel_path="media/images/sample.png")
        assert project.save_media_annotations(
            media_id, [BBoxAnnotation(id=7, image_id=1, class_id=1, bbox=(0, 0, 5, 5))]
        ).ok
        failures, completed = [], []
        worker = CocoImportWorker(project.path, coco_path, images)
        worker.failed.connect(failures.append)
        worker.finished.connect(completed.append)
        worker.run()
        assert failures == []
        assert len(completed) == 1
        assert completed[0]["imported_count"] == 1
        assert index.pending_annotation_media() == []
        media = index.get_media(media_id)
        assert media is not None
        assert (media.object_count, media.status, media.width) == (2, "done", 100)
        loaded = project.load_annotations_for_image(destination)
        assert loaded.ok
        assert [(mark.id, mark.class_id) for mark in loaded.annotations] == [
            (1, 2),
            (2, 2),
        ]
        assert [
            tuple(row)
            for row in index._get_connection().execute(
                "SELECT class_id, count FROM media_class_counts"
            )
        ] == [(2, 2)]
    finally:
        index.close()
