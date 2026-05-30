from __future__ import annotations

import numpy as np

from visverity.annotation.shared import AnnotationInteractionContext


def test_annotation_interaction_context_composes_tool_contexts() -> None:
    context = AnnotationInteractionContext()

    assert context.shared.mode == "pan_zoom"
    assert context.bbox.drag_active is False
    assert context.polygon.draw_points == []
    assert context.brush.session_key is None
    assert context.eraser.drag_key is None
    assert context.sam.input_mode == "point"


def test_annotation_interaction_context_keeps_legacy_property_contract() -> None:
    context = AnnotationInteractionContext()
    brush_before = np.zeros((2, 2), dtype=np.uint8)
    brush_after = np.ones((2, 2), dtype=np.uint8)

    context.mode = "brush"
    context.suppress_select_release_once = True
    context.box_drag_active = True
    context.box_drag_start = object()
    context.box_drag_current = object()
    context.polygon_draw_points = [object()]
    context.polygon_hover_point = object()
    context.brush_drag_active = True
    context.brush_session_key = "a1"
    context.brush_session_before_mask = brush_before
    context.brush_session_mask = brush_after
    context.brush_session_dirty = True
    context.eraser_drag_active = True
    context.eraser_drag_key = "a2"
    context.eraser_last_scene_pos = object()
    context.eraser_before_mask = brush_before
    context.eraser_work_mask = brush_after

    assert context.shared.mode == "brush"
    assert context.shared.suppress_select_release_once is True
    assert context.bbox.drag_active is True
    assert context.polygon.draw_points != []
    assert context.brush.session_key == "a1"
    assert context.eraser.drag_key == "a2"


def test_annotation_interaction_context_reset_runtime_state_resets_tool_states() -> None:
    context = AnnotationInteractionContext()
    context.mode = "eraser"
    context.suppress_select_release_once = True
    context.box_drag_active = True
    context.polygon_draw_points = [object()]
    context.brush_session_key = "mask-key"
    context.brush_session_dirty = True
    context.eraser_drag_key = "eraser-key"
    context.sam.input_mode = "box"
    context.sam.point_label = "neg"

    context.reset_runtime_state()

    assert context.mode == "eraser"
    assert context.suppress_select_release_once is False
    assert context.box_drag_active is False
    assert context.polygon_draw_points == []
    assert context.brush_session_key is None
    assert context.brush_session_dirty is False
    assert context.eraser_drag_key is None
    assert context.sam.input_mode == "box"
    assert context.sam.point_label == "neg"
