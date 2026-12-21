from pathlib import Path

import numpy as np
import orjson
import pytest
from hotcoco import mask as coco_mask

from visverity.annotation.types import (
    BBoxAnnotation,
    CaptionAnnotation,
    KeypointsAnnotation,
    MaskAnnotation,
    PolygonAnnotation,
)
from visverity.dataset.domain import DatasetQuery
from visverity.exporters.coco import CocoExportTask, CocoExportWorker
from visverity.exporters.coco_annotations import annotation_to_coco
from visverity.importers.coco import CocoImportWorker
from visverity.importers.coco_source import CocoSource
from visverity.dataset.media_roots import MediaRoots
from visverity.dataset.dataset import Dataset


@pytest.fixture(autouse=True)
def isolate_media_roots(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "visverity.dataset.media_roots.get_app_data_dir", lambda: tmp_path / "app-data"
    )


def test_coco_keypoint_category_metadata_survives_import_export_import(
    tmp_path: Path,
) -> None:
    source_images = tmp_path / "source-images"
    source_images.mkdir()
    (source_images / "image.png").write_bytes(b"image")
    source_json = tmp_path / "source.json"
    source_json.write_bytes(
        orjson.dumps(
            {
                "images": [
                    {"id": 1, "file_name": "image.png", "width": 10, "height": 10}
                ],
                "categories": [
                    {
                        "id": 3,
                        "name": "animal",
                        "supercategory": "living",
                        "keypoints": ["nose", "tail"],
                        "skeleton": [[1, 2]],
                    }
                ],
                "annotations": [
                    {
                        "id": 5,
                        "image_id": 1,
                        "category_id": 3,
                        "bbox": [1, 1, 4, 4],
                        "area": 16,
                        "iscrowd": 0,
                        "keypoints": [1, 1, 2, 4, 4, 2],
                        "num_keypoints": 2,
                    }
                ],
            }
        )
    )
    dataset = Dataset.create(tmp_path / "project")
    importer = CocoImportWorker(dataset, source_json, source_images, copy_media=True)
    failures = []
    importer.failed.connect(failures.append)
    importer.run()
    assert failures == []

    exporter = CocoExportWorker(
        dataset, tmp_path, "export", "annotations", True, task=CocoExportTask.KEYPOINTS
    )
    exporter.failed.connect(failures.append)
    exporter.run()
    assert failures == []
    export_json = tmp_path / "export/annotations.json"
    exported = orjson.loads(export_json.read_bytes())
    assert exported["categories"] == [
        {
            "id": 3,
            "name": "animal",
            "supercategory": "living",
            "keypoints": ["nose", "tail"],
            "skeleton": [[1, 2]],
        }
    ]

    restored = Dataset.create(tmp_path / "restored")
    reimporter = CocoImportWorker(
        restored, export_json, tmp_path / "export/images", copy_media=True
    )
    reimporter.failed.connect(failures.append)
    reimporter.run()
    assert failures == []
    classes = restored.load_classes()
    assert classes[0]["keypoints"] == ["nose", "tail"]
    assert classes[0]["skeleton"] == [[1, 2]]
    assert classes[0]["supercategory"] == "living"


@pytest.mark.parametrize("existing_classes", [False, True])
def test_coco_import_indexes_class_names_and_preserves_them_after_rehydrate(
    tmp_path: Path,
    existing_classes: bool,
) -> None:
    dataset = Dataset.create(tmp_path / "project")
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
                    {
                        "id": 4,
                        "image_id": 1,
                        "category_id": 1,
                        "bbox": [0, 0, 10, 10],
                        "area": 50,
                        "segmentation": [[0, 0, 10, 0, 0, 10]],
                    },
                    {"id": 5, "image_id": 1, "caption": "A person and bicycle"},
                ],
            }
        )
    )
    if existing_classes:
        index = dataset.get_index()
        try:
            index.replace_classes(
                [{"id": 1, "name": "person"}, {"id": 2, "name": "bicycle"}]
            )
        finally:
            index.close()
    worker = CocoImportWorker(dataset, annotations, images)
    failures, completed = [], []
    worker.failed.connect(failures.append)
    worker.finished.connect(completed.append)
    worker.run()
    assert failures == []
    assert len(completed) == 1

    for rebuilt in (False, True):
        if rebuilt:
            dataset.archive_dataset_index()
            dataset.rehydrate_dataset_index()
        index = dataset.get_index()
        try:
            assert index.total_media() == 1
            for term in ("sample", "person", "bicycle"):
                assert [
                    media.logical_path
                    for media in index.query_media(DatasetQuery(search_text=term))
                ] == [
                    "images/sample.png",
                ]
            assert [
                tuple(row)
                for row in index._get_connection().execute(
                    "SELECT annotation_type, class_id, count FROM media_class_counts "
                    "ORDER BY annotation_type, class_id"
                )
            ] == [("bbox", 1, 2), ("bbox", 2, 1), ("caption", -1, 1), ("polygon", 1, 1)]
        finally:
            index.close()


def test_coco_import_skips_annotations_for_unavailable_images(tmp_path: Path) -> None:
    dataset = Dataset.create(tmp_path / "project")
    images = tmp_path / "images"
    images.mkdir()
    (images / "sample.png").write_bytes(b"image")
    coco = tmp_path / "coco.json"
    coco.write_bytes(
        orjson.dumps(
            {
                "images": [
                    {"id": 1, "file_name": "sample.png"},
                    {"id": 2, "file_name": "missing.png"},
                    {"id": 3, "file_name": "unsupported.txt"},
                ],
                "categories": [{"id": 1, "name": "person"}],
                "annotations": [
                    {"id": 1, "image_id": 1, "category_id": 1, "bbox": [0, 0, 1, 1]},
                    *[
                        {"id": image_id, "image_id": image_id, "category_id": 1}
                        for image_id in (2, 3, 6)
                    ],
                ],
            }
        )
    )
    worker = CocoImportWorker(dataset, coco, images)
    failures, completed = [], []
    worker.failed.connect(failures.append)
    worker.finished.connect(completed.append)

    worker.run()

    assert failures == []
    assert len(completed) == 1
    assert completed[0]["missing_count"] == 1
    assert completed[0]["imported_count"] == 1
    index = dataset.get_index()
    try:
        media = index.query_media(DatasetQuery())
        assert len(media) == 1
        assert media[0].annotation_count == 1
        assert media[0].annotation_status == "done"
        assert [
            tuple(row)
            for row in index._get_connection().execute(
                "SELECT annotation_type, class_id, count FROM media_class_counts"
            )
        ] == [("bbox", 1, 1)]
    finally:
        index.close()
    index = dataset.get_index()
    try:
        media = index.find_media_by_logical_path("images/sample.png")
        assert media is not None
        annotation = dataset.annotation_path_for_media(media)
    finally:
        index.close()
    assert len(annotation.read_bytes().splitlines()) == 1


