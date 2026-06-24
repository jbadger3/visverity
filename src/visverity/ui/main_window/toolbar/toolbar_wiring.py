from __future__ import annotations

from typing import Callable

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction, QActionGroup, QIcon
from PySide6.QtWidgets import (
    QComboBox,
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

from visverity.state.app_state import AppState
from visverity.sam.sam_manager import SAM_MODELS_BY_DISPLAY_NAME
from visverity.ui.main_window.toolbar.toolbar_controller import ToolbarController


def wire(
    window: QMainWindow,
    app_state: AppState,
    *,
    toolbar_controller: ToolbarController,
    on_sam_mode_selected: Callable[[], bool] | None,
    on_sam_prompt_submitted: Callable[[str], None] | None = None,
    apply_sam_model: Callable[[str], bool],
    sam_model_options: tuple[str, ...],
) -> None:
    _wire_tool_mode_actions(
        window,
        app_state,
        toolbar_controller=toolbar_controller,
        on_sam_mode_selected=on_sam_mode_selected,
    )
    _wire_brush_size_selector(
        window,
        app_state,
        toolbar_controller=toolbar_controller,
    )
    _wire_eraser_size_selector(
        window,
        app_state,
        toolbar_controller=toolbar_controller,
    )
    _wire_sam_dock_controls(
        window,
        app_state,
        toolbar_controller=toolbar_controller,
        on_sam_prompt_submitted=on_sam_prompt_submitted,
        apply_sam_model=apply_sam_model,
        sam_model_options=sam_model_options,
    )


def _wire_tool_mode_actions(
    window: QMainWindow,
    app_state: AppState,
    *,
    toolbar_controller: ToolbarController,
    on_sam_mode_selected: Callable[[], bool] | None = None,
) -> None:
    action_group = QActionGroup(window)
    action_group.setExclusive(True)
    selected_action_name: str | None = None

    for action_name, mode_name in toolbar_controller.mode_actions:
        action = window.findChild(QAction, action_name)
        if action is None:
            continue

        shortcut = toolbar_controller.mode_shortcuts.get(action_name)
        if shortcut is not None:
            action.setShortcut(shortcut)
        action.setShortcutContext(Qt.ShortcutContext.ApplicationShortcut)
        action.setCheckable(True)
        action_group.addAction(action)
        if selected_action_name is None and action.isChecked():
            selected_action_name = action_name
        action.triggered.connect(
            lambda checked, a=action, m=mode_name: toolbar_controller.on_mode_change_triggered(
                action_group=action_group,
                action=a,
                mode_name=m,
                checked=checked,
                on_sam_mode_selected=on_sam_mode_selected,
            )
        )

    if selected_action_name is None:
        default_action = window.findChild(QAction, "actionModePan")
        if default_action is not None:
            default_action.setChecked(True)
            selected_action_name = default_action.objectName()

    toolbar_controller.initialize_default_mode(
        selected_action_name=selected_action_name,
    )


def _wire_eraser_size_selector(
    window: QMainWindow,
    app_state: AppState,
    *,
    toolbar_controller: ToolbarController,
) -> None:
    toolbar = window.findChild(QToolBar, "toolBar")
    eraser_action = window.findChild(QAction, "actionModeEraser")
    if toolbar is None or eraser_action is None:
        return

    current_size = max(ToolbarController.TOOL_SIZE_MIN, min(ToolbarController.TOOL_SIZE_MAX, int(app_state.tool.eraser_size_px)))
    app_state.tool.eraser_size_px = current_size

    menu = QMenu(window)
    menu.setTitle("Eraser Size")

    row = QWidget(menu)
    row_layout = QVBoxLayout(row)
    row_layout.setContentsMargins(8, 6, 8, 6)
    row_layout.setSpacing(8)
    label = QLabel("Eraser Size", row)
    eraser_size_label = QLabel(row)
    slider = QSlider(Qt.Orientation.Horizontal, row)
    slider.setRange(ToolbarController.TOOL_SIZE_MIN, ToolbarController.TOOL_SIZE_MAX)
    slider.setSingleStep(1)
    slider.setPageStep(8)
    slider.setValue(current_size)
    row_layout.addWidget(label)
    row_layout.addWidget(eraser_size_label)
    row_layout.addWidget(slider)

    row_action = QWidgetAction(menu)
    row_action.setDefaultWidget(row)
    menu.addAction(row_action)

    slider.valueChanged.connect(
        lambda size: toolbar_controller.apply_eraser_size(
            eraser_action=eraser_action,
            eraser_size_label=eraser_size_label,
            size=size,
        )
    )
    toolbar_controller.apply_eraser_size(
        eraser_action=eraser_action,
        eraser_size_label=eraser_size_label,
        size=current_size,
    )

    button = toolbar.widgetForAction(eraser_action)
    if isinstance(button, QToolButton):
        button.setMenu(menu)
        button.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)

