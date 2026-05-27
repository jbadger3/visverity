from __future__ import annotations

from typing import TYPE_CHECKING, Any, Callable

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction, QActionGroup, QIcon
from PySide6.QtWidgets import (
    QButtonGroup,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QRadioButton,
    QSlider,
    QStyle,
    QToolBar,
    QToolButton,
    QVBoxLayout,
    QWidget,
    QWidgetAction,
)

from visverity.app_state import AppState

if TYPE_CHECKING:
    from visverity.services.ui_handles import UIHandles


def _ui_handles(window) -> UIHandles:
    from visverity.app_services import require_app_services

    return require_app_services(window).ui_handles


TOOL_SIZE_MIN = 1
TOOL_SIZE_MAX = 120


def _wire_tool_mode_actions(
    window: QMainWindow,
    app_state: AppState,
    *,
    annotation_view_type: type,
    refresh_annotation_visibility: Callable[[QMainWindow, AppState], None],
    on_sam_mode_selected: Callable[[], bool] | None = None,
    on_tool_mode_changed: Callable[[str], None] | None = None,
) -> None:
    mode_shortcuts: dict[str, str] = {
        "actionModeSelect": "V",
        "actionModePan": "H",
        "actionModeBBox": "R",
        "actionModePolygon": "P",
        "actionModePoint": "K",
        "actionModeBrush": "B",
        "actionModeEraser": "E",
        "actionModeSAM": "S",
    }

    mode_actions: list[tuple[str, str]] = [
        ("actionModePan", "pan_zoom"),
        ("actionModeSelect", "select"),
        ("actionModeBBox", "bbox"),
        ("actionModePoint", "point"),
        ("actionModePolygon", "polygon"),
        ("actionModeBrush", "brush"),
        ("actionModeEraser", "eraser"),
        ("actionModeSAM", "sam"),
    ]

    action_group = QActionGroup(window)
    action_group.setExclusive(True)
    _ui_handles(window).tool_mode_action_group = action_group

    def _apply_mode(mode_name: str) -> None:
        app_state.tool.current_tool_mode = mode_name
        annotation_view = window.findChild(annotation_view_type, "annotationView")
        if annotation_view is not None:
            annotation_view.set_tool_mode(mode_name)
        if on_tool_mode_changed is not None:
            on_tool_mode_changed(mode_name)
        refresh_annotation_visibility(window, app_state)

    selected_action: QAction | None = None

    def _handle_mode_triggered(action: QAction, mode_name: str, checked: bool) -> None:
        if not checked:
            return

        previous_action = action_group.checkedAction()
        if mode_name == "sam" and on_sam_mode_selected is not None and not on_sam_mode_selected():
            action.blockSignals(True)
            action.setChecked(False)
            action.blockSignals(False)
            if previous_action is not None and previous_action is not action:
                previous_action.blockSignals(True)
                previous_action.setChecked(True)
                previous_action.blockSignals(False)
            return

        _apply_mode(mode_name)

    for action_name, mode_name in mode_actions:
        action = window.findChild(QAction, action_name)
        if action is None:
            continue

        shortcut = mode_shortcuts.get(action_name)
        if shortcut is not None:
            action.setShortcut(shortcut)
        action.setShortcutContext(Qt.ShortcutContext.ApplicationShortcut)
        action.setCheckable(True)
        action_group.addAction(action)
        action.triggered.connect(
            lambda checked, a=action, m=mode_name: _handle_mode_triggered(a, m, checked)
        )
        if action.isChecked() and selected_action is None:
            selected_action = action

    if selected_action is None:
        default_action = window.findChild(QAction, "actionModePan")
        if default_action is not None:
            default_action.setChecked(True)
            selected_action = default_action

    app_state.tool.current_tool_mode = "pan_zoom"
    if selected_action is not None:
        mode_by_action_name = dict(mode_actions)
        _apply_mode(mode_by_action_name.get(
            selected_action.objectName(),
            "pan_zoom",
        ))