@pytest.mark.parametrize("copy_media", [False, True])
@pytest.mark.parametrize("outcome", ["success", "no_images", "invalid_annotation"])
def test_coco_import_reports_skipped_image_records(
    tmp_path: Path, copy_media: bool, outcome: str
) -> None:
    dataset = Dataset.create(tmp_path / "project")
    images = tmp_path / "images"
    images.mkdir()
    (images / "sample.png").write_bytes(b"image")
    coco = tmp_path / "coco.json"
    records: list[object] = [
        None,
        {"id": True, "file_name": "nested/invalid.png"},
        {"id": 3},
        {"id": 4, "file_name": ""},
        {"id": 5, "file_name": 10},
        {"id": 6, "file_name": "nested/unsupported.gif"},
    ]
    if outcome != "no_images":
        records.insert(0, {"id": 1, "file_name": "sample.png"})
    coco.write_bytes(
        orjson.dumps(
            {
                "images": records,
                "annotations": (
                    [{"image_id": "invalid"}] if outcome == "invalid_annotation" else []
                ),
            }
        )
    )
    worker = CocoImportWorker(dataset, coco, images, copy_media=copy_media)
    reports, failures, completed, events = [], [], [], []
    worker.skippedImagesFound.connect(
        lambda report: (reports.append(report), events.append("report"))
    )
    worker.failed.connect(
        lambda message: (failures.append(message), events.append("failed"))
    )
    worker.finished.connect(
        lambda payload: (completed.append(payload), events.append("finished"))
    )

    worker.run()

    assert len(reports) == 1
    report = reports[0]
    assert f"COCO JSON: {coco}" in report
    assert f"Image folder: {images}" in report
    assert "Skipped image records: 6" in report
    offset = 0 if outcome == "no_images" else 1
    assert f"images[{offset}]: expected an object; file_name unavailable" in report
    assert f"images[{offset + 1}]: id must be an integer" in report
    assert "file_name: nested/invalid.png" in report
    for index in range(offset + 2, offset + 5):
        assert f"images[{index}]: file_name must be a non-empty string" in report
    assert f"images[{offset + 5}]: unsupported image type" in report
    assert "file_name: nested/unsupported.gif" in report
    assert events == ["report", "finished" if outcome == "success" else "failed"]
    if outcome == "success":
        assert not failures
        assert completed[0]["imported_count"] == 1
    else:
        assert failures and not completed


def test_coco_import_emits_no_skipped_report_for_valid_images(tmp_path: Path) -> None:
    dataset = Dataset.create(tmp_path / "project")
    images = tmp_path / "images"
    images.mkdir()
    (images / "sample.png").write_bytes(b"image")
    coco = tmp_path / "coco.json"
    coco.write_bytes(orjson.dumps({"images": [{"id": 1, "file_name": "sample.png"}]}))
    worker = CocoImportWorker(dataset, coco, images)
    reports, completed, failures = [], [], []
    worker.skippedImagesFound.connect(reports.append)
    worker.finished.connect(completed.append)
    worker.failed.connect(failures.append)

    worker.run()

    assert len(completed) == 1
    assert reports == []
    assert failures == []


@pytest.mark.parametrize("copy_media", [False, True])
@pytest.mark.parametrize("invalid_id", ["missing", None, True, 1.0, 1.5, "1", []])
def test_coco_import_rejects_malformed_annotation_image_ids(
    tmp_path: Path, copy_media: bool, invalid_id: object
) -> None:
    dataset = Dataset.create(tmp_path / "project")
    images = tmp_path / "images"
    images.mkdir()
    (images / "sample.png").write_bytes(b"image")
    invalid_annotation: dict[str, object] = {
        "id": 2,
        "category_id": 1,
        "bbox": [1, 1, 1, 1],
    }
    if invalid_id != "missing":
        invalid_annotation["image_id"] = invalid_id
    coco = tmp_path / "coco.json"
    coco.write_bytes(
        orjson.dumps(
            {
                "images": [{"id": 1, "file_name": "sample.png"}],
                "categories": [{"id": 1, "name": "person"}],
                "annotations": [
                    {"id": 1, "image_id": 1, "category_id": 1, "bbox": [0, 0, 1, 1]},
                    invalid_annotation,
                ],
            }
        )
    )
    worker = CocoImportWorker(dataset, coco, images, copy_media=copy_media)
    failures, completed = [], []
    worker.failed.connect(failures.append)
    worker.finished.connect(completed.append)

    worker.run()

    assert not completed
    assert len(failures) == 1
    assert "annotation at index 1" in failures[0]
    assert "integer image_id" in failures[0]
    index = dataset.get_index()
    try:
        assert index.total_media() == 0
        assert index.list_classes() == []
    finally:
        index.close()
    assert MediaRoots(dataset.uuid).load() == {}
    assert not list(dataset.annotations_dir.rglob("*.jsonl"))
    assert not list(dataset.media_dir.rglob("*.png"))


