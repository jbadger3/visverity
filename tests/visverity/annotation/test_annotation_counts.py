from collections import Counter

from visverity.annotation.types import (
    BBoxAnnotation,
    CaptionAnnotation,
    ImageClassAnnotation,
    KeypointsAnnotation,
    annotation_count_key,
)


def test_counts_keep_annotation_types_distinct_and_include_classless_captions() -> None:
    annotations = [
        BBoxAnnotation(id=1, class_id=1, bbox=(0, 0, 1, 1)),
        BBoxAnnotation(id=2, class_id=1, bbox=(0, 0, 1, 1)),
        KeypointsAnnotation(id=3, class_id=1, keypoints=()),
        ImageClassAnnotation(id=4, class_id=1),
        CaptionAnnotation(id=5, caption="a person"),
        CaptionAnnotation(id=6, caption="another caption"),
    ]

    assert Counter(map(annotation_count_key, annotations)) == {
        ("bbox", 1): 2,
        ("keypoints", 1): 1,
        ("image_class", 1): 1,
        ("caption", -1): 2,
    }
