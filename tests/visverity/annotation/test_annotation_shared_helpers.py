from __future__ import annotations

from visverity.annotation import annotation as annotation_facade
from visverity.annotation.shared import annotation_identity
from visverity.annotation.shared import annotation_modalities
from visverity.annotation.shared import category_colors
from visverity.app_state import AppState


def test_identity_helpers_match_facade_behavior() -> None:
    payload_numeric = {"id": 42}
    payload_string = {"id": "  xyz  "}
    payload_bool = {"id": True}

    assert annotation_identity.annotation_visibility_key(payload_numeric, 7) == "id:42"
    assert annotation_identity.annotation_visibility_key(payload_string, 7) == "id:xyz"
    assert annotation_identity.annotation_visibility_key(payload_bool, 7) == "row:7"
    assert annotation_identity.annotation_visibility_key(payload_numeric, 7) == (
        annotation_facade.annotation_visibility_key(payload_numeric, 7)
    )

    assert annotation_identity._annotation_id_value(payload_numeric, 7) == "42"
    assert annotation_identity._annotation_id_value(payload_string, 7) == "xyz"
    assert annotation_identity._annotation_id_value(payload_bool, 7) == "7"
    assert annotation_identity._annotation_id_value(payload_numeric, 7) == (
        annotation_facade._annotation_id_value(payload_numeric, 7)
    )

    annotations = [{"id": "3"}, {"id": 9}, {"id": True}, {"id": "bad"}, "ignore"]
    assert annotation_identity.next_annotation_id(annotations) == 10
    assert annotation_identity.next_annotation_id(annotations) == annotation_facade.next_annotation_id(annotations)


def test_modality_helpers_match_facade_behavior() -> None:
    mask_annotation = {"segmentation": {"size": [10, 10], "counts": "abc"}}
    poly_annotation = {"segmentation": [[0, 0, 10, 0, 10, 10]]}
    keypoints_annotation = {"keypoints": [1, 2, 2]}
    bbox_annotation = {"bbox": [0, 0, 10, 10]}
    caption_annotation = {"caption": "hello"}
    crowd_annotation = {"iscrowd": 1}

    assert annotation_modalities.annotation_primary_modality(mask_annotation) == "Segmentation (mask)"
    assert annotation_modalities.annotation_primary_modality(poly_annotation) == "Segmentation (polygon)"
    assert annotation_modalities.annotation_primary_modality(keypoints_annotation) == "Keypoints"
    assert annotation_modalities.annotation_primary_modality(bbox_annotation) == "Bounding Box"
    assert annotation_modalities.annotation_primary_modality(caption_annotation) == "Caption"
    assert annotation_modalities.annotation_primary_modality(crowd_annotation) == "Crowd Mask"

    assert annotation_modalities.get_annotation_modalities(mask_annotation) == ["Segmentation (mask)"]
    assert annotation_modalities.get_annotation_modalities({}) == []
    assert annotation_modalities.get_annotation_modalities(mask_annotation) == (
        annotation_facade.get_annotation_modalities(mask_annotation)
    )

    assert annotation_modalities._annotation_type(poly_annotation) == "segmentation (poly)"
    assert annotation_modalities._annotation_display_modality(bbox_annotation) == "Bounding Box"
    assert annotation_modalities._annotation_is_visible_by_modalities(
        bbox_annotation,
        {"Bounding Box": False},
    ) is False

    assert annotation_modalities._annotation_type(poly_annotation) == annotation_facade._annotation_type(poly_annotation)
    assert annotation_modalities._annotation_display_modality(bbox_annotation) == (
        annotation_facade._annotation_display_modality(bbox_annotation)
    )
    assert annotation_modalities._annotation_is_visible_by_modalities(
        bbox_annotation,
        {"Bounding Box": False},
    ) == annotation_facade._annotation_is_visible_by_modalities(
        bbox_annotation,
        {"Bounding Box": False},
    )


def test_category_color_helpers_match_facade_behavior() -> None:
    app_state = AppState()
    app_state.project.category_colors = {3: "#12AB34"}

    default_hex = category_colors.default_category_color(3).name().upper()
    normalized_hex = category_colors.normalize_category_color([255, 0, 0], 3)
    parsed_state_color = category_colors.category_color_from_state(app_state, 3)

    assert default_hex.startswith("#")
    assert normalized_hex == "#FF0000"
    assert parsed_state_color.name().upper() == "#12AB34"
    assert parsed_state_color.alpha() == 220

    assert category_colors.default_category_color(3).name().upper() == (
        annotation_facade.default_category_color(3).name().upper()
    )
    assert category_colors.normalize_category_color("  #00ff00 ", 3) == (
        annotation_facade.normalize_category_color("  #00ff00 ", 3)
    )
    assert category_colors.category_color_from_state(app_state, 3).name().upper() == (
        annotation_facade.category_color_from_state(app_state, 3).name().upper()
    )