def test_coco_import_rejects_non_object_annotations(tmp_path: Path) -> None:
    dataset = Dataset.create(tmp_path / "project")
    images = tmp_path / "images"
    images.mkdir()
    (images / "sample.png").write_bytes(b"image")
    coco = tmp_path / "coco.json"
    coco.write_bytes(
        orjson.dumps(
            {"images": [{"id": 1, "file_name": "sample.png"}], "annotations": [None]}
        )
    )
    worker = CocoImportWorker(dataset, coco, images)
    failures = []
    worker.failed.connect(failures.append)

    worker.run()

    assert len(failures) == 1
    assert "annotation at index 0 must be an object" in failures[0]


@pytest.mark.parametrize("copy_media", [False, True])
@pytest.mark.parametrize("area", [None, 12])
def test_coco_import_empty_segmentation_with_bbox_is_detection(
    tmp_path: Path, copy_media: bool, area: int | None
) -> None:
    dataset = Dataset.create(tmp_path / "project")
    images = tmp_path / "images"
    images.mkdir()
    (images / "sample.png").write_bytes(b"image")
    coco = tmp_path / "coco.json"
    coco.write_bytes(
        orjson.dumps(
            {
                "images": [{"id": 1, "file_name": "sample.png"}],
                "categories": [{"id": 1, "name": "person"}],
                "annotations": [
                    {
                        "id": 1,
                        "image_id": 1,
                        "category_id": 1,
                        "bbox": [1, 2, 3, 4],
                        "area": area,
                        "segmentation": [],
                    }
                ],
            }
        )
    )
    worker = CocoImportWorker(dataset, coco, images, copy_media=copy_media)
    failures, completed = [], []
    worker.failed.connect(failures.append)
    worker.finished.connect(completed.append)

    worker.run()

    assert failures == []
    assert len(completed) == 1
    index = dataset.get_index()
    try:
        media = index.find_media_by_logical_path("images/sample.png")
        assert media is not None
        loaded = dataset.load_annotations(dataset.annotation_path_for_media(media))
        assert loaded.ok, loaded.error
        assert len(loaded.annotations) == 1
        annotation = loaded.annotations[0]
        assert isinstance(annotation, BBoxAnnotation)
        assert annotation.bbox == (1, 2, 3, 4)
        assert [
            tuple(row)
            for row in index._get_connection().execute(
                "SELECT annotation_type, class_id, count FROM media_class_counts"
            )
        ] == [("bbox", 1, 1)]
    finally:
        index.close()


@pytest.mark.parametrize("copy_media", [False, True])
@pytest.mark.parametrize(
    "file_name", ["image.jpg", "images/image.jpg", "train/images/image.jpg"]
)
def test_coco_import_matches_selected_folder_anchor(
    tmp_path: Path, copy_media: bool, file_name: str
) -> None:
    dataset = Dataset.create(tmp_path / "project")
    images = tmp_path / "train" / "images"
    images.mkdir(parents=True)
    (images / "image.jpg").write_bytes(b"image")
    coco = tmp_path / "coco.json"
    coco.write_bytes(orjson.dumps({"images": [{"id": 1, "file_name": file_name}]}))
    worker = CocoImportWorker(
        dataset, coco, images, copy_media=copy_media, split="train"
    )
    failures, completed = [], []
    worker.failed.connect(failures.append)
    worker.finished.connect(completed.append)

    worker.run()

    assert failures == []
    assert completed[0]["imported_count"] == 1


def test_coco_import_rejects_ambiguous_folder_anchor(tmp_path: Path) -> None:
    dataset = Dataset.create(tmp_path / "project")
    images = tmp_path / "images"
    for subfolder in ("sub", "train/images/sub"):
        folder = images / subfolder
        folder.mkdir(parents=True)
        (folder / "image.jpg").write_bytes(b"image")
    coco = tmp_path / "coco.json"
    coco.write_bytes(
        orjson.dumps({"images": [{"id": 1, "file_name": "train/images/sub/image.jpg"}]})
    )
    worker = CocoImportWorker(dataset, coco, images)
    failures = []
    worker.failed.connect(failures.append)

    worker.run()

    assert failures and "Ambiguous COCO image path" in failures[0]
    index = dataset.get_index()
    try:
        assert index.total_media() == 0
    finally:
        index.close()


def test_coco_import_still_rejects_invalid_annotations_for_available_images(
    tmp_path: Path,
) -> None:
    dataset = Dataset.create(tmp_path / "project")
    images = tmp_path / "images"
    images.mkdir()
    (images / "sample.png").write_bytes(b"image")
    coco = tmp_path / "coco.json"
    coco.write_bytes(
        orjson.dumps(
            {
                "images": [{"id": 1, "file_name": "sample.png"}],
                "categories": [{"id": 1, "name": "person"}],
                "annotations": [{"id": 1, "image_id": 1, "category_id": 1}],
            }
        )
    )
    worker = CocoImportWorker(dataset, coco, images)
    failures, completed = [], []
    worker.failed.connect(failures.append)
    worker.finished.connect(completed.append)

    worker.run()

    assert len(failures) == 1
    assert "COCO object annotation must contain" in failures[0]
    assert completed == []
    index = dataset.get_index()
    try:
        assert index.total_media() == 0
    finally:
        index.close()


