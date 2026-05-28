from __future__ import annotations

from typing import Callable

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
from visverity.services.annotation_sync import AnnotationSyncService
from visverity.ui.main_window.toolbar.toollbar_controller import ToolbarController


def wire(
    window: QMainWindow,
    app_state: AppState,
    *,
    toolbar_controller: ToolbarController,
    annotation_sync: AnnotationSyncService,
    on_sam_mode_selected: Callable[[], bool] | None,
    apply_sam_model: Callable[[str], bool],
    sam_model_options: tuple[str, ...],
) -> None:
    _wire_tool_mode_actions(
        window,
        app_state,
        toolbar_controller=toolbar_controller,
        annotation_sync=annotation_sync,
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
    _wire_sam_controls(
        window,
        app_state,
        toolbar_controller=toolbar_controller,
        apply_sam_model=apply_sam_model,
        sam_model_options=sam_model_options,
    )


def _wire_tool_mode_actions(
    window: QMainWindow,
    app_state: AppState,
    *,
    toolbar_controller: ToolbarController,
    annotation_sync: AnnotationSyncService,
    on_sam_mode_selected: Callable[[], bool] | None = None,
) -> None:
    action_group = QActionGroup(window)
    action_group.setExclusive(True)

    toolbar_controller.toolModeChanged.connect(
        lambda mode_name: toolbar_controller.apply_tool_mode(
            window=window,
            app_state=app_state,
            annotation_sync=annotation_sync,
            mode_name=mode_name,
        )
    )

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
        action.triggered.connect(
            lambda checked, a=action, m=mode_name: toolbar_controller.on_mode_change_triggered(
                action_group=action_group,
                action=a,
                mode_name=m,
                checked=checked,
                on_sam_mode_selected=on_sam_mode_selected,
            )
        )

    toolbar_controller.initialize_default_mode(window=window, app_state=app_state)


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
    value_label = QLabel(row)
    slider = QSlider(Qt.Orientation.Horizontal, row)
    slider.setRange(ToolbarController.TOOL_SIZE_MIN, ToolbarController.TOOL_SIZE_MAX)
    slider.setSingleStep(1)
    slider.setPageStep(8)
    slider.setValue(current_size)
    row_layout.addWidget(label)
    row_layout.addWidget(value_label)
    row_layout.addWidget(slider)

    row_action = QWidgetAction(menu)
    row_action.setDefaultWidget(row)
    menu.addAction(row_action)

    slider.valueChanged.connect(
        lambda size: toolbar_controller.apply_eraser_size(
            window=window,
            app_state=app_state,
            eraser_action=eraser_action,
            value_label=value_label,
            size=size,
        )
    )
    toolbar_controller.apply_eraser_size(
        window=window,
        app_state=app_state,
        eraser_action=eraser_action,
        value_label=value_label,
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
    value_label = QLabel(row)
    slider = QSlider(Qt.Orientation.Horizontal, row)
    slider.setRange(ToolbarController.TOOL_SIZE_MIN, ToolbarController.TOOL_SIZE_MAX)
    slider.setSingleStep(1)
    slider.setPageStep(8)
    slider.setValue(current_size)
    row_layout.addWidget(label)
    row_layout.addWidget(value_label)
    row_layout.addWidget(slider)

    row_action = QWidgetAction(menu)
    row_action.setDefaultWidget(row)
    menu.addAction(row_action)

    slider.valueChanged.connect(
        lambda size: toolbar_controller.apply_brush_size(
            window=window,
            app_state=app_state,
            brush_action=brush_action,
            value_label=value_label,
            size=size,
        )
    )
    toolbar_controller.apply_brush_size(
        window=window,
        app_state=app_state,
        brush_action=brush_action,
        value_label=value_label,
        size=current_size,
    )

    button = toolbar.widgetForAction(brush_action)
    if isinstance(button, QToolButton):
        button.setMenu(menu)
        button.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)

def _wire_sam_controls(
    window: QMainWindow,
    app_state: AppState,
    *,
    toolbar_controller: ToolbarController,
    apply_sam_model: Callable[[str], bool],
    sam_model_options: tuple[str, ...],
) -> None:
    toolbar = window.findChild(QToolBar, "toolBar")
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
    prompt_edit.setPlaceholderText("Prompt (SAM 3)")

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
        _sync_prompt_enabled_state()

    def _on_point_button_clicked(checked: bool) -> None:
        if checked:
            toolbar_controller.apply_sam_input_mode(
                window=window,
                app_state=app_state,
                mode_name="point",
            )

    def _on_box_button_clicked(checked: bool) -> None:
        if checked:
            toolbar_controller.apply_sam_input_mode(
                window=window,
                app_state=app_state,
                mode_name="box",
            )

    def _on_point_pos_toggled(checked: bool) -> None:
        if checked:
            toolbar_controller.apply_sam_point_label(
                window=window,
                app_state=app_state,
                label_name="pos",
            )

    def _on_point_neg_toggled(checked: bool) -> None:
        if checked:
            toolbar_controller.apply_sam_point_label(
                window=window,
                app_state=app_state,
                label_name="neg",
            )

    def _sync_model_combo(model_name: str) -> None:
        model_combo.blockSignals(True)
        model_combo.setCurrentText(model_name)
        model_combo.blockSignals(False)
        _sync_prompt_enabled_state()

    def _sync_input_mode_controls(mode_name: str) -> None:
        point_button.setChecked(mode_name == "point")
        box_button.setChecked(mode_name == "box")
        point_label_widget.setEnabled(mode_name == "point")

    def _sync_point_label_controls(label_name: str) -> None:
        point_pos_radio.setChecked(label_name == "pos")
        point_neg_radio.setChecked(label_name == "neg")

    def _sync_prompt_text(prompt_text: str) -> None:
        if prompt_edit.text() == prompt_text:
            return
        prompt_edit.blockSignals(True)
        prompt_edit.setText(prompt_text)
        prompt_edit.blockSignals(False)

    toolbar_controller.samModelChanged.connect(
        _sync_model_combo
    )
    toolbar_controller.samInputModeChanged.connect(
        _sync_input_mode_controls
    )
    toolbar_controller.samPointLabelChanged.connect(
        _sync_point_label_controls
    )
    toolbar_controller.samPromptChanged.connect(
        _sync_prompt_text
    )

    model_combo.currentTextChanged.connect(_on_model_combo_changed)
    point_button.clicked.connect(_on_point_button_clicked)
    box_button.clicked.connect(_on_box_button_clicked)
    point_pos_radio.toggled.connect(_on_point_pos_toggled)
    point_neg_radio.toggled.connect(_on_point_neg_toggled)
    prompt_edit.textChanged.connect(
        lambda prompt_text: toolbar_controller.apply_sam_prompt(
            app_state=app_state,
            prompt_text=prompt_text,
        )
    )

    toolbar_controller.apply_sam_input_mode(
        window=window,
        app_state=app_state,
        mode_name=app_state.sam.sam_input_mode,
    )
    toolbar_controller.apply_sam_point_label(
        window=window,
        app_state=app_state,
        label_name=app_state.sam.sam_point_label,
    )
    _sync_prompt_enabled_state()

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
