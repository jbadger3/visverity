from __future__ import annotations

from visverity.ui.main_window.toolbar_controller import ToolbarController
from visverity.services.settings import settings_defaults as defaults

TOOL_SIZE_MIN = ToolbarController.TOOL_SIZE_MIN
TOOL_SIZE_MAX = ToolbarController.TOOL_SIZE_MAX


class SettingKeys:
    debug_logging = "diagnostics/debug_logging"
    backend = "backend/engine"
    color_palette = "display/color_palette"
    show_class_names = "display/show_class_names"
    show_annotation_ids = "display/show_annotation_ids"
    show_mask_borders = "display/show_mask_borders"
    mask_border_width = "display/mask_border_width"
    marker_opacity = "display/marker_opacity"
    bbox_border_width = "display/bbox_border_width"
    window_width = "window/width"
    window_height = "window/height"
    window_state = "window/state"
    window_state_schema = "window/state_schema"
    dock_media_visible = "window/docks/media_visible"
    dock_classes_visible = "window/docks/classes_visible"
    dock_annotations_visible = "window/docks/annotations_visible"
    dock_sam_visible = "window/docks/sam_visible"
    oxen_graph_expanded = "oxen/graph_expanded"
    oxen_branches_expanded = "oxen/branches_expanded"
    oxen_history_column_widths = "oxen/history_column_widths"
    version_new_datasets_using_oxen = "oxen/version_new_datasets_using_oxen"
    brush_size = "tools/brush_size"
    eraser_size = "tools/eraser_size"
    sam_model = "tools/sam_model"
    sam_model_variant = "tools/sam_model_variant"
    sam_input_mode = "tools/sam_input_mode"
    sam_point_label = "tools/sam_point_label"
    sam_prompt = "tools/sam_prompt"
    accepted_app_license = "licenses/accepted_app"
    accepted_sam3_license = "licenses/accepted_sam3"


WINDOW_STATE_SCHEMA = defaults.WINDOW_STATE_SCHEMA