@pytest.mark.parametrize("copy_media", [False, True])
def test_coco_import_uncompressed_rle_survives_recovery(
    tmp_path: Path, copy_media: bool
) -> None:
    dataset = Dataset.create(tmp_path / "project")
    root = tmp_path / "train"
    images = root / "images"
    images.mkdir(parents=True)
    (images / "sample.png").write_bytes(b"image")
    coco = tmp_path / "coco.json"
    coco.write_bytes(
        orjson.dumps(
            {
                "images": [{"id": 1, "file_name": "sample.png"}],
                "categories": [{"id": 1, "name": "person"}],
                "annotations": [
                    {
                        "id": 1,
                        "image_id": 1,
                        "category_id": 1,
                        "bbox": [0, 0, 3, 2],
                        "area": 3,
                        "iscrowd": 1,
                        "segmentation": {"size": [2, 3], "counts": [1, 2, 2, 1]},
                    }
                ],
            }
        )
    )
    worker = CocoImportWorker(dataset, coco, root, copy_media=copy_media, split="train")
    failures, completed = [], []
    worker.failed.connect(failures.append)
    worker.finished.connect(completed.append)
    worker.run()
    assert failures == []
    assert len(completed) == 1

    for rebuild in (False, True):
        if rebuild:
            dataset.archive_dataset_index()
            dataset.rehydrate_dataset_index()
        index = dataset.get_index()
        try:
            media = index.find_media_by_logical_path("train/images/sample.png")
            assert media is not None
            assert media.annotation_count == 1
            assert (
                index._get_connection()
                .execute(
                    "SELECT split FROM dataset_splits WHERE media_id = ?", (media.id,)
                )
                .fetchone()[0]
                == "train"
            )
            loaded = dataset.load_annotations(dataset.annotation_path_for_media(media))
            assert loaded.ok and len(loaded.annotations) == 1
            annotation = loaded.annotations[0]
            assert isinstance(annotation, MaskAnnotation)
            assert annotation.iscrowd
            segmentation = annotation_to_coco(annotation)["segmentation"]
            assert isinstance(segmentation["counts"], str)
            np.testing.assert_array_equal(
                coco_mask.decode(segmentation), [[0, 1, 0], [1, 0, 1]]
            )
        finally:
            index.close()


@pytest.mark.parametrize("copy_media", [False, True])
def test_coco_import_standalone_keypoints_and_compressed_mask(
    tmp_path: Path, copy_media: bool
) -> None:
    dataset = Dataset.create(tmp_path / "project")
    images = tmp_path / "images"
    images.mkdir()
    (images / "sample.png").write_bytes(b"image")
    (images / "empty.png").write_bytes(b"empty")
    mask = np.asfortranarray([[0, 1, 0], [1, 0, 1]], dtype=np.uint8)
    encoded = coco_mask.encode(mask)
    counts = encoded["counts"]
    coco = tmp_path / "coco.json"
    coco.write_bytes(
        orjson.dumps(
            {
                "images": [
                    {"id": 1, "file_name": "sample.png", "width": 3, "height": 2},
                    {"id": 2, "file_name": "empty.png", "width": 3, "height": 2},
                ],
                "categories": [{"id": 1, "name": "person"}],
                "annotations": [
                    {
                        "id": 1,
                        "image_id": 1,
                        "category_id": 1,
                        "bbox": [0, 0, 3, 2],
                        "area": 6,
                        "keypoints": [0, 0, 0, 1, 1, 1, 2, 1, 2],
                        "num_keypoints": 2,
                    },
                    {
                        "id": 2,
                        "image_id": 1,
                        "category_id": 1,
                        "bbox": [0, 0, 3, 2],
                        "area": 3,
                        "iscrowd": 1,
                        "segmentation": {
                            "size": [2, 3],
                            "counts": counts.decode()
                            if isinstance(counts, bytes)
                            else counts,
                        },
                    },
                    {"id": 3, "image_id": 1, "caption": "A person"},
                ],
            }
        )
    )
    worker = CocoImportWorker(dataset, coco, images, copy_media=copy_media, split="val")
    failures, completed = [], []
    worker.failed.connect(failures.append)
    worker.finished.connect(completed.append)

    worker.run()

    assert not failures
    assert completed[0]["imported_count"] == 2
    for rebuild in (False, True):
        if rebuild:
            dataset.archive_dataset_index()
            dataset.rehydrate_dataset_index()
        index = dataset.get_index()
        try:
            media = index.find_media_by_logical_path("val/sample.png")
            empty = index.find_media_by_logical_path("val/empty.png")
            assert media is not None and empty is not None
            assert (media.width, media.height) == (3, 2)
            assert (media.annotation_count, media.annotation_status) == (3, "done")
            assert (empty.annotation_count, empty.annotation_status) == (0, "unstarted")
            loaded = dataset.load_annotations(dataset.annotation_path_for_media(media))
            assert loaded.ok
            points, imported_mask, caption = loaded.annotations
            assert isinstance(points, KeypointsAnnotation)
            assert isinstance(imported_mask, MaskAnnotation)
            assert isinstance(caption, CaptionAnnotation)
            assert points.instance_id is None and imported_mask.instance_id is None
            assert [point.point for point in points.keypoints] == [None, (1, 1), (2, 1)]
            assert [point.visibility for point in points.keypoints] == [0, 1, 2]
            assert imported_mask.iscrowd
            np.testing.assert_array_equal(
                coco_mask.decode(annotation_to_coco(imported_mask)["segmentation"]),
                mask,
            )
            assert caption.caption == "A person"
            assert [
                tuple(row)
                for row in index._get_connection().execute(
                    "SELECT annotation_type, class_id, count FROM media_class_counts "
                    "ORDER BY annotation_type"
                )
            ] == [("caption", -1, 1), ("keypoints", 1, 1), ("mask", 1, 1)]
        finally:
            index.close()


