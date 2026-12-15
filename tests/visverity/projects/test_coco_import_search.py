from pathlib import Path

import orjson
import pytest

from visverity.dataset.domain import DatasetQuery
from visverity.importers.coco import CocoImportWorker
from visverity.projects.project import Project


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
    if existing_missing_counts:
        index = project.get_index()
        try:
            index.replace_classes(
                [{"id": 1, "name": "person"}, {"id": 2, "name": "bicycle"}]
            )
            media_id = index.upsert_media(rel_path="media/images/sample.png")
            index.set_annotation_state(media_id, status="done")
            assert index.query_media(DatasetQuery(search_text="person")) == []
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
                    media.rel_path
                    for media in index.query_media(DatasetQuery(search_text=term))
                ] == [
                    "media/images/sample.png",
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
                    {"id": 4, "file_name": "sample.png"},
                    {"id": 5, "file_name": "../outside.png"},
                ],
                "categories": [{"id": 1, "name": "person"}],
                "annotations": [
                    {"id": 1, "image_id": 1, "category_id": 1, "bbox": [0, 0, 1, 1]},
                    *[
                        {"id": image_id, "image_id": image_id, "category_id": 1}
                        for image_id in (2, 3, 4, 5, 6)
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
    annotation = project.annotation_path_for_image(
        project.media_dir / "images/sample.png"
    )
    assert len(annotation.read_bytes().splitlines()) == 1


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
