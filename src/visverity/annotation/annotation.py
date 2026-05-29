from __future__ import annotations

from typing import Any

from visverity.annotation.shared.annotation_identity import (
    _annotation_id_value,
    annotation_visibility_key,
    next_annotation_id,
)
from visverity.annotation.shared.annotation_modalities import (
    _annotation_display_modality,
    _annotation_is_visible_by_modalities,
    _annotation_type,
    annotation_primary_modality,
    get_annotation_modalities,
)
from visverity.annotation.shared.category_colors import (
    category_color_from_state,
    default_category_color,
    normalize_category_color,
)
from visverity.annotation.shared.category_helpers import (
    category_id_value,
    category_label,
)
from visverity.annotation.annotation_cache_service import (
    ensure_annotation_render_cache,
    rebuild_annotation_render_cache,
    update_cached_annotation_entry,
)
from visverity.annotation.shared.transform_utils import (
    annotation_bbox,
    annotation_category_id,
    annotation_keypoints_anchor,
    annotation_mask_pixel_anchor,
    annotation_segmentation_center,
    annotation_segmentation_cropped_mask,
    annotation_segmentation_mask_anchor,
    annotation_segmentation_mask_array,
    annotation_segmentation_polygons,
    build_annotation_render_entry,
    mask_array_to_coco_rle,
)
# Backward-compatible aliases for legacy/private helper names used by the facade.
_annotation_category_id = annotation_category_id
_annotation_bbox = annotation_bbox
_annotation_segmentation_center = annotation_segmentation_center
_annotation_segmentation_polygons = annotation_segmentation_polygons
_annotation_segmentation_mask_anchor = annotation_segmentation_mask_anchor
_annotation_segmentation_mask_array = annotation_segmentation_mask_array
_annotation_segmentation_cropped_mask = annotation_segmentation_cropped_mask
_annotation_mask_pixel_anchor = annotation_mask_pixel_anchor
_build_annotation_render_entry = build_annotation_render_entry
_annotation_keypoints_anchor = annotation_keypoints_anchor