@pytest.mark.parametrize("copy_media", [False, True])
def test_coco_import_invalid_uncompressed_rle_rolls_back(
    tmp_path: Path, copy_media: bool
) -> None:
    dataset = Dataset.create(tmp_path / "project")
    root = tmp_path / "train"
    root.mkdir()
    (root / "sample.png").write_bytes(b"image")
    coco = tmp_path / "coco.json"
    coco.write_bytes(
        orjson.dumps(
            {
                "images": [{"id": 1, "file_name": "sample.png"}],
                "categories": [{"id": 1, "name": "person"}],
                "annotations": [
                    {
                        "id": 2,
                        "image_id": 1,
                        "category_id": 1,
                        "bbox": [0, 0, 1, 1],
                    },
                    {
                        "id": 1,
                        "image_id": 1,
                        "category_id": 1,
                        "bbox": [0, 0, 3, 2],
                        "area": 1,
                        "segmentation": {"size": [2, 3], "counts": [7]},
                    },
                ],
            }
        )
    )
    worker = CocoImportWorker(dataset, coco, root, split="train", copy_media=copy_media)
    failures, completed = [], []
    worker.failed.connect(failures.append)
    worker.finished.connect(completed.append)
    worker.run()
    assert not completed
    assert failures and "counts do not match" in failures[0]
    index = dataset.get_index()
    try:
        assert index.total_media() == 0
        assert index.list_classes() == []
        assert (
            index._get_connection()
            .execute("SELECT count(*) FROM dataset_splits")
            .fetchone()[0]
            == 0
        )
    finally:
        index.close()
    assert MediaRoots(dataset.uuid).load() == {}
    assert not list(dataset.annotations_dir.rglob("*.jsonl"))
    assert not list(dataset.media_dir.rglob("*.png"))


def test_coco_source_translates_keypoints_without_mutating_records(
    tmp_path: Path,
) -> None:
    coco = tmp_path / "coco.json"
    coco.write_bytes(
        orjson.dumps(
            {
                "images": [{"id": 1, "file_name": "sample.png"}],
                "categories": [{"id": 1, "name": "person"}],
                "annotations": [
                    {
                        "id": 7,
                        "image_id": 1,
                        "category_id": 1,
                        "bbox": [0, 0, 3, 2],
                        "area": 6,
                        "keypoints": [1, 1, 2, 0, 0, 0],
                        "num_keypoints": 1,
                    }
                ],
            }
        )
    )
    source = CocoSource(coco)
    source.prepare_annotations({1})
    original = coco.read_bytes()
    result = list(source.annotations_for_image(1, 42, {1: 9}))
    assert len(result) == 1
    annotation = annotation_to_coco(result[0])
    assert annotation["image_id"] == 42
    assert annotation["category_id"] == 9
    assert annotation["keypoints"] == [1, 1, 2, 0, 0, 0]
    assert coco.read_bytes() == original
    assert source._annotations[1][0]["image_id"] == 1
    assert source._annotations[1][0]["category_id"] == 1
    assert source._annotations[1][0]["keypoints"] == [1, 1, 2, 0, 0, 0]


@pytest.mark.parametrize("copy_media", [False, True])
@pytest.mark.parametrize("segmentation_kind", ["polygon", "compressed", "uncompressed"])
def test_coco_import_links_combined_representations(
    tmp_path: Path, copy_media: bool, segmentation_kind: str
) -> None:
    dataset = Dataset.create(tmp_path / "project")
    images = tmp_path / "images"
    images.mkdir()
    (images / "sample.png").write_bytes(b"image")
    if segmentation_kind == "polygon":
        segmentation = [[0, 0, 3, 0, 0, 2]]
    elif segmentation_kind == "compressed":
        encoded = coco_mask.encode(
            np.asfortranarray([[0, 1, 0], [1, 0, 1]], dtype=np.uint8)
        )
        counts = encoded["counts"]
        segmentation = {
            "size": [2, 3],
            "counts": counts.decode("utf-8") if isinstance(counts, bytes) else counts,
        }
    else:
        segmentation = {"size": [2, 3], "counts": [1, 2, 2, 1]}
    coco = tmp_path / "coco.json"
    coco.write_bytes(
        orjson.dumps(
            {
                "images": [{"id": 5, "file_name": "sample.png"}],
                "categories": [{"id": 1, "name": "person"}],
                "annotations": [
                    *[
                        {
                            "id": 7,
                            "image_id": 5,
                            "category_id": 1,
                            "bbox": [0, 0, 3, 2],
                            "area": 3,
                            "iscrowd": 1,
                            "segmentation": segmentation,
                            "keypoints": [x, 1, 2, 0, 0, 0],
                            "num_keypoints": 1,
                        }
                        for x in (1, 2)
                    ],
                    {"id": 7, "image_id": 5, "category_id": 1, "bbox": [0, 0, 1, 1]},
                    {"id": 7, "image_id": 5, "caption": "Two people"},
                ],
            }
        )
    )
    source = CocoSource(coco)
    source.prepare_annotations({5})
    original_records = orjson.dumps(source._annotations[5])
    assert len(list(source.annotations_for_image(5, 42, {1: 9}))) == 6
    assert orjson.dumps(source._annotations[5]) == original_records
    index = dataset.get_index()
    try:
        index.upsert_class(class_id=1, name="existing", color="#123456")
        index.upsert_class(class_id=9, name="person", color="#abcdef")
    finally:
        index.close()
    worker = CocoImportWorker(dataset, coco, images, copy_media=copy_media)
    failures, completed = [], []
    worker.failed.connect(failures.append)
    worker.finished.connect(completed.append)

    worker.run()

    assert failures == []
    assert completed[0]["imported_count"] == 1
    for rebuild in (False, True):
        if rebuild:
            dataset.archive_dataset_index()
            dataset.rehydrate_dataset_index()
        index = dataset.get_index()
        try:
            media = index.find_media_by_logical_path("images/sample.png")
            assert media is not None
            assert media.annotation_count == 6
            assert media.annotation_status == "done"
            loaded = dataset.load_annotations(dataset.annotation_path_for_media(media))
            assert loaded.ok
            annotations = loaded.annotations
            assert [annotation.id for annotation in annotations] == list(range(1, 7))
            expected_type = (
                PolygonAnnotation if segmentation_kind == "polygon" else MaskAnnotation
            )
            assert isinstance(annotations[0], expected_type)
            assert isinstance(annotations[1], KeypointsAnnotation)
            assert isinstance(annotations[2], expected_type)
            assert isinstance(annotations[3], KeypointsAnnotation)
            assert isinstance(annotations[4], BBoxAnnotation)
            assert isinstance(annotations[5], CaptionAnnotation)
            first_segment, first_points, second_segment, second_points = annotations[:4]
            assert isinstance(first_segment, (MaskAnnotation, PolygonAnnotation))
            assert isinstance(first_points, KeypointsAnnotation)
            assert isinstance(second_segment, (MaskAnnotation, PolygonAnnotation))
            assert isinstance(second_points, KeypointsAnnotation)
            assert first_segment.instance_id == first_points.instance_id
            assert second_segment.instance_id == second_points.instance_id
            assert first_segment.instance_id is not None
            assert second_segment.instance_id is not None
            assert first_segment.instance_id != second_segment.instance_id
            for annotation in (
                first_segment,
                first_points,
                second_segment,
                second_points,
            ):
                assert annotation.image_id == media.id
                assert annotation.class_id == 9
                assert annotation.bbox == (0, 0, 3, 2)
                assert annotation.area == 3
                assert annotation.iscrowd
            assert first_points.keypoints[0].point == (1, 1)
            assert second_points.keypoints[0].point == (2, 1)
            if isinstance(first_segment, PolygonAnnotation):
                assert first_segment.segmentation == (((0, 0), (3, 0), (0, 2)),)
            else:
                np.testing.assert_array_equal(
                    coco_mask.decode(annotation_to_coco(first_segment)["segmentation"]),
                    [[0, 1, 0], [1, 0, 1]],
                )
            assert [
                tuple(row)
                for row in index._get_connection().execute(
                    "SELECT annotation_type, class_id, count FROM media_class_counts "
                    "ORDER BY annotation_type, class_id"
                )
            ] == sorted(
                [
                    ("bbox", 9, 1),
                    ("caption", -1, 1),
                    ("keypoints", 9, 2),
                    ("polygon" if segmentation_kind == "polygon" else "mask", 9, 2),
                ]
            )
        finally:
            index.close()