def _wire_brush_size_selector(
    window: QMainWindow,
    app_state: AppState,
    *,
    toolbar_controller: ToolbarController,
) -> None:
    toolbar = window.findChild(QToolBar, "toolBar")
    brush_action = window.findChild(QAction, "actionModeBrush")
    if toolbar is None or brush_action is None:
        return

    current_size = max(ToolbarController.TOOL_SIZE_MIN, min(ToolbarController.TOOL_SIZE_MAX, int(app_state.tool.brush_size_px)))
    app_state.tool.brush_size_px = current_size

    menu = QMenu(window)
    menu.setTitle("Brush Size")

    row = QWidget(menu)
    row_layout = QVBoxLayout(row)
    row_layout.setContentsMargins(8, 6, 8, 6)
    row_layout.setSpacing(8)
    label = QLabel("Brush Size", row)
    brush_size_label = QLabel(row)
    slider = QSlider(Qt.Orientation.Horizontal, row)
    slider.setRange(ToolbarController.TOOL_SIZE_MIN, ToolbarController.TOOL_SIZE_MAX)
    slider.setSingleStep(1)
    slider.setPageStep(8)
    slider.setValue(current_size)
    row_layout.addWidget(label)
    row_layout.addWidget(brush_size_label)
    row_layout.addWidget(slider)

    row_action = QWidgetAction(menu)
    row_action.setDefaultWidget(row)
    menu.addAction(row_action)

    slider.valueChanged.connect(
        lambda size: toolbar_controller.apply_brush_size(
            brush_action=brush_action,
            brush_size_label=brush_size_label,
            size=size,
        )
    )
    toolbar_controller.apply_brush_size(
        brush_action=brush_action,
        brush_size_label=brush_size_label,
        size=current_size,
    )

    button = toolbar.widgetForAction(brush_action)
    if isinstance(button, QToolButton):
        button.setMenu(menu)
        button.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)

