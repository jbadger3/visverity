from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import numpy as np
import orjson
import pytest
from pycocotools import mask as coco_mask

from visverity.annotation.codecs import (
    AnnotationCodecError,
    annotation_from_json,
    annotation_to_json,
)
from visverity.exporters.coco_annotations import annotation_to_coco
from visverity.exporters.coco import CocoExportWorker, Project
from visverity.importers.coco_annotations import annotation_from_coco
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
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    annotation = BBoxAnnotation(id=99, image_id=42, class_id=3, bbox=(1, 2, 4, 5))
    annotation_path = tmp_path / "annotations.jsonl"
    annotation_path.write_bytes(orjson.dumps(annotation_to_json(annotation)) + b"\n")
    media = SimpleNamespace(rel_path="image.png", width=12, height=10)
    index = SimpleNamespace(
        total_media=lambda: 1,
        query_media=lambda _query, limit, offset: [media] if offset == 0 else [],
        close=lambda: None,
    )
    project = SimpleNamespace(
        classes=[{"id": 3, "name": "object"}],
        path=tmp_path,
        name="test project",
        get_index=lambda: index,
        annotation_path_for_image=lambda _image_path: annotation_path,
    )
    monkeypatch.setattr(Project, "open", lambda _path: project)
    worker = CocoExportWorker(tmp_path, tmp_path, "export", "annotations", False)
    failures: list[str] = []
    worker.failed.connect(failures.append)

    worker.run()

    assert failures == []
    payload = orjson.loads((tmp_path / "export" / "annotations.json").read_bytes())
    assert payload["annotations"][0]["id"] == 1
    assert payload["annotations"][0]["image_id"] == 1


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
        ),
        PolygonAnnotation(
            id=3,
            class_id=5,
            segmentation=(((0.0, 0.0), (4.0, 0.0), (4.0, 3.0)),),
            bbox=(0.0, 0.0, 4.0, 3.0),
            area=6.0,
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
        ),
        CaptionAnnotation(id=5, image_id=10, caption="A labeled scene"),
        ImageClassAnnotation(id="image-label-6", image_id=10, class_id=6, score=0.97),
    ],
)
def test_native_json_annotation_round_trip(annotation) -> None:
    assert annotation_from_json(annotation_to_json(annotation)) == annotation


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