def test_coco_source_accepts_keypoints_with_empty_segmentation(
    tmp_path: Path,
) -> None:
    coco = tmp_path / "coco.json"
    record = {
        "id": 3,
        "image_id": 1,
        "category_id": 1,
        "bbox": [0, 0, 3, 2],
        "area": 6,
        "segmentation": [],
        "keypoints": [1, 1, 2],
        "num_keypoints": 1,
    }
    coco.write_bytes(orjson.dumps({"images": [{"id": 1}], "annotations": [record]}))
    source = CocoSource(coco)
    source.prepare_annotations({1})

    result = list(source.annotations_for_image(1, 42, {1: 9}))

    assert len(result) == 1
    assert isinstance(result[0], KeypointsAnnotation)
    assert result[0].instance_id is None
    assert result[0].bbox == (0, 0, 3, 2)
    assert source._annotations[1][0] == record


@pytest.mark.parametrize("copy_media", [False, True])
@pytest.mark.parametrize("invalid", ["segmentation", "keypoints"])
def test_coco_invalid_combined_annotation_rolls_back(
    tmp_path: Path, copy_media: bool, invalid: str
) -> None:
    dataset = Dataset.create(tmp_path / "project")
    images = tmp_path / "images"
    images.mkdir()
    (images / "sample.png").write_bytes(b"image")
    record = {
        "id": 1,
        "image_id": 1,
        "category_id": 1,
        "bbox": [0, 0, 3, 2],
        "area": 3,
        "segmentation": [[0, 0, 3, 0, 0, 2]],
        "keypoints": [1, 1, 2],
        "num_keypoints": 1,
    }
    if invalid == "segmentation":
        record["segmentation"] = [[0, 0, 1]]
    else:
        record["num_keypoints"] = 0
    coco = tmp_path / "coco.json"
    coco.write_bytes(
        orjson.dumps(
            {
                "images": [{"id": 1, "file_name": "sample.png"}],
                "categories": [{"id": 1, "name": "person"}],
                "annotations": [record],
            }
        )
    )
    worker = CocoImportWorker(dataset, coco, images, copy_media=copy_media)
    failures, completed = [], []
    worker.failed.connect(failures.append)
    worker.finished.connect(completed.append)

    worker.run()

    assert not completed
    assert len(failures) == 1
    assert (
        "segmentation" if invalid == "segmentation" else "num_keypoints"
    ) in failures[0]
    index = dataset.get_index()
    try:
        assert index.total_media() == 0
        assert index.list_classes() == []
    finally:
        index.close()
    assert MediaRoots(dataset.uuid).load() == {}
    assert not list(dataset.annotations_dir.rglob("*.jsonl"))
    assert not list(dataset.media_dir.rglob("*.png"))


def test_coco_import_preserves_classless_captions_and_duplicate_source_ids(
    tmp_path: Path,
) -> None:
    dataset = Dataset.create(tmp_path / "project")
    images = tmp_path / "images"
    images.mkdir()
    (images / "sample.png").write_bytes(b"image")
    coco = tmp_path / "coco.json"
    coco.write_bytes(
        orjson.dumps(
            {
                "images": [{"id": 1, "file_name": "sample.png"}],
                "categories": [{"id": 1, "name": "person"}],
                "annotations": [
                    {"id": 1, "image_id": 1, "caption": "A caption"},
                    {"id": 1, "image_id": 1, "category_id": 1, "bbox": [0, 0, 1, 1]},
                ],
            }
        )
    )
    worker = CocoImportWorker(dataset, coco, images)
    failures, completed = [], []
    worker.failed.connect(failures.append)
    worker.finished.connect(completed.append)
    worker.run()
    assert failures == []
    assert completed[0]["imported_count"] == 1
    index = dataset.get_index()
    try:
        record = index.query_media(DatasetQuery())[0]
        annotations = [
            orjson.loads(line)
            for line in dataset.annotation_path_for_media(record)
            .read_bytes()
            .splitlines()
        ]
        assert [annotation["id"] for annotation in annotations] == [1, 2]
        assert annotations[0]["caption"] == "A caption"
        assert annotations[1]["class_id"] == 1
    finally:
        index.close()


