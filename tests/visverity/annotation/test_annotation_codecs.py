from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from uuid import UUID

import numpy as np
import orjson
import pytest
from hotcoco import mask as coco_mask

from visverity.annotation.codecs import (
    AnnotationCodecError,
    annotation_from_json,
    annotation_to_json,
)
from visverity.exporters.coco_annotations import annotation_to_coco
from visverity.exporters.coco import (
    CocoExportTask,
    CocoExportWorker,
)
from visverity.dataset.domain import DatasetQuery
from visverity.importers.raw import RawImportWorker
from visverity.importers.coco_annotations import annotation_from_coco
from visverity.projects.index_archive import recovery_dir
from visverity.projects.media_roots import MediaRoots
from visverity.projects.project import Project, ProjectAccessMode
from visverity.annotation.types import (
    AnnotationOrigin,
    BBoxAnnotation,
    CaptionAnnotation,
    ImageClassAnnotation,
    Keypoint,
    KeypointVisibility,
    KeypointsAnnotation,
    MaskAnnotation,
    PolygonAnnotation,
    RLEMask,
)


def _sample_mask_rle() -> RLEMask:
    mask = np.zeros((5, 6), dtype=np.uint8)
    mask[1:4, 2:5] = 1
    encoded = coco_mask.encode(np.asfortranarray(mask))
    counts = encoded["counts"]
    if isinstance(counts, bytes):
        counts = counts.decode("utf-8")
    return RLEMask(size=(5, 6), counts=counts)


def test_coco_export_assigns_annotation_and_image_ids(
    tmp_path: Path,
) -> None:
    annotation = BBoxAnnotation(id=99, image_id=42, class_id=3, bbox=(1, 2, 4, 5))
    annotation_path = tmp_path / "annotations.jsonl"
    annotation_path.write_bytes(orjson.dumps(annotation_to_json(annotation)) + b"\n")
    media = SimpleNamespace(rel_path="image.png", width=12, height=10, is_linked=False)
    index = SimpleNamespace(
        list_classes=lambda: [
            SimpleNamespace(
                id=3, name="object", color=None, is_archived=False, metadata={}
            )
        ],
        count_media=lambda _query, active_only: 1,
        query_media=lambda _query, limit, offset, active_only: (
            [media] if offset == 0 else []
        ),
        close=lambda: None,
    )
    project = SimpleNamespace(
        classes=[{"id": 3, "name": "object"}],
        path=tmp_path / "project",
        name="test project",
        write_block_reason=None,
        get_index=lambda: index,
        annotation_path_for_media=lambda _media: annotation_path,
    )
    worker = CocoExportWorker(
        project, tmp_path, "export", "annotations", False, task=CocoExportTask.BOXES
    )
    failures: list[str] = []
    worker.failed.connect(failures.append)

    worker.run()

    assert failures == []
    payload = orjson.loads((tmp_path / "export" / "annotations.json").read_bytes())
    assert payload["annotations"][0]["id"] == 1
    assert payload["annotations"][0]["image_id"] == 1


def test_coco_export_excludes_archived_annotations_and_keeps_images(
    tmp_path: Path,
) -> None:
    project = Project.create(tmp_path / "project")
    project.save_classes([{"id": 1, "name": "active"}, {"id": 2, "name": "archived"}])
    index = project.get_index()
    try:
        for name in ("mixed.png", "archived.png"):
            index.upsert_media(rel_path=f"media/{name}", width=10, height=10)
    finally:
        index.close()
    records = {
        "mixed.png": [
            BBoxAnnotation(id=1, class_id=1, bbox=(0, 0, 2, 2)),
            BBoxAnnotation(id=2, class_id=2, bbox=(1, 1, 2, 2)),
            CaptionAnnotation(id=3, caption="A caption"),
        ],
        "archived.png": [ImageClassAnnotation(id=4, class_id=2)],
    }
    original = {}
    for name, items in records.items():
        image = project.media_dir / name
        image.write_bytes(name.encode())
        path = project.annotation_path_for_image(image)
        path.write_bytes(
            b"".join(orjson.dumps(annotation_to_json(item)) + b"\n" for item in items)
        )
        original[path] = path.read_bytes()
    project.set_class_archived(2, True)
    classes_before = project.load_classes()
    worker = CocoExportWorker(
        project,
        tmp_path,
        "export",
        "annotations",
        True,
        task=CocoExportTask.BOXES,
    )
    prepared, failures = [], []
    worker.finished.connect(prepared.append)
    worker.failed.connect(failures.append)
    worker.run()

    assert failures == []
    assert prepared[0]["annotated_images"] == 1
    payload = orjson.loads((tmp_path / "export/annotations.json").read_bytes())
    assert len(payload["images"]) == 2
    assert [category["id"] for category in payload["categories"]] == [1]
    assert len(payload["annotations"]) == 1
    assert payload["annotations"][0]["category_id"] == 1
    archived_image = next(
        image
        for image in payload["images"]
        if image["file_name"].endswith("archived.png")
    )
    assert all(
        item["image_id"] != archived_image["id"] for item in payload["annotations"]
    )
    assert (
        tmp_path / "export/images/media/archived.png"
    ).read_bytes() == b"archived.png"
    assert {path: path.read_bytes() for path in original} == original
    assert project.load_classes() == classes_before