def _wire_sam_dock_controls(
    window: QMainWindow,
    app_state: AppState,
    *,
    toolbar_controller: ToolbarController,
    on_sam_prompt_submitted: Callable[[str], None] | None = None,
    apply_sam_model: Callable[[str], bool],
    sam_model_options: tuple[str, ...],
) -> None:
    model_combo = window.findChild(QComboBox, "samModelComboBox")
    point_button = window.findChild(QToolButton, "samPointModeButton")
    box_button = window.findChild(QToolButton, "samBoxModeButton")
    point_pos_radio = window.findChild(QRadioButton, "samPointPosRadio")
    point_neg_radio = window.findChild(QRadioButton, "samPointNegRadio")
    point_label_widget = window.findChild(QWidget, "samPointLabelWidget")
    prompt_edit = window.findChild(QLineEdit, "samPromptLineEdit")

    if model_combo is None:
        return

    if point_button is not None:
        point_button.setCheckable(True)
    if box_button is not None:
        box_button.setCheckable(True)

    model_combo.blockSignals(True)
    model_combo.clear()
    model_combo.addItems(list(sam_model_options))
    current_model = app_state.sam.sam_model
    initial_model = current_model if current_model in sam_model_options else sam_model_options[0]
    app_state.sam.sam_model = initial_model
    model_combo.setCurrentText(app_state.sam.sam_model)
    model_combo.blockSignals(False)

    if prompt_edit is not None:
        prompt_edit.setText(app_state.sam.sam_prompt)

    def _is_sam3_model_selected() -> bool:
        model_spec = SAM_MODELS_BY_DISPLAY_NAME.get(app_state.sam.sam_model.strip())
        return model_spec is not None and model_spec.family == "sam3"

    def _enforce_sam3_input_mode_constraints() -> None:
        if _is_sam3_model_selected() and app_state.sam.sam_input_mode != "box":
            toolbar_controller.apply_sam_input_mode(
                app_state=app_state,
                mode_name="box",
            )

    def _sync_prompt_enabled_state() -> None:
        if prompt_edit is None:
            return
        is_sam3 = _is_sam3_model_selected()
        prompt_edit.setEnabled(is_sam3)
        if is_sam3:
            prompt_edit.setStatusTip("Text prompt used for SAM 3")
        else:
            prompt_edit.setStatusTip("Prompt is available when SAM 3 is selected")

    def _on_model_combo_changed(model_name: str) -> None:
        accepted = toolbar_controller.apply_sam_model(
            app_state=app_state,
            model_name=model_name,
            sam_model_options=sam_model_options,
            apply_sam_model=apply_sam_model,
        )
        if not accepted:
            model_combo.blockSignals(True)
            model_combo.setCurrentText(app_state.sam.sam_model)
            model_combo.blockSignals(False)
        _enforce_sam3_input_mode_constraints()
        _sync_input_mode_controls(app_state.sam.sam_input_mode)
        _sync_prompt_enabled_state()

    def _on_point_button_clicked(checked: bool) -> None:
        if checked:
            if _is_sam3_model_selected():
                toolbar_controller.apply_sam_input_mode(
                    app_state=app_state,
                    mode_name="box",
                )
                return
            toolbar_controller.apply_sam_input_mode(
                app_state=app_state,
                mode_name="point",
            )

    def _on_box_button_clicked(checked: bool) -> None:
        if checked:
            toolbar_controller.apply_sam_input_mode(
                app_state=app_state,
                mode_name="box",
            )

    def _on_point_pos_toggled(checked: bool) -> None:
        if checked:
            toolbar_controller.apply_sam_point_label(
                app_state=app_state,
                label_name="pos",
            )

    def _on_point_neg_toggled(checked: bool) -> None:
        if checked:
            toolbar_controller.apply_sam_point_label(
                app_state=app_state,
                label_name="neg",
            )

    def _sync_model_combo(model_name: str) -> None:
        model_combo.blockSignals(True)
        model_combo.setCurrentText(model_name)
        model_combo.blockSignals(False)
        _enforce_sam3_input_mode_constraints()
        _sync_input_mode_controls(app_state.sam.sam_input_mode)
        _sync_prompt_enabled_state()

    def _sync_input_mode_controls(mode_name: str) -> None:
        is_sam3 = _is_sam3_model_selected()
        if is_sam3 and mode_name != "box":
            toolbar_controller.apply_sam_input_mode(
                app_state=app_state,
                mode_name="box",
            )
            mode_name = "box"
        if point_button is not None:
            point_button.setEnabled(not is_sam3)
            point_button.setChecked(mode_name == "point")
        if box_button is not None:
            box_button.setChecked(mode_name == "box")
        if point_label_widget is not None:
            point_label_widget.setEnabled(mode_name == "point" or is_sam3)

    def _sync_point_label_controls(label_name: str) -> None:
        if point_pos_radio is not None:
            point_pos_radio.setChecked(label_name == "pos")
        if point_neg_radio is not None:
            point_neg_radio.setChecked(label_name == "neg")

    def _sync_prompt_text(prompt_text: str) -> None:
        if prompt_edit is None:
            return
        if prompt_edit.text() == prompt_text:
            return
        prompt_edit.blockSignals(True)
        prompt_edit.setText(prompt_text)
        prompt_edit.blockSignals(False)

    app_state.sam.modelChanged.connect(_sync_model_combo)
    app_state.sam.inputModeChanged.connect(_sync_input_mode_controls)
    app_state.sam.pointLabelChanged.connect(_sync_point_label_controls)
    app_state.sam.promptChanged.connect(_sync_prompt_text)

    model_combo.currentTextChanged.connect(_on_model_combo_changed)
    if point_button is not None:
        point_button.clicked.connect(_on_point_button_clicked)
    if box_button is not None:
        box_button.clicked.connect(_on_box_button_clicked)
    if point_pos_radio is not None:
        point_pos_radio.toggled.connect(_on_point_pos_toggled)
    if point_neg_radio is not None:
        point_neg_radio.toggled.connect(_on_point_neg_toggled)
    if prompt_edit is not None:
        prompt_edit.textChanged.connect(
            lambda prompt_text: toolbar_controller.apply_sam_prompt(
                app_state=app_state,
                prompt_text=prompt_text,
            )
        )
        if on_sam_prompt_submitted is not None:
            prompt_edit.returnPressed.connect(
                lambda: on_sam_prompt_submitted(prompt_edit.text())
            )

    _sync_model_combo(app_state.sam.sam_model)
    _sync_input_mode_controls(app_state.sam.sam_input_mode)
    _sync_point_label_controls(app_state.sam.sam_point_label)
    if prompt_edit is not None:
        _sync_prompt_text(app_state.sam.sam_prompt)
    _sync_prompt_enabled_state()


def _wire_sam_controls(
    window: QMainWindow,
    app_state: AppState,
    *,
    toolbar_controller: ToolbarController,
    on_sam_prompt_submitted: Callable[[str], None] | None = None,
    apply_sam_model: Callable[[str], bool],
    sam_model_options: tuple[str, ...],
) -> None:
    """Backward-compatible alias for tests that wire only SAM dock controls."""
    _wire_sam_dock_controls(
        window,
        app_state,
        toolbar_controller=toolbar_controller,
        on_sam_prompt_submitted=on_sam_prompt_submitted,
        apply_sam_model=apply_sam_model,
        sam_model_options=sam_model_options,
    )

def apply_toolbar_icons(window: QMainWindow) -> None:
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
