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