@pytest.mark.parametrize("exclude_empty", [False, True])
def test_box_task_exports_standalone_and_mask_boxes(
    tmp_path: Path, exclude_empty: bool
) -> None:
    project = Project.create(tmp_path / "project")
    project.save_classes(
        [
            {
                "id": 1,
                "name": "animal",
                "supercategory": "living",
                "keypoints": ["nose", "tail"],
                "skeleton": [[1, 2]],
                "private_metadata": "not exported",
            },
            {"id": 2, "name": "archived"},
        ]
    )
    index = project.get_index()
    try:
        for name in ("mixed.png", "empty.png"):
            index.upsert_media(rel_path=f"media/{name}")
    finally:
        index.close()
    mask = _sample_mask_rle()
    items = [
        BBoxAnnotation(id=1, class_id=1, bbox=(1, 0, 4, 5)),
        MaskAnnotation(id=2, class_id=1, segmentation=mask, bbox=(1, 0, 4, 5)),
        MaskAnnotation(id=3, class_id=1, segmentation=mask),
        PolygonAnnotation(
            id=7,
            class_id=1,
            segmentation=(((0, 0), (3, 0), (0, 4)),),
        ),
        CaptionAnnotation(id=4, caption="unselected"),
        ImageClassAnnotation(id=5, class_id=1),
    ]
    annotation_path = project.annotation_path_for_image(project.media_dir / "mixed.png")
    annotation_path.write_bytes(
        b"".join(orjson.dumps(annotation_to_json(item)) + b"\n" for item in items)
    )
    empty_path = project.annotation_path_for_image(project.media_dir / "empty.png")
    empty_path.write_bytes(
        orjson.dumps(
            annotation_to_json(BBoxAnnotation(id=6, class_id=2, bbox=(0, 0, 1, 1)))
        )
        + b"\n"
    )
    project.set_class_archived(2, True)
    original = annotation_path.read_bytes(), empty_path.read_bytes()
    worker = CocoExportWorker(
        project,
        tmp_path,
        "export",
        "annotations",
        False,
        task=CocoExportTask.BOXES,
        exclude_empty=exclude_empty,
    )
    prepared, failures = [], []
    worker.finished.connect(prepared.append)
    worker.failed.connect(failures.append)
    worker.run()

    assert failures == []
    payload = orjson.loads((tmp_path / "export/annotations.json").read_bytes())
    assert prepared[0]["annotated_images"] == 1
    assert len(payload["images"]) == (1 if exclude_empty else 2)
    assert [item["bbox"] for item in payload["annotations"]] == [
        [1.0, 0.0, 4.0, 5.0],
        [1.0, 0.0, 4.0, 5.0],
        [2.0, 1.0, 3.0, 3.0],
        [0.0, 0.0, 3.0, 4.0],
    ]
    assert [item["area"] for item in payload["annotations"]] == [20.0, 20.0, 9.0, 12.0]
    assert all("segmentation" not in item for item in payload["annotations"])
    assert payload["categories"] == [
        {
            "id": 1,
            "name": "animal",
            "supercategory": "living",
            "keypoints": ["nose", "tail"],
            "skeleton": [[1, 2]],
        }
    ]
    assert (annotation_path.read_bytes(), empty_path.read_bytes()) == original


def test_segmentation_task_does_not_export_standalone_boxes(tmp_path: Path) -> None:
    project = Project.create(tmp_path / "project")
    project.save_classes([{"id": 1, "name": "object"}])
    index = project.get_index()
    try:
        index.upsert_media(rel_path="media/image.png")
    finally:
        index.close()
    items = [
        BBoxAnnotation(id=1, class_id=1, bbox=(0, 0, 5, 5)),
        MaskAnnotation(id=2, class_id=1, segmentation=_sample_mask_rle()),
        CaptionAnnotation(id=3, caption="unselected"),
    ]
    project.annotation_path_for_image(project.media_dir / "image.png").write_bytes(
        b"".join(orjson.dumps(annotation_to_json(item)) + b"\n" for item in items)
    )
    worker = CocoExportWorker(
        project,
        tmp_path,
        "export",
        "annotations",
        False,
        task=CocoExportTask.SEGMENTATION,
    )
    failures = []
    worker.failed.connect(failures.append)
    worker.run()

    assert failures == []
    payload = orjson.loads((tmp_path / "export/annotations.json").read_bytes())
    assert len(payload["annotations"]) == 1
    assert payload["annotations"][0]["bbox"] == [2.0, 1.0, 3.0, 3.0]
    assert "segmentation" in payload["annotations"][0]


def test_caption_task_exports_only_captions_without_categories(tmp_path: Path) -> None:
    project = Project.create(tmp_path / "project")
    project.save_classes([{"id": 1, "name": "object"}])
    index = project.get_index()
    try:
        index.upsert_media(rel_path="media/image.png")
    finally:
        index.close()
    items = [
        CaptionAnnotation(id=1, caption="A caption"),
        ImageClassAnnotation(id=2, class_id=1),
        BBoxAnnotation(id=3, class_id=1, bbox=(0, 0, 2, 2)),
    ]
    project.annotation_path_for_image(project.media_dir / "image.png").write_bytes(
        b"".join(orjson.dumps(annotation_to_json(item)) + b"\n" for item in items)
    )
    worker = CocoExportWorker(
        project, tmp_path, "export", "annotations", False, task=CocoExportTask.CAPTIONS
    )
    failures = []
    worker.failed.connect(failures.append)
    worker.run()

    assert failures == []
    payload = orjson.loads((tmp_path / "export/annotations.json").read_bytes())
    assert len(payload["images"]) == 1
    assert payload["annotations"] == [{"id": 1, "image_id": 1, "caption": "A caption"}]
    assert "categories" not in payload


