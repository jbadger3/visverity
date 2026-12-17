from pathlib import Path

import numpy as np
import orjson
import pytest
from hotcoco import mask as coco_mask

from visverity.annotation.types import MaskAnnotation
from visverity.dataset.domain import DatasetQuery
from visverity.exporters.coco_annotations import annotation_to_coco
from visverity.importers.coco import CocoImportWorker
from visverity.projects.media_roots import MediaRoots
from visverity.projects.project import Project


@pytest.fixture(autouse=True)
def isolate_media_roots(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "visverity.projects.media_roots.get_app_data_dir", lambda: tmp_path / "app-data"
    )


@pytest.mark.parametrize("existing_classes", [False, True])
def test_coco_import_indexes_class_names_and_preserves_them_after_rehydrate(
    tmp_path: Path,
    existing_classes: bool,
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
        index = project.get_index()
        try:
            index.replace_classes(
                [{"id": 1, "name": "person"}, {"id": 2, "name": "bicycle"}]
            )
        finally:
            index.close()
    worker = CocoImportWorker(project, annotations, images)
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
    project = Project.create(tmp_path / "project")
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
    worker = CocoImportWorker(project, coco, images)
    failures, completed = [], []
    worker.failed.connect(failures.append)
    worker.finished.connect(completed.append)

    worker.run()

    assert failures == []
    assert len(completed) == 1
    assert completed[0]["missing_count"] == 1
    assert completed[0]["imported_count"] == 1
    index = project.get_index()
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
    index = project.get_index()
    try:
        media = index.find_media_by_logical_path("images/sample.png")
        assert media is not None
        annotation = project.annotation_path_for_media(media)
    finally:
        index.close()
    assert len(annotation.read_bytes().splitlines()) == 1


@pytest.mark.parametrize("copy_media", [False, True])
@pytest.mark.parametrize(
    "file_name", ["image.jpg", "images/image.jpg", "train/images/image.jpg"]
)
def test_coco_import_matches_selected_folder_anchor(
    tmp_path: Path, copy_media: bool, file_name: str
) -> None:
    project = Project.create(tmp_path / "project")
    images = tmp_path / "train" / "images"
    images.mkdir(parents=True)
    (images / "image.jpg").write_bytes(b"image")
    coco = tmp_path / "coco.json"
    coco.write_bytes(orjson.dumps({"images": [{"id": 1, "file_name": file_name}]}))
    worker = CocoImportWorker(
        project, coco, images, copy_media=copy_media, split="train"
    )
    failures, completed = [], []
    worker.failed.connect(failures.append)
    worker.finished.connect(completed.append)

    worker.run()

    assert failures == []
    assert completed[0]["imported_count"] == 1


def test_coco_import_rejects_ambiguous_folder_anchor(tmp_path: Path) -> None:
    project = Project.create(tmp_path / "project")
    images = tmp_path / "images"
    for subfolder in ("sub", "train/images/sub"):
        folder = images / subfolder
        folder.mkdir(parents=True)
        (folder / "image.jpg").write_bytes(b"image")
    coco = tmp_path / "coco.json"
    coco.write_bytes(
        orjson.dumps({"images": [{"id": 1, "file_name": "train/images/sub/image.jpg"}]})
    )
    worker = CocoImportWorker(project, coco, images)
    failures = []
    worker.failed.connect(failures.append)

    worker.run()

    assert failures and "Ambiguous COCO image path" in failures[0]
    index = project.get_index()
    try:
        assert index.total_media() == 0
    finally:
        index.close()


def test_coco_import_still_rejects_invalid_annotations_for_available_images(
    tmp_path: Path,
) -> None:
    project = Project.create(tmp_path / "project")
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
    worker = CocoImportWorker(project, coco, images)
    failures, completed = [], []
    worker.failed.connect(failures.append)
    worker.finished.connect(completed.append)

    worker.run()

    assert len(failures) == 1
    assert "COCO object annotation must contain" in failures[0]
    assert completed == []
    index = project.get_index()
    try:
        assert index.total_media() == 0
    finally:
        index.close()


@pytest.mark.parametrize("copy_media", [False, True])
def test_coco_import_uncompressed_rle_survives_recovery(
    tmp_path: Path, copy_media: bool
) -> None:
    project = Project.create(tmp_path / "project")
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
    worker = CocoImportWorker(project, coco, root, copy_media=copy_media, split="train")
    failures, completed = [], []
    worker.failed.connect(failures.append)
    worker.finished.connect(completed.append)
    worker.run()
    assert failures == []
    assert len(completed) == 1

    for rebuild in (False, True):
        if rebuild:
            project.archive_project_index()
            project.rehydrate_project_index()
        index = project.get_index()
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
            loaded = project.load_annotations(project.annotation_path_for_media(media))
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


def test_coco_import_invalid_uncompressed_rle_rolls_back(tmp_path: Path) -> None:
    project = Project.create(tmp_path / "project")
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
                        "id": 1,
                        "image_id": 1,
                        "category_id": 1,
                        "bbox": [0, 0, 3, 2],
                        "area": 1,
                        "segmentation": {"size": [2, 3], "counts": [7]},
                    }
                ],
            }
        )
    )
    worker = CocoImportWorker(project, coco, root, split="train")
    failures, completed = [], []
    worker.failed.connect(failures.append)
    worker.finished.connect(completed.append)
    worker.run()
    assert not completed
    assert failures and "counts do not match" in failures[0]
    index = project.get_index()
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
    assert MediaRoots(project.uuid).load() == {}
    assert not list(project.annotations_dir.rglob("*.jsonl"))
