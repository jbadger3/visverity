from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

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
from visverity.exporters.coco import CocoExportWorker
from visverity.importers.coco_annotations import annotation_from_coco
from visverity.projects.index_archive import recovery_dir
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
        list_classes=lambda: [SimpleNamespace(id=3, name="object", color=None)],
        summary_stats=lambda: SimpleNamespace(total_active_media=1),
        query_media=lambda _query, limit, offset: [media] if offset == 0 else [],
        close=lambda: None,
    )
    project = SimpleNamespace(
        classes=[{"id": 3, "name": "object"}],
        path=tmp_path / "project",
        name="test project",
        write_block_reason=None,
        get_index=lambda: index,
        annotation_path_for_image=lambda _image_path: annotation_path,
    )
    worker = CocoExportWorker(project, tmp_path, "export", "annotations", False)
    failures: list[str] = []
    worker.failed.connect(failures.append)

    worker.run()

    assert failures == []
    payload = orjson.loads((tmp_path / "export" / "annotations.json").read_bytes())
    assert payload["annotations"][0]["id"] == 1
    assert payload["annotations"][0]["image_id"] == 1


def test_coco_export_reports_linked_media_as_unsupported(tmp_path: Path) -> None:
    project = Project.create(tmp_path / "project")
    index = project.get_index()
    try:
        media_id = index.upsert_media(rel_path="train/dog.jpg")
        index._get_connection().execute(
            "UPDATE media SET is_linked = 1, import_id = ? WHERE id = ?",
            ("6e20f02f-553f-4efb-81b7-12bf36052ef8", media_id),
        )
    finally:
        index.close()
    worker = CocoExportWorker(project, tmp_path, "export", "annotations", False)
    failures: list[str] = []
    finished: list[object] = []
    worker.failed.connect(failures.append)
    worker.finished.connect(finished.append)

    worker.run()

    assert len(failures) == 1
    assert "Exporting linked media is not yet supported" in failures[0]
    assert "Partial output may already exist" in failures[0]
    assert finished == []
    assert not (tmp_path / "export" / "annotations.json").exists()


@pytest.mark.parametrize("failing_read", ["summary_stats", "list_classes"])
def test_coco_export_closes_index_when_initial_read_fails(
    tmp_path: Path, failing_read: str
) -> None:
    closed = []

    def fail() -> None:
        raise OSError("index read failed")

    index = SimpleNamespace(
        summary_stats=fail
        if failing_read == "summary_stats"
        else lambda: SimpleNamespace(total_active_media=0),
        list_classes=fail if failing_read == "list_classes" else lambda: [],
        close=lambda: closed.append(True),
    )
    project = SimpleNamespace(
        path=tmp_path / "project", write_block_reason=None, get_index=lambda: index
    )
    worker = CocoExportWorker(project, tmp_path, "dataset", "annotations", False)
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
    worker = CocoExportWorker(project, tmp_path, "export", "annotations", True)
    failures: list[str] = []
    progress: list[tuple[int, int]] = []
    worker.failed.connect(failures.append)
    worker.progress.connect(
        lambda current, total, _text: progress.append((current, total))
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
    worker = CocoExportWorker(project, tmp_path / "out", "dataset", "annotations", True)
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
    worker = CocoExportWorker(project, root, "dataset", "annotations", True)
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