@pytest.mark.parametrize("kind", ["missing-class", "unsupported"])
def test_coco_export_rejects_invalid_active_annotations(
    tmp_path: Path, kind: str
) -> None:
    project = Project.create(tmp_path / "project")
    project.save_classes([{"id": 1, "name": "active"}])
    index = project.get_index()
    try:
        index.upsert_media(rel_path="media/image.png")
    finally:
        index.close()
    image = project.media_dir / "image.png"
    annotation = (
        BBoxAnnotation(id=1, class_id=99, bbox=(0, 0, 2, 2))
        if kind == "missing-class"
        else KeypointsAnnotation(
            id=1,
            class_id=1,
            bbox=(0, 0, 2, 2),
            area=4,
            keypoints=(
                Keypoint(
                    point=(1, 1), visibility=KeypointVisibility.VISIBLE, score=0.9
                ),
            ),
        )
    )
    project.annotation_path_for_image(image).write_bytes(
        orjson.dumps(annotation_to_json(annotation)) + b"\n"
    )
    worker = CocoExportWorker(
        project,
        tmp_path,
        "export",
        "annotations",
        False,
        task=CocoExportTask.BOXES
        if kind == "missing-class"
        else CocoExportTask.KEYPOINTS,
    )
    failures = []
    worker.failed.connect(failures.append)

    worker.run()

    assert len(failures) == 1
    assert (
        "missing class 99" if kind == "missing-class" else "cannot represent"
    ) in failures[0]
    assert not (tmp_path / "export").exists()


def test_coco_export_cancel_before_preparation_does_not_write_output(
    tmp_path: Path,
) -> None:
    project = Project.create(tmp_path / "project")
    worker = CocoExportWorker(
        project, tmp_path, "export", "annotations", True, task=CocoExportTask.BOXES
    )
    completed = []
    worker.finished.connect(completed.append)
    worker.request_cancel()

    worker.run()

    assert len(completed) == 1 and completed[0]["canceled"]
    assert not completed[0]["output_started"]
    assert not (tmp_path / "export").exists()


def test_coco_export_rejects_missing_image_when_copying(tmp_path: Path) -> None:
    project = Project.create(tmp_path / "project")
    index = project.get_index()
    try:
        index.upsert_media(rel_path="media/missing.png")
    finally:
        index.close()
    worker = CocoExportWorker(
        project, tmp_path, "export", "annotations", True, task=CocoExportTask.BOXES
    )
    failures = []
    worker.failed.connect(failures.append)

    worker.run()

    assert len(failures) == 1
    assert "missing.png" in failures[0]
    assert not (tmp_path / "export").exists()


def test_coco_export_cancel_during_copy_reports_partial_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = Project.create(tmp_path / "project")
    index = project.get_index()
    try:
        index.upsert_media(rel_path="media/image.png")
    finally:
        index.close()
    (project.media_dir / "image.png").write_bytes(b"image")
    worker = CocoExportWorker(
        project, tmp_path, "export", "annotations", True, task=CocoExportTask.BOXES
    )
    completed = []
    worker.finished.connect(completed.append)

    def cancel_during_copy(_source, _destination):
        worker.request_cancel()

    monkeypatch.setattr("visverity.exporters.coco.shutil.copy2", cancel_during_copy)
    worker.run()

    assert len(completed) == 1 and completed[0]["canceled"]
    assert completed[0]["json_written"]
    assert completed[0]["output_started"]
    assert (tmp_path / "export/annotations.json").exists()


@pytest.mark.parametrize("include_images", [False, True])
def test_coco_export_reports_progress_for_each_phase(
    tmp_path: Path, include_images: bool
) -> None:
    project = Project.create(tmp_path / "project")
    index = project.get_index()
    try:
        index.upsert_media(rel_path="media/image.png")
    finally:
        index.close()
    (project.media_dir / "image.png").write_bytes(b"image")
    worker = CocoExportWorker(
        project,
        tmp_path,
        "export",
        "annotations",
        include_images,
        task=CocoExportTask.BOXES,
    )
    progress, failures = [], []
    worker.progress.connect(
        lambda value, total, text: progress.append((value, total, text))
    )
    worker.failed.connect(failures.append)
    worker.run()

    assert failures == []
    messages = [item[2] for item in progress]
    assert messages[0].startswith("Processing image")
    assert messages[1] == "Writing COCO annotations..."
    if include_images:
        assert progress[2:] == [
            (0, 1, "Copying images 0/1"),
            (1, 1, "Copying images 1/1"),
        ]
    else:
        assert len(progress) == 2


def test_coco_export_cancel_before_writing_does_not_create_output(
    tmp_path: Path,
) -> None:
    project = Project.create(tmp_path / "project")
    worker = CocoExportWorker(
        project, tmp_path, "export", "annotations", False, task=CocoExportTask.BOXES
    )
    completed = []
    worker.finished.connect(completed.append)
    worker.progress.connect(
        lambda _value, _total, text: (
            worker.request_cancel() if text == "Writing COCO annotations..." else None
        )
    )
    worker.run()
    assert completed[0]["canceled"] and not completed[0]["output_started"]
    assert not (tmp_path / "export").exists()