def _wire_eraser_size_selector(
    window: QMainWindow,
    app_state: AppState,
    *,
    annotation_view_type: type,
    save_setting: Callable[[str, Any], None],
    settings_eraser_size: str,
) -> None:
    toolbar = window.findChild(QToolBar, "toolBar")
    eraser_action = window.findChild(QAction, "actionModeEraser")
    annotation_view = window.findChild(annotation_view_type, "annotationView")
    if toolbar is None or eraser_action is None:
        return

    current_size = max(TOOL_SIZE_MIN, min(TOOL_SIZE_MAX, int(app_state.tool.eraser_size_px)))
    app_state.tool.eraser_size_px = current_size

    menu = QMenu(window)
    menu.setTitle("Eraser Size")

    row = QWidget(menu)
    row_layout = QVBoxLayout(row)
    row_layout.setContentsMargins(8, 6, 8, 6)
    row_layout.setSpacing(8)
    label = QLabel("Eraser Size", row)
    value_label = QLabel(row)
    slider = QSlider(Qt.Orientation.Horizontal, row)
    slider.setRange(TOOL_SIZE_MIN, TOOL_SIZE_MAX)
    slider.setSingleStep(1)
    slider.setPageStep(8)
    slider.setValue(current_size)
    row_layout.addWidget(label)
    row_layout.addWidget(value_label)
    row_layout.addWidget(slider)

    row_action = QWidgetAction(menu)
    row_action.setDefaultWidget(row)
    menu.addAction(row_action)

    def _apply_eraser_size(size: int) -> None:
        clamped = max(TOOL_SIZE_MIN, min(TOOL_SIZE_MAX, int(size)))
        app_state.tool.eraser_size_px = clamped
        value_label.setText(f"Diameter: {clamped}px")
        eraser_action.setToolTip(
            f"Eraser (E) - Diameter: {clamped}px"
        )
        eraser_action.setStatusTip(f"Eraser (E) - Diameter: {clamped}px")
        if annotation_view is not None:
            annotation_view.set_eraser_size(clamped)
        save_setting(settings_eraser_size, clamped)

    slider.valueChanged.connect(_apply_eraser_size)
    _apply_eraser_size(current_size)

    button = toolbar.widgetForAction(eraser_action)
    if isinstance(button, QToolButton):
        button.setMenu(menu)
        button.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)

    ui_handles = _ui_handles(window)
    ui_handles.eraser_size_menu = menu
    ui_handles.eraser_size_slider = slider


def _wire_brush_size_selector(
    window: QMainWindow,
    app_state: AppState,
    *,
    annotation_view_type: type,
    save_setting: Callable[[str, Any], None],
    settings_brush_size: str,
) -> None:
    toolbar = window.findChild(QToolBar, "toolBar")
    brush_action = window.findChild(QAction, "actionModeBrush")
    annotation_view = window.findChild(annotation_view_type, "annotationView")
    if toolbar is None or brush_action is None:
        return

    current_size = max(TOOL_SIZE_MIN, min(TOOL_SIZE_MAX, int(app_state.tool.brush_size_px)))
    app_state.tool.brush_size_px = current_size

    menu = QMenu(window)
    menu.setTitle("Brush Size")

    row = QWidget(menu)
    row_layout = QVBoxLayout(row)
    row_layout.setContentsMargins(8, 6, 8, 6)
    row_layout.setSpacing(8)
    label = QLabel("Brush Size", row)
    value_label = QLabel(row)
    slider = QSlider(Qt.Orientation.Horizontal, row)
    slider.setRange(TOOL_SIZE_MIN, TOOL_SIZE_MAX)
    slider.setSingleStep(1)
    slider.setPageStep(8)
    slider.setValue(current_size)
    row_layout.addWidget(label)
    row_layout.addWidget(value_label)
    row_layout.addWidget(slider)

    row_action = QWidgetAction(menu)
    row_action.setDefaultWidget(row)
    menu.addAction(row_action)

    def _apply_brush_size(size: int) -> None:
        clamped = max(TOOL_SIZE_MIN, min(TOOL_SIZE_MAX, int(size)))
        app_state.tool.brush_size_px = clamped
        value_label.setText(f"Diameter: {clamped}px")
        brush_action.setToolTip(
            f"Brush (B) - Diameter: {clamped}px"
        )
        brush_action.setStatusTip(f"Brush (B) - Diameter: {clamped}px")
        if annotation_view is not None:
            annotation_view.set_brush_size(clamped)
        save_setting(settings_brush_size, clamped)

    slider.valueChanged.connect(_apply_brush_size)
    _apply_brush_size(current_size)

    button = toolbar.widgetForAction(brush_action)
    if isinstance(button, QToolButton):
        button.setMenu(menu)
        button.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)

    ui_handles = _ui_handles(window)
    ui_handles.brush_size_menu = menu
    ui_handles.brush_size_slider = slider