@pytest.mark.parametrize("categories", [None, []])
@pytest.mark.parametrize("copy_media", [False, True])
def test_caption_only_import_preserves_existing_classes_and_annotations(
    tmp_path: Path, categories: list | None, copy_media: bool
) -> None:
    dataset = Dataset.create(tmp_path / "project")
    old_image = dataset.media_dir / "old.png"
    old_image.write_bytes(b"old")
    index = dataset.get_index()
    try:
        index.replace_classes(
            [{"id": 5, "name": "person", "color": "#123456", "keypoints": ["nose"]}]
        )
        old_id = index.upsert_media(rel_path="media/old.png")
        index.replace_media_class_counts(old_id, {("bbox", 5): 1})
        before_classes = [record.to_dict() for record in index.list_classes()]
    finally:
        index.close()
    old_annotations = dataset.annotation_path_for_image(old_image)
    original = b'{"id":1,"image_id":1,"annotation_type":"bbox","class_id":5,"bbox":[0,0,1,1]}\n'
    old_annotations.write_bytes(original)
    images = tmp_path / "images"
    images.mkdir()
    (images / "caption.png").write_bytes(b"new")
    coco_dataset = {
        "images": [{"id": 1, "file_name": "caption.png"}],
        "annotations": [{"id": 1, "image_id": 1, "caption": "A caption"}],
    }
    if categories is not None:
        coco_dataset["categories"] = categories
    coco = tmp_path / "coco.json"
    coco.write_bytes(orjson.dumps(coco_dataset))
    worker = CocoImportWorker(dataset, coco, images, copy_media=copy_media)
    failures, completed = [], []
    worker.failed.connect(failures.append)
    worker.finished.connect(completed.append)
    worker.run()
    assert failures == []
    assert completed[0]["imported_count"] == 1
    assert old_annotations.read_bytes() == original
    index = dataset.get_index()
    try:
        assert [record.to_dict() for record in index.list_classes()] == before_classes
        assert index.get_media(old_id).annotation_count == 1
        imported = index.find_media_by_logical_path("images/caption.png")
        assert imported is not None
        caption = orjson.loads(dataset.annotation_path_for_media(imported).read_bytes())
        assert caption["caption"] == "A caption"
        assert index.summary_stats().total_annotations == 2
    finally:
        index.close()


@pytest.mark.parametrize(
    ("existing_definition", "existing_keypoints", "incoming_definition", "succeeds"),
    [
        (None, False, {"keypoints": ["nose", "tail"], "skeleton": [[1, 2]]}, True),
        (
            {"keypoints": ["nose", "tail"], "skeleton": [[1, 2]]},
            True,
            {"keypoints": ["nose", "tail"], "skeleton": [[2, 1]]},
            True,
        ),
        (
            {"keypoints": ["nose", "tail"], "skeleton": [[1, 2]]},
            True,
            {"keypoints": ["tail", "nose"], "skeleton": [[1, 2]]},
            False,
        ),
        (None, True, {"keypoints": ["nose", "tail"], "skeleton": [[1, 2]]}, False),
        (None, True, {}, False),
        ({"keypoints": ["nose", "tail"]}, False, {}, False),
        (None, False, {}, True),
        (None, False, {"keypoints": [], "skeleton": []}, True),
        ({"keypoints": []}, False, {"keypoints": ["nose", "tail"]}, True),
        (
            {"keypoints": ["nose", "tail"]},
            False,
            {"keypoints": ["nose", "tail"], "skeleton": [[1, 2]]},
            True,
        ),
        (
            {"keypoints": ["nose", "tail"], "skeleton": []},
            True,
            {"keypoints": ["nose", "tail"], "skeleton": [[1, 2]]},
            False,
        ),
        (
            {"keypoints": ["nose", "tail"]},
            True,
            {"keypoints": ["nose", "tail"], "skeleton": [[1, 2]]},
            False,
        ),
    ],
)
def test_coco_keypoint_definition_compatibility(
    tmp_path: Path,
    existing_definition: dict | None,
    existing_keypoints: bool,
    incoming_definition: dict,
    succeeds: bool,
) -> None:
    dataset = Dataset.create(tmp_path / "project")
    old_image = dataset.media_dir / "old.png"
    old_image.write_bytes(b"old")
    index = dataset.get_index()
    try:
        class_data = {
            "id": 7,
            "name": "animal",
            "color": "#123456",
            "supercategory": "existing",
            **(existing_definition or {}),
        }
        index.replace_classes([class_data])
        old_id = index.upsert_media(rel_path="media/old.png")
        if existing_keypoints:
            index.replace_media_class_counts(old_id, {("keypoints", 7): 1})
            if existing_definition is None and incoming_definition:
                index.delete_media(old_id)
        before = index.list_classes()[0].to_dict()
    finally:
        index.close()
    old_annotations = dataset.annotation_path_for_image(old_image)
    old_annotations.write_bytes(b"preserved\n")
    images = tmp_path / "images"
    images.mkdir()
    (images / "new.png").write_bytes(b"new")
    coco = tmp_path / "coco.json"
    coco.write_bytes(
        orjson.dumps(
            {
                "images": [{"id": 1, "file_name": "new.png"}],
                "categories": [{"id": 3, "name": "animal", **incoming_definition}],
                "annotations": [
                    {
                        "id": 1,
                        "image_id": 1,
                        "category_id": 3,
                        "bbox": [0, 0, 3, 3],
                        "area": 9,
                        "keypoints": [1, 1, 2, 2, 2, 2],
                    }
                ],
            }
        )
    )
    worker = CocoImportWorker(dataset, coco, images, copy_media=True)
    failures, completed = [], []
    worker.failed.connect(failures.append)
    worker.finished.connect(completed.append)
    worker.run()
    assert bool(completed) is succeeds
    assert bool(failures) is not succeeds
    assert old_annotations.read_bytes() == b"preserved\n"
    index = dataset.get_index()
    try:
        after = index.list_classes()[0].to_dict()
        assert after["id"] == 7
        assert after["color"] == "#123456"
        assert after["supercategory"] == "existing"
        if succeeds:
            assert index.total_media() == 2
            if incoming_definition.get("keypoints"):
                assert after["keypoints"] == incoming_definition["keypoints"]
                if existing_definition and "skeleton" in existing_definition:
                    assert after["skeleton"] == existing_definition["skeleton"]
                elif "skeleton" in incoming_definition:
                    assert after["skeleton"] == incoming_definition["skeleton"]
        else:
            assert "keypoint" in failures[0].lower()
            assert after == before
            assert index.total_media() == 1
            assert not list(dataset.media_dir.rglob("new.png"))
    finally:
        index.close()