def test_coco_export_copy_failure_reports_partial_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = Project.create(tmp_path / "project")
    index = project.get_index()
    try:
        index.upsert_media(rel_path="media/image.png")
    finally:
        index.close()
    (project.media_dir / "image.png").write_bytes(b"image")
    worker = CocoExportWorker(
        project, tmp_path, "export", "annotations", True, task=CocoExportTask.BOXES
    )
    failures, completed = [], []
    worker.failed.connect(failures.append)
    worker.finished.connect(completed.append)

    def fail_copy(_source, _destination):
        raise OSError("copy failed")

    monkeypatch.setattr("visverity.exporters.coco.shutil.copy2", fail_copy)
    worker.run()
    assert not completed
    assert "copy failed" in failures[0] and "Partial output may exist" in failures[0]
    assert (tmp_path / "export/annotations.json").exists()


@pytest.fixture
def linked_export_project(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[Project, list[Path]]:
    monkeypatch.setattr(
        "visverity.projects.media_roots.get_app_data_dir", lambda: tmp_path / "app-data"
    )
    project = Project.create(tmp_path / "project")
    project.save_classes([{"id": 1, "name": "object"}])
    sources = []
    for folder, contents in (("first", b"first"), ("second", b"second")):
        root = tmp_path / folder / "photos"
        root.mkdir(parents=True)
        source = root / "dog.jpg"
        source.write_bytes(contents)
        sources.append(source)
        importer = RawImportWorker(project, root)
        failures = []
        importer.failed.connect(failures.append)
        importer.run()
        assert failures == []
    index = project.get_index()
    try:
        records = index.query_media(DatasetQuery())
    finally:
        index.close()
    assert len(records) == 2
    for record in records:
        number = sources.index(project.resolve_media_path(record)) + 1
        annotation = BBoxAnnotation(id=number, class_id=1, bbox=(number, 0, 2, 2))
        project.annotation_path_for_media(record).write_bytes(
            orjson.dumps(annotation_to_json(annotation)) + b"\n"
        )
    return project, sources


@pytest.mark.parametrize("include_images", [False, True])
def test_coco_export_linked_media(
    tmp_path: Path,
    linked_export_project: tuple[Project, list[Path]],
    include_images: bool,
) -> None:
    project, sources = linked_export_project
    copied_source = project.media_dir / "copied.jpg"
    copied_source.write_bytes(b"copied")
    index = project.get_index()
    try:
        index.upsert_media(rel_path="media/copied.jpg")
    finally:
        index.close()
    project.annotation_path_for_image(copied_source).write_bytes(
        orjson.dumps(
            annotation_to_json(BBoxAnnotation(id=3, class_id=1, bbox=(3, 0, 2, 2)))
        )
        + b"\n"
    )
    worker = CocoExportWorker(
        project,
        tmp_path,
        "export",
        "annotations",
        include_images,
        task=CocoExportTask.BOXES,
    )
    failures, finished = [], []
    worker.failed.connect(failures.append)
    worker.finished.connect(finished.append)
    worker.run()

    assert failures == []
    assert finished[0]["copied_images"] == (3 if include_images else 0)
    payload = orjson.loads((tmp_path / "export/annotations.json").read_bytes())
    assert len(payload["images"]) == len(payload["annotations"]) == 3
    names = [image["file_name"] for image in payload["images"]]
    assert len(set(names)) == 3
    assert all(".visverity-linked" not in name for name in names)
    assert {ann["image_id"] for ann in payload["annotations"]} == {
        image["id"] for image in payload["images"]
    }
    if include_images:
        names_by_id = {image["id"]: image["file_name"] for image in payload["images"]}
        assert {
            annotation["bbox"][0]: (
                tmp_path / "export/images" / names_by_id[annotation["image_id"]]
            ).read_bytes()
            for annotation in payload["annotations"]
        } == {1: b"first", 2: b"second", 3: b"copied"}
    else:
        assert not (tmp_path / "export/images").exists()


@pytest.mark.parametrize("unmapped", [False, True])
def test_coco_export_offline_linked_media(
    tmp_path: Path,
    linked_export_project: tuple[Project, list[Path]],
    unmapped: bool,
) -> None:
    project, sources = linked_export_project
    if unmapped:
        index = project.get_index()
        try:
            record = next(
                item
                for item in index.query_media(DatasetQuery())
                if project.resolve_media_path(item) == sources[0]
            )
        finally:
            index.close()

        assert record.import_id is not None
        MediaRoots(project.uuid).remove(
            UUID(record.import_id), expected_root=sources[0].parent
        )
    else:
        sources[0].unlink()
    failures = []
    for include_images in (False, True):
        worker = CocoExportWorker(
            project,
            tmp_path,
            f"export-{include_images}",
            "annotations",
            include_images,
            task=CocoExportTask.BOXES,
        )
        worker.failed.connect(failures.append)
        worker.run()
    assert len(failures) == 1
    assert "missing" in failures[0].lower() or "mapping" in failures[0].lower()
    assert (tmp_path / "export-False/annotations.json").exists()
    assert not (tmp_path / "export-True/annotations.json").exists()


@pytest.mark.parametrize("unmapped", [False, True])
def test_coco_export_excludes_offline_unannotated_linked_media(
    tmp_path: Path, linked_export_project: tuple[Project, list[Path]], unmapped: bool
) -> None:
    project, sources = linked_export_project
    index = project.get_index()
    try:
        record = next(
            item
            for item in index.query_media(DatasetQuery())
            if project.resolve_media_path(item) == sources[0]
        )
    finally:
        index.close()
    project.annotation_path_for_media(record).write_bytes(b"")
    if unmapped:
        assert record.import_id is not None
        MediaRoots(project.uuid).remove(
            UUID(record.import_id), expected_root=sources[0].parent
        )
    else:
        sources[0].unlink()
    worker = CocoExportWorker(
        project,
        tmp_path,
        "export",
        "annotations",
        True,
        task=CocoExportTask.BOXES,
        exclude_empty=True,
    )
    failures = []
    worker.failed.connect(failures.append)
    worker.run()
    assert failures == []
    payload = orjson.loads((tmp_path / "export/annotations.json").read_bytes())
    assert len(payload["images"]) == len(payload["annotations"]) == 1


def test_coco_export_does_not_overwrite_linked_sources(
    tmp_path: Path, linked_export_project: tuple[Project, list[Path]]
) -> None:
    project, sources = linked_export_project
    # Arrange a linked source at the export destination of the other record.
    destination = tmp_path / "export/images/photos/dog.jpg"
    destination.parent.mkdir(parents=True)
    destination.write_bytes(b"protected")
    index = project.get_index()
    try:
        record = index.query_media(DatasetQuery())[0]
    finally:
        index.close()
    assert record.import_id is not None
    MediaRoots(project.uuid).set(UUID(record.import_id), destination.parent)
    project.annotation_path_for_media(record).write_bytes(b"")
    worker = CocoExportWorker(
        project,
        tmp_path,
        "export",
        "annotations",
        True,
        task=CocoExportTask.BOXES,
        exclude_empty=True,
    )
    failures = []
    worker.failed.connect(failures.append)
    worker.run()
    assert failures and "source" in failures[0].lower()
    assert destination.read_bytes() == b"protected"
    assert sources[1].read_bytes() == b"second"


@pytest.mark.parametrize("failing_read", ["count_media", "list_classes"])
def test_coco_export_closes_index_when_initial_read_fails(
    tmp_path: Path, failing_read: str
) -> None:
    closed = []

    def fail(*_args, **_kwargs) -> None:
        raise OSError("index read failed")

    index = SimpleNamespace(
        count_media=fail
        if failing_read == "count_media"
        else lambda _query, active_only: 0,
        list_classes=fail if failing_read == "list_classes" else lambda: [],
        close=lambda: closed.append(True),
    )
    project = SimpleNamespace(
        path=tmp_path / "project", write_block_reason=None, get_index=lambda: index
    )
    worker = CocoExportWorker(
        project, tmp_path, "dataset", "annotations", False, task=CocoExportTask.BOXES
    )
    failures: list[str] = []
    worker.failed.connect(failures.append)

    worker.run()

    assert closed == [True]
    assert len(failures) == 1
    assert "index read failed" in failures[0]


def test_coco_export_excludes_deleted_media_and_counts_only_active(
    tmp_path: Path,
) -> None:
    project = Project.create(tmp_path / "project")
    index = project.get_index()
    try:
        index.upsert_media(rel_path="media/active.png")
        deleted_id = index.upsert_media(rel_path="media/deleted.png")
    finally:
        index.close()
    (project.media_dir / "active.png").write_bytes(b"active")
    (project.media_dir / "deleted.png").write_bytes(b"deleted")
    project.delete_image(project.media_dir / "deleted.png", media_id=deleted_id)
    worker = CocoExportWorker(
        project, tmp_path, "export", "annotations", True, task=CocoExportTask.BOXES
    )
    failures: list[str] = []
    progress: list[tuple[int, int]] = []
    worker.failed.connect(failures.append)
    worker.progress.connect(
        lambda current, total, text: (
            progress.append((current, total))
            if text.startswith("Processing image")
            else None
        )
    )

    worker.run()

    assert failures == []
    payload = orjson.loads((tmp_path / "export/annotations.json").read_bytes())
    assert len(payload["images"]) == 1
    assert payload["images"][0]["file_name"].endswith("active.png")
    assert progress == [(1, 1)]
    assert (project.media_dir / "deleted.png").read_bytes() == b"deleted"


@pytest.mark.parametrize("version", [1, 2])
def test_historical_coco_export_preserves_sources_and_pending_recovery(
    tmp_path: Path, version: int
) -> None:
    project = Project.create(tmp_path / "project")
    project.save_classes([{"id": 3, "name": "object"}])
    index = project.get_index()
    try:
        media_id = index.upsert_media(rel_path="media/image.png", width=12, height=10)
    finally:
        index.close()
    (project.media_dir / "image.png").write_bytes(b"image")
    annotation = BBoxAnnotation(id=99, image_id=media_id, class_id=3, bbox=(1, 2, 4, 5))
    project.annotation_path_for_image(project.media_dir / "image.png").write_bytes(
        orjson.dumps(annotation_to_json(annotation)) + b"\n"
    )
    project.project_descriptor_path.write_bytes(orjson.dumps({"version": version}))
    if version == 1:
        (project.metadata_dir / "manifest.jsonl").unlink()
    journal = recovery_dir(project.metadata_dir) / "journal.json"
    journal.parent.mkdir(parents=True)
    journal.write_bytes(b"pending rollback must not be read")
    project.set_access_mode(ProjectAccessMode.HISTORICAL_READ_ONLY)
    before = {
        path.relative_to(project.path): (path.read_bytes(), path.stat().st_mtime_ns)
        for path in project.path.rglob("*")
        if path.is_file() and not path.name.startswith(project.index_path.name)
    }
    worker = CocoExportWorker(
        project,
        tmp_path / "out",
        "dataset",
        "annotations",
        True,
        task=CocoExportTask.BOXES,
    )
    failures, completed = [], []
    worker.failed.connect(failures.append)
    worker.finished.connect(completed.append)

    worker.run()

    assert failures == []
    assert len(completed) == 1
    payload = orjson.loads((tmp_path / "out/dataset/annotations.json").read_bytes())
    assert payload["categories"][0]["name"] == "object"
    assert payload["annotations"][0]["category_id"] == 3
    assert (tmp_path / "out/dataset/images/media/image.png").read_bytes() == b"image"
    assert before == {
        path.relative_to(project.path): (path.read_bytes(), path.stat().st_mtime_ns)
        for path in project.path.rglob("*")
        if path.is_file() and not path.name.startswith(project.index_path.name)
    }


@pytest.mark.parametrize(
    "mode",
    [
        ProjectAccessMode.EDITABLE,
        ProjectAccessMode.HISTORICAL_READ_ONLY,
        ProjectAccessMode.BLOCKED,
    ],
)
@pytest.mark.parametrize(
    "destination",
    [
        "inside",
        "symlink",
        "annotation_symlink",
        "image_symlink",
        "annotation_hardlink",
        "image_hardlink",
    ],
)
def test_coco_export_rejects_unsafe_destinations(
    tmp_path: Path, mode: ProjectAccessMode, destination: str
) -> None:
    project = Project.create(tmp_path / "project")
    index = project.get_index()
    try:
        index.upsert_media(rel_path="media/image.png")
    finally:
        index.close()
    (project.media_dir / "image.png").write_bytes(b"original image")
    project.set_access_mode(
        mode, reason="Project blocked" if mode is ProjectAccessMode.BLOCKED else None
    )
    root = tmp_path / "outside"
    root.mkdir()
    if destination == "inside":
        root = project.path
    elif destination == "symlink":
        root = tmp_path / "project-link"
        try:
            root.symlink_to(project.path, target_is_directory=True)
        except OSError as exc:
            pytest.skip(f"Symlinks unavailable: {exc}")
    elif destination == "annotation_symlink":
        (root / "dataset").mkdir()
        try:
            (root / "dataset" / "annotations.json").symlink_to(
                project.path / "protected.json"
            )
        except OSError as exc:
            pytest.skip(f"Symlinks unavailable: {exc}")
    elif destination == "annotation_hardlink":
        protected = project.path / "protected.json"
        protected.write_bytes(b"protected")
        (root / "dataset").mkdir()
        try:
            (root / "dataset" / "annotations.json").hardlink_to(protected)
        except OSError as exc:
            pytest.skip(f"Hard links unavailable: {exc}")
    else:
        images = root / "dataset" / "images"
        images.mkdir(parents=True)
        if destination == "image_symlink":
            try:
                (images / "media").symlink_to(
                    project.media_dir, target_is_directory=True
                )
            except OSError as exc:
                pytest.skip(f"Symlinks unavailable: {exc}")
        else:
            protected = project.path / "protected.png"
            protected.write_bytes(b"protected")
            (images / "media").mkdir()
            try:
                (images / "media" / "image.png").hardlink_to(protected)
            except OSError as exc:
                pytest.skip(f"Hard links unavailable: {exc}")
    before = {
        path.relative_to(project.path): path.read_bytes()
        for path in project.path.rglob("*")
        if path.is_file() and not path.name.startswith(project.index_path.name)
    }
    worker = CocoExportWorker(
        project, root, "dataset", "annotations", True, task=CocoExportTask.BOXES
    )
    failures, completed = [], []
    worker.failed.connect(failures.append)
    worker.finished.connect(completed.append)

    worker.run()

    assert len(failures) == 1
    assert ("hard-linked" if "hardlink" in destination else "outside") in failures[0]
    assert completed == []
    assert before == {
        path.relative_to(project.path): path.read_bytes()
        for path in project.path.rglob("*")
        if path.is_file() and not path.name.startswith(project.index_path.name)
    }


@pytest.mark.parametrize(
    "annotation",
    [
        BBoxAnnotation(
            id=1,
            image_id=10,
            class_id=3,
            bbox=(1.0, 2.0, 4.0, 5.0),
            area=20.0,
            iscrowd=True,
            instance_id=42,
            track_id="track-1",
            score=0.91,
            origin=AnnotationOrigin(
                kind="model", id="detector", version="v2", run_id="run-1"
            ),
        ),
        MaskAnnotation(
            id=2,
            class_id=4,
            segmentation=_sample_mask_rle(),
            bbox=(2.0, 1.0, 3.0, 3.0),
            area=9.0,
            instance_id=42,
            track_id="track-1",
        ),
        PolygonAnnotation(
            id=3,
            class_id=5,
            segmentation=(((0.0, 0.0), (4.0, 0.0), (4.0, 3.0)),),
            bbox=(0.0, 0.0, 4.0, 3.0),
            area=6.0,
            instance_id=42,
            track_id="track-1",
        ),
        KeypointsAnnotation(
            id=4,
            class_id=1,
            keypoints=(
                Keypoint(point=None, visibility=KeypointVisibility.NOT_LABELED),
                Keypoint(
                    point=(10.0, 20.0),
                    visibility=KeypointVisibility.LABELED_NOT_VISIBLE,
                ),
                Keypoint(point=(11.0, 21.0), score=0.88),
            ),
            bbox=(2.0, 3.0, 20.0, 30.0),
            area=400.0,
            instance_id=42,
            track_id="track-1",
        ),
        CaptionAnnotation(id=5, image_id=10, caption="A labeled scene"),
        ImageClassAnnotation(id="image-label-6", image_id=10, class_id=6, score=0.97),
    ],
)
def test_native_json_annotation_round_trip(annotation) -> None:
    assert annotation_from_json(annotation_to_json(annotation)) == annotation


def test_native_json_object_ids_are_optional() -> None:
    payload = {
        "annotation_type": "bbox",
        "id": 1,
        "class_id": 2,
        "bbox": [0, 0, 1, 1],
    }

    annotation = annotation_from_json(payload)

    assert isinstance(annotation, BBoxAnnotation)
    assert annotation.instance_id is None and annotation.track_id is None
    assert "instance_id" not in annotation_to_json(annotation)
    assert "track_id" not in annotation_to_json(annotation)


def test_project_saves_and_loads_object_ids(tmp_path: Path) -> None:
    project = Project.create(tmp_path / "project")
    project.save_classes([{"id": 2, "name": "person"}])
    path = project.annotations_dir / "image.jpg.jsonl"
    annotations = [
        BBoxAnnotation(
            id=1, class_id=2, bbox=(0, 0, 1, 1), instance_id="person-1", track_id=7
        ),
        PolygonAnnotation(
            id=2,
            class_id=2,
            segmentation=(((0, 0), (1, 0), (0, 1)),),
            instance_id="person-1",
            track_id=7,
        ),
    ]

    assert project.save_annotations(path, annotations).ok
    result = project.load_annotations(path)

    assert result.ok
    assert result.annotations == annotations


@pytest.mark.parametrize("field", ["instance_id", "track_id"])
@pytest.mark.parametrize("value", [True, "", " ", 1.5])
def test_native_json_rejects_invalid_object_ids(field, value) -> None:
    with pytest.raises(AnnotationCodecError, match=field):
        annotation_from_json(
            {
                "annotation_type": "bbox",
                "id": 1,
                "class_id": 2,
                "bbox": [0, 0, 1, 1],
                field: value,
            }
        )


@pytest.mark.parametrize("field", ["instance_id", "track_id"])
def test_native_json_rejects_invalid_object_ids_on_write(field) -> None:
    annotation = BBoxAnnotation(id=1, class_id=2, bbox=(0, 0, 1, 1), **{field: ""})
    with pytest.raises(AnnotationCodecError, match=field):
        annotation_to_json(annotation)


def test_native_json_rejects_object_ids_on_captions() -> None:
    with pytest.raises(AnnotationCodecError, match="unsupported fields"):
        annotation_from_json(
            {
                "annotation_type": "caption",
                "id": 1,
                "caption": "A scene",
                "instance_id": 2,
            }
        )


def test_native_json_keypoints_use_named_fields() -> None:
    annotation = KeypointsAnnotation(
        id=1,
        class_id=2,
        keypoints=(
            Keypoint(
                point=(3.0, 4.0), visibility=KeypointVisibility.VISIBLE, score=0.75
            ),
        ),
    )

    payload = annotation_to_json(annotation)

    assert payload["keypoints"] == [
        {"point": [3.0, 4.0], "visibility": 2, "score": 0.75}
    ]
    assert "category_id" not in payload


def test_native_json_rejects_missing_required_ids_and_unknown_fields() -> None:
    with pytest.raises(AnnotationCodecError, match="missing required field: id"):
        annotation_from_json(
            {"annotation_type": "bbox", "class_id": 1, "bbox": [0, 0, 1, 1]}
        )

    with pytest.raises(AnnotationCodecError, match="unsupported fields"):
        annotation_from_json(
            {"annotation_type": "image_class", "id": 1, "class_id": 1, "category_id": 1}
        )


def test_native_json_rejects_invalid_bbox() -> None:
    with pytest.raises(AnnotationCodecError, match="exactly four"):
        annotation_from_json(
            {"annotation_type": "bbox", "id": 1, "class_id": 1, "bbox": [1, 2, 3]}
        )


def test_coco_bbox_maps_category_id_to_class_id() -> None:
    coco = {
        "id": 1,
        "image_id": 10,
        "category_id": 3,
        "bbox": [1, 2, 4, 5],
        "area": 20,
        "iscrowd": 0,
    }

    annotation = annotation_from_coco(coco)

    assert annotation == BBoxAnnotation(
        id=1,
        image_id=10,
        class_id=3,
        bbox=(1.0, 2.0, 4.0, 5.0),
        area=20.0,
        iscrowd=False,
    )
    assert annotation_to_coco(annotation) == coco


def test_coco_polygon_round_trip() -> None:
    coco = {
        "id": 2,
        "image_id": 10,
        "category_id": 4,
        "segmentation": [[0, 0, 4, 0, 4, 3]],
        "bbox": [0, 0, 4, 3],
        "area": 6,
        "iscrowd": 0,
    }

    annotation = annotation_from_coco(coco)

    assert isinstance(annotation, PolygonAnnotation)
    assert annotation.class_id == 4
    assert annotation.segmentation == (((0.0, 0.0), (4.0, 0.0), (4.0, 3.0)),)
    assert annotation_to_coco(annotation) == coco


def test_coco_rle_mask_round_trip() -> None:
    segmentation = {"size": [5, 6], "counts": _sample_mask_rle().counts}
    coco = {
        "id": 3,
        "image_id": 10,
        "category_id": 5,
        "segmentation": segmentation,
        "bbox": [2.0, 1.0, 3.0, 3.0],
        "area": 9,
        "iscrowd": 0,
    }

    annotation = annotation_from_coco(coco)

    assert isinstance(annotation, MaskAnnotation)
    assert annotation.class_id == 5
    assert annotation_to_coco(annotation) == coco


@pytest.mark.parametrize(
    ("counts", "expected"),
    [
        ([1, 2, 2, 1], [[0, 1, 0], [1, 0, 1]]),
        ([6], [[0, 0, 0], [0, 0, 0]]),
        ([0, 6], [[1, 1, 1], [1, 1, 1]]),
    ],
)
def test_coco_uncompressed_rle_is_converted_to_compressed_mask(
    counts, expected
) -> None:
    coco = {
        "id": 3,
        "image_id": 10,
        "category_id": 5,
        "segmentation": {"size": [2, 3], "counts": counts},
        "bbox": [0, 0, 3, 2],
        "area": sum(counts[1::2]),
        "iscrowd": 1,
    }

    annotation = annotation_from_coco(coco)

    assert isinstance(annotation, MaskAnnotation)
    encoded = annotation_to_coco(annotation)["segmentation"]
    assert isinstance(encoded["counts"], str)
    np.testing.assert_array_equal(coco_mask.decode(encoded), expected)
    assert annotation_from_json(annotation_to_json(annotation)) == annotation


@pytest.mark.parametrize(
    ("counts", "error"),
    [
        ([], "non-negative integers"),
        ([-1, 7], "non-negative integers"),
        ([True, 5], "non-negative integers"),
        ([1.5, 4.5], "non-negative integers"),
        ([5], "do not match"),
        ([7], "do not match"),
    ],
)
def test_coco_uncompressed_rle_rejects_invalid_counts(counts, error) -> None:
    coco = {
        "id": 3,
        "image_id": 10,
        "category_id": 5,
        "segmentation": {"size": [2, 3], "counts": counts},
        "bbox": [0, 0, 3, 2],
        "area": 1,
    }
    with pytest.raises(AnnotationCodecError, match=error):
        annotation_from_coco(coco)


def test_coco_keypoints_round_trip_and_derive_num_keypoints() -> None:
    coco = {
        "id": 4,
        "image_id": 10,
        "category_id": 1,
        "keypoints": [0, 0, 0, 10, 20, 1, 11, 21, 2],
        "num_keypoints": 2,
        "bbox": [2, 3, 20, 30],
        "area": 400,
        "iscrowd": 0,
    }

    annotation = annotation_from_coco(coco)

    assert isinstance(annotation, KeypointsAnnotation)
    assert annotation.keypoints == (
        Keypoint(point=None, visibility=KeypointVisibility.NOT_LABELED),
        Keypoint(point=(10.0, 20.0), visibility=KeypointVisibility.LABELED_NOT_VISIBLE),
        Keypoint(point=(11.0, 21.0), visibility=KeypointVisibility.VISIBLE),
    )
    assert annotation_to_coco(annotation) == coco


def test_coco_keypoints_reject_count_mismatch_and_unrepresentable_scores() -> None:
    payload = {
        "id": 1,
        "image_id": 10,
        "category_id": 1,
        "keypoints": [1, 2, 2],
        "num_keypoints": 0,
        "bbox": [0, 0, 2, 3],
        "area": 6,
    }
    with pytest.raises(AnnotationCodecError, match="does not match"):
        annotation_from_coco(payload)

    annotation = KeypointsAnnotation(
        id=1,
        image_id=10,
        class_id=1,
        keypoints=(
            Keypoint(
                point=(1.0, 2.0), visibility=KeypointVisibility.VISIBLE, score=0.9
            ),
        ),
        bbox=(0.0, 0.0, 2.0, 3.0),
        area=6.0,
    )
    with pytest.raises(AnnotationCodecError, match="cannot represent"):
        annotation_to_coco(annotation)


def test_coco_caption_round_trip() -> None:
    coco = {"id": 7, "image_id": 10, "caption": "A labeled scene"}
    annotation = annotation_from_coco(coco)

    assert isinstance(annotation, CaptionAnnotation)
    assert annotation_to_coco(annotation) == coco


def test_coco_image_class_export_is_not_supported() -> None:
    annotation = ImageClassAnnotation(id=8, image_id=10, class_id=2)

    with pytest.raises(AnnotationCodecError, match="no image-class"):
        annotation_to_coco(annotation)