def _wire_sam_controls(
    window: QMainWindow,
    app_state: AppState,
    *,
    annotation_view_type: type,
    save_setting: Callable[[str, Any], None],
    apply_sam_model: Callable[[str], bool],
    sam_model_options: tuple[str, ...],
    settings_sam_model: str,
    settings_sam_input_mode: str,
    settings_sam_point_label: str,
    settings_sam_prompt: str,
) -> None:
    toolbar = window.findChild(QToolBar, "toolBar")
    annotation_view = window.findChild(annotation_view_type, "annotationView")
    if toolbar is None:
        return

    model_label = QLabel("Model:")
    model_label.setObjectName("samModelLabel")

    model_combo = QComboBox()
    model_combo.setObjectName("samModelComboBox")
    model_combo.setMinimumWidth(160)

    point_button = QToolButton()
    point_button.setObjectName("samPointModeButton")
    point_button.setText("Point")
    point_button.setCheckable(True)
    point_button.setChecked(True)
    point_button.setToolTip("SAM point prompt mode")

    box_button = QToolButton()
    box_button.setObjectName("samBoxModeButton")
    box_button.setText("Box")
    box_button.setCheckable(True)
    box_button.setToolTip("SAM box prompt mode")

    point_label_widget = QWidget()
    point_label_widget.setObjectName("samPointLabelWidget")
    _plw_layout = QHBoxLayout(point_label_widget)
    _plw_layout.setContentsMargins(4, 0, 4, 0)
    _plw_layout.setSpacing(4)
    point_pos_radio = QRadioButton("Pos")
    point_pos_radio.setObjectName("samPointPosRadio")
    point_pos_radio.setChecked(True)
    point_neg_radio = QRadioButton("Neg")
    point_neg_radio.setObjectName("samPointNegRadio")
    _plw_layout.addWidget(point_pos_radio)
    _plw_layout.addWidget(point_neg_radio)

    prompt_edit = QLineEdit()
    prompt_edit.setObjectName("samPromptLineEdit")
    prompt_edit.setMinimumWidth(120)
    prompt_edit.setPlaceholderText("Text prompt (SAM 3)")

    toolbar.addSeparator()
    toolbar.addWidget(model_label)
    toolbar.addWidget(model_combo)
    toolbar.addSeparator()
    toolbar.addWidget(point_button)
    toolbar.addWidget(box_button)
    toolbar.addSeparator()
    toolbar.addWidget(point_label_widget)
    toolbar.addSeparator()
    toolbar.addWidget(prompt_edit)

    model_combo.blockSignals(True)
    model_combo.clear()
    model_combo.addItems(list(sam_model_options))
    current_model = app_state.sam.sam_model
    initial_model = current_model if current_model in sam_model_options else sam_model_options[0]
    app_state.sam.sam_model = initial_model
    model_combo.setCurrentText(app_state.sam.sam_model)
    model_combo.blockSignals(False)

    mode_group = QButtonGroup(window)
    mode_group.setExclusive(True)
    mode_group.addButton(point_button)
    mode_group.addButton(box_button)

    point_label_group = QButtonGroup(window)
    point_label_group.setExclusive(True)
    point_label_group.addButton(point_pos_radio)
    point_label_group.addButton(point_neg_radio)

    prompt_edit.setText(app_state.sam.sam_prompt)

    def _sync_prompt_enabled_state() -> None:
        is_sam3 = app_state.sam.sam_model.strip().lower() == "sam 3"
        prompt_edit.setEnabled(is_sam3)
        if is_sam3:
            prompt_edit.setStatusTip("Text prompt used for SAM 3 prompt mode")
        else:
            prompt_edit.setStatusTip("Prompt is available when SAM 3 is selected")

    def _apply_sam_model(model_name: str) -> None:
        selected_model = model_name.strip() or sam_model_options[0]
        previous_model = app_state.sam.sam_model
        if selected_model == previous_model:
            _sync_prompt_enabled_state()
            return

        if not apply_sam_model(selected_model):
            model_combo.blockSignals(True)
            model_combo.setCurrentText(previous_model)
            model_combo.blockSignals(False)
            _sync_prompt_enabled_state()
            return

        app_state.sam.sam_model = selected_model
        save_setting(settings_sam_model, selected_model)
        _sync_prompt_enabled_state()

    def _apply_sam_input_mode(mode_name: str) -> None:
        selected_mode = "box" if mode_name == "box" else "point"
        app_state.sam.sam_input_mode = selected_mode
        point_button.setChecked(selected_mode == "point")
        box_button.setChecked(selected_mode == "box")
        point_label_widget.setEnabled(selected_mode == "point")
        if annotation_view is not None:
            annotation_view.set_sam_input_mode(selected_mode)
        save_setting(settings_sam_input_mode, selected_mode)

    def _apply_sam_point_label(label_name: str) -> None:
        selected_label = "neg" if label_name == "neg" else "pos"
        app_state.sam.sam_point_label = selected_label
        point_pos_radio.setChecked(selected_label == "pos")
        point_neg_radio.setChecked(selected_label == "neg")
        if annotation_view is not None:
            annotation_view.set_sam_point_label(selected_label)
        save_setting(settings_sam_point_label, selected_label)

    def _apply_sam_prompt(prompt_text: str) -> None:
        app_state.sam.sam_prompt = prompt_text
        save_setting(settings_sam_prompt, prompt_text)

    def _on_point_button_clicked(checked: bool) -> None:
        if checked:
            _apply_sam_input_mode("point")

    def _on_box_button_clicked(checked: bool) -> None:
        if checked:
            _apply_sam_input_mode("box")

    def _on_point_pos_toggled(checked: bool) -> None:
        if checked:
            _apply_sam_point_label("pos")

    def _on_point_neg_toggled(checked: bool) -> None:
        if checked:
            _apply_sam_point_label("neg")

    model_combo.currentTextChanged.connect(_apply_sam_model)
    point_button.clicked.connect(_on_point_button_clicked)
    box_button.clicked.connect(_on_box_button_clicked)
    point_pos_radio.toggled.connect(_on_point_pos_toggled)
    point_neg_radio.toggled.connect(_on_point_neg_toggled)
    prompt_edit.textChanged.connect(_apply_sam_prompt)

    _apply_sam_input_mode(app_state.sam.sam_input_mode)
    _apply_sam_point_label(app_state.sam.sam_point_label)
    _sync_prompt_enabled_state()

    ui_handles = _ui_handles(window)
    ui_handles.sam_model_combo = model_combo
    ui_handles.sam_prompt_edit = prompt_edit
    ui_handles.sam_mode_group = mode_group
    ui_handles.sam_point_label_group = point_label_group
    ui_handles.sam_point_button = point_button
    ui_handles.sam_point_label_widget = point_label_widget
    ui_handles.sam_point_pos_radio = point_pos_radio
    ui_handles.sam_point_neg_radio = point_neg_radio
    ui_handles.sam_box_button = box_button


def _apply_toolbar_icons(window: QMainWindow) -> None:
    style = window.style()

    _SP = QStyle.StandardPixmap
    standard_icons: dict[str, QStyle.StandardPixmap] = {
        "actionNew": _SP.SP_FileIcon,
        "actionOpen": _SP.SP_DirOpenIcon,
    }
    for name, sp in standard_icons.items():
        action = window.findChild(QAction, name)
        if action is not None:
            action.setIcon(style.standardIcon(sp))

    bundled_icons: dict[str, str] = {
        "actionUndo": ":/icons/undo.svg",
        "actionRedo": ":/icons/redo.svg",
    }
    for name, path in bundled_icons.items():
        action = window.findChild(QAction, name)
        if action is not None:
            action.setIcon(QIcon(path))