@pytest.mark.parametrize(
    ("definition", "coordinates", "succeeds"),
    [
        (
            {"keypoints": ["nose", "tail"], "skeleton": [[1, 2]]},
            [1, 1, 2, 2, 2, 2],
            True,
        ),
        ({"keypoints": ["nose", "tail"]}, [1, 1, 2], False),
        ({"keypoints": ["nose", "nose"]}, [1, 1, 2, 2, 2, 2], False),
        (
            {"keypoints": ["nose", "tail"], "skeleton": [[1, 3]]},
            [1, 1, 2, 2, 2, 2],
            False,
        ),
    ],
)
def test_coco_new_class_keypoint_metadata_is_validated_and_preserved(
    tmp_path: Path, definition: dict, coordinates: list[int], succeeds: bool
) -> None:
    dataset = Dataset.create(tmp_path / "project")
    images = tmp_path / "images"
    images.mkdir()
    (images / "sample.png").write_bytes(b"image")
    coco = tmp_path / "coco.json"
    coco.write_bytes(
        orjson.dumps(
            {
                "images": [{"id": 1, "file_name": "sample.png"}],
                "categories": [{"id": 4, "name": "animal", **definition}],
                "annotations": [
                    {
                        "id": 1,
                        "image_id": 1,
                        "category_id": 4,
                        "bbox": [0, 0, 3, 3],
                        "area": 9,
                        "keypoints": coordinates,
                    }
                ],
            }
        )
    )
    worker = CocoImportWorker(dataset, coco, images, copy_media=True)
    failures, completed = [], []
    worker.failed.connect(failures.append)
    worker.finished.connect(completed.append)
    worker.run()
    assert bool(completed) is succeeds
    assert bool(failures) is not succeeds
    if succeeds:
        dataset.archive_dataset_index()
        dataset.rehydrate_dataset_index()
    index = dataset.get_index()
    try:
        if succeeds:
            metadata = index.list_classes()[0].metadata
            assert metadata["keypoints"] == definition["keypoints"]
            assert metadata["skeleton"] == definition["skeleton"]
            assert index.total_media() == 1
        else:
            assert "keypoint" in failures[0].lower()
            assert index.list_classes() == []
            assert index.total_media() == 0
    finally:
        index.close()


def test_coco_keypoint_metadata_update_rolls_back_on_invalid_annotations(
    tmp_path: Path,
) -> None:
    dataset = Dataset.create(tmp_path / "project")
    index = dataset.get_index()
    try:
        index.upsert_class(class_id=7, name="animal", color="#123456")
        before = index.list_classes()[0].to_dict()
    finally:
        index.close()
    images = tmp_path / "images"
    images.mkdir()
    (images / "sample.png").write_bytes(b"image")
    coco = tmp_path / "coco.json"
    coco.write_bytes(
        orjson.dumps(
            {
                "images": [{"id": 1, "file_name": "sample.png"}],
                "categories": [
                    {"id": 4, "name": "animal", "keypoints": ["nose", "tail"]}
                ],
                "annotations": [
                    {
                        "id": 1,
                        "image_id": 1,
                        "category_id": 4,
                        "bbox": [0, 0, 3, 3],
                        "area": 9,
                        "keypoints": [1, 1, 2],
                    }
                ],
            }
        )
    )
    failures = []
    worker = CocoImportWorker(dataset, coco, images, copy_media=True)
    worker.failed.connect(failures.append)
    worker.run()
    assert failures and "keypoint count" in failures[0].lower()
    index = dataset.get_index()
    try:
        assert index.list_classes()[0].to_dict() == before
        assert index.total_media() == 0
    finally:
        index.close()
    assert not list(dataset.media_dir.rglob("sample.png"))


def test_coco_bbox_import_does_not_require_keypoint_definition(tmp_path: Path) -> None:
    dataset = Dataset.create(tmp_path / "project")
    index = dataset.get_index()
    try:
        index.replace_classes(
            [{"id": 7, "name": "animal", "keypoints": ["nose", "tail"]}]
        )
        old_id = index.upsert_media(rel_path="media/old.png")
        index.replace_media_class_counts(old_id, {("keypoints", 7): 1})
    finally:
        index.close()
    images = tmp_path / "images"
    images.mkdir()
    (images / "sample.png").write_bytes(b"image")
    coco = tmp_path / "coco.json"
    coco.write_bytes(
        orjson.dumps(
            {
                "images": [{"id": 1, "file_name": "sample.png"}],
                "categories": [{"id": 4, "name": "animal"}],
                "annotations": [
                    {"id": 1, "image_id": 1, "category_id": 4, "bbox": [0, 0, 3, 3]}
                ],
            }
        )
    )
    failures, completed = [], []
    worker = CocoImportWorker(dataset, coco, images)
    worker.failed.connect(failures.append)
    worker.finished.connect(completed.append)
    worker.run()
    assert failures == []
    assert completed[0]["imported_count"] == 1
    index = dataset.get_index()
    try:
        assert index.list_classes()[0].metadata["keypoints"] == ["nose", "tail"]
        record = index.find_media_by_logical_path("images/sample.png")
        assert record is not None
        annotation = orjson.loads(
            dataset.annotation_path_for_media(record).read_bytes()
        )
        assert annotation["class_id"] == 7
        assert annotation["bbox"] == [0, 0, 3, 3]
    finally:
        index.close()
