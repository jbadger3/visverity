from __future__ import annotations

import colorcet
import pytest

from visverity.annotation.shared import annotation_identity
from visverity.annotation.shared import annotation_modalities
from visverity.annotation.shared import class_colors
from visverity.annotation.shared import class_helpers
from visverity.state.app_state import app_state

def test_identity_helpers_match_facade_behavior() -> None:
    payload_numeric = {"id": 42}
    payload_string = {"id": "  xyz  "}
    payload_bool = {"id": True}

    assert annotation_identity.annotation_visibility_key(payload_numeric, 7) == "id:42"
    assert annotation_identity.annotation_visibility_key(payload_string, 7) == "id:xyz"
    assert annotation_identity.annotation_visibility_key(payload_bool, 7) == "row:7"

    assert annotation_identity._annotation_id_value(payload_numeric, 7) == "42"
    assert annotation_identity._annotation_id_value(payload_string, 7) == "xyz"
    assert annotation_identity._annotation_id_value(payload_bool, 7) == "7"

    annotations = [{"id": "3"}, {"id": 9}, {"id": True}, {"id": "bad"}, "ignore"]
    assert annotation_identity.next_annotation_id(annotations) == 10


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

    assert annotation_modalities._annotation_type(poly_annotation) == "segmentation (poly)"
    assert annotation_modalities._annotation_display_modality(bbox_annotation) == "Bounding Box"
    assert annotation_modalities._annotation_is_visible_by_modalities(
        bbox_annotation,
        {"Bounding Box": False},
    ) is False


def test_class_color_helpers_match_facade_behavior() -> None:
    app_state.project.class_colors = {3: "#12AB34"}

    default_hex = class_colors.default_class_color(3).name().upper()
    normalized_hex = class_colors.normalize_class_color([255, 0, 0], 3)
    parsed_state_color = class_colors.class_color_from_state(app_state, 3)

    assert default_hex.startswith("#")
    assert normalized_hex == "#FF0000"
    assert parsed_state_color.name().upper() == "#12AB34"
    assert parsed_state_color.alpha() == 220


def test_class_helpers_behave_as_expected() -> None:
    assert class_helpers.class_id_value({"id": 5}) == 5
    assert class_helpers.class_id_value({"id": " 12 "}) == 12
    assert class_helpers.class_id_value({"id": True}) is None
    assert class_helpers.class_label({"name": " Person "}, 9) == "Person"
    assert class_helpers.class_label({}, 9) == "Class 9"


@pytest.mark.parametrize("palette_name", [
    "glasbey", "glasbey-cool", "glasbey-warm", "glasbey-dark", "glasbey-light",
])
def test_class_colors_use_exact_colorcet_palette(palette_name) -> None:
    expected = tuple(color.upper() for color in colorcet.palette[palette_name.replace("-", "_")])
    assert class_colors.palette_colors(palette_name) == expected
    assert len(expected) == 256
    for class_id, color_hex in enumerate(expected, start=1):
        color = class_colors.default_class_color(class_id, palette_name)
        assert color.name().upper() == color_hex
        assert color.alpha() == 220
    assert class_colors.normalize_class_color(None, 3, palette_name) == expected[2]
    assert class_colors.normalize_class_color("invalid", 3, palette_name) == expected[2]
    assert class_colors.normalize_class_color("#abcDEF", 3, palette_name) == "#ABCDEF"
    assert class_colors.normalize_class_color([12, 34, 56], 3, palette_name) == "#0C2238"


@pytest.mark.parametrize("class_id", [None, -1, 0, 1, 257])
def test_class_color_index_boundaries(class_id) -> None:
    assert class_colors.default_class_color(class_id).name().upper() == class_colors.palette_colors()[0]


def test_unknown_palette_is_rejected() -> None:
    with pytest.raises(ValueError, match="Unsupported color palette"):
        class_colors.palette_colors("unknown")
