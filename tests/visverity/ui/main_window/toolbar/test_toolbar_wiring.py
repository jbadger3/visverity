from __future__ import annotations

from PySide6.QtWidgets import QApplication, QComboBox, QGroupBox, QLabel, QLineEdit, QMainWindow, QRadioButton, QToolButton, QVBoxLayout, QWidget

import visverity.ui.main_window.toolbar.toolbar_wiring as toolbar_module
from visverity.state.app_state import AppState
from visverity.ui.main_window.toolbar.toolbar_controller import ToolbarController


def test_sam_model_dropdown_rejection_rolls_back_and_does_not_emit_model_change() -> None:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])

    window = QMainWindow()
    group_box = QGroupBox(window)
    group_box.setObjectName("samGroupBox")
    layout = QVBoxLayout(group_box)
    model_label = QLabel(group_box)
    model_label.setObjectName("samModelLabel")
    model_combo = QComboBox(group_box)
    model_combo.setObjectName("samModelComboBox")
    point_button = QToolButton(group_box)
    point_button.setObjectName("samPointModeButton")
    box_button = QToolButton(group_box)
    box_button.setObjectName("samBoxModeButton")
    point_label_widget = QWidget(group_box)
    point_label_widget.setObjectName("samPointLabelWidget")
    point_pos = QRadioButton(point_label_widget)
    point_pos.setObjectName("samPointPosRadio")
    point_neg = QRadioButton(point_label_widget)
    point_neg.setObjectName("samPointNegRadio")
    prompt_edit = QLineEdit(group_box)
    prompt_edit.setObjectName("samPromptLineEdit")
    layout.addWidget(model_label)
    layout.addWidget(model_combo)
    layout.addWidget(point_button)
    layout.addWidget(box_button)
    layout.addWidget(point_label_widget)
    layout.addWidget(prompt_edit)
    window.setCentralWidget(group_box)

    app_state = AppState()
    app_state.sam.sam_model = "SAM 2"
    toolbar_controller = ToolbarController(app_state)
    saved_models: list[str] = []
    app_state.sam.modelChanged.connect(saved_models.append)

    toolbar_module._wire_sam_controls(
        window,
        app_state,
        toolbar_controller=toolbar_controller,
        on_sam_prompt_submitted=None,
        apply_sam_model=lambda _model_name: False,
        sam_model_options=("SAM 2", "SAM 3"),
    )

    model_combo = window.findChild(QComboBox, "samModelComboBox")
    assert model_combo is not None
    assert model_combo.currentText() == "SAM 2"

    model_combo.setCurrentText("SAM 3")

    assert model_combo.currentText() == "SAM 2"
    assert app_state.sam.sam_model == "SAM 2"
    assert saved_models == []


def test_sam3_prompt_field_enabled_for_sam3_display_name() -> None:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])

    window = QMainWindow()
    group_box = QGroupBox(window)
    group_box.setObjectName("samGroupBox")
    layout = QVBoxLayout(group_box)
    model_label = QLabel(group_box)
    model_label.setObjectName("samModelLabel")
    model_combo = QComboBox(group_box)
    model_combo.setObjectName("samModelComboBox")
    point_button = QToolButton(group_box)
    point_button.setObjectName("samPointModeButton")
    box_button = QToolButton(group_box)
    box_button.setObjectName("samBoxModeButton")
    point_label_widget = QWidget(group_box)
    point_label_widget.setObjectName("samPointLabelWidget")
    point_pos = QRadioButton(point_label_widget)
    point_pos.setObjectName("samPointPosRadio")
    point_neg = QRadioButton(point_label_widget)
    point_neg.setObjectName("samPointNegRadio")
    prompt_edit = QLineEdit(group_box)
    prompt_edit.setObjectName("samPromptLineEdit")
    layout.addWidget(model_label)
    layout.addWidget(model_combo)
    layout.addWidget(point_button)
    layout.addWidget(box_button)
    layout.addWidget(point_label_widget)
    layout.addWidget(prompt_edit)
    window.setCentralWidget(group_box)

    app_state = AppState()
    app_state.sam.sam_model = "SAM3.1 (3.7 GB)"
    toolbar_controller = ToolbarController(app_state)

    toolbar_module._wire_sam_controls(
        window,
        app_state,
        toolbar_controller=toolbar_controller,
        on_sam_prompt_submitted=None,
        apply_sam_model=lambda _model_name: True,
        sam_model_options=("SAM 2", "SAM3.1 (3.7 GB)"),
    )

    prompt_edit = window.findChild(QLineEdit, "samPromptLineEdit")
    assert prompt_edit is not None
    assert prompt_edit.isEnabled() is True


def test_sam_prompt_enter_updates_state_then_submits() -> None:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])

    window = QMainWindow()
    group_box = QGroupBox(window)
    group_box.setObjectName("samGroupBox")
    layout = QVBoxLayout(group_box)
    model_label = QLabel(group_box)
    model_label.setObjectName("samModelLabel")
    model_combo = QComboBox(group_box)
    model_combo.setObjectName("samModelComboBox")
    point_button = QToolButton(group_box)
    point_button.setObjectName("samPointModeButton")
    box_button = QToolButton(group_box)
    box_button.setObjectName("samBoxModeButton")
    point_label_widget = QWidget(group_box)
    point_label_widget.setObjectName("samPointLabelWidget")
    point_pos = QRadioButton(point_label_widget)
    point_pos.setObjectName("samPointPosRadio")
    point_neg = QRadioButton(point_label_widget)
    point_neg.setObjectName("samPointNegRadio")
    prompt_edit = QLineEdit(group_box)
    prompt_edit.setObjectName("samPromptLineEdit")
    layout.addWidget(model_label)
    layout.addWidget(model_combo)
    layout.addWidget(point_button)
    layout.addWidget(box_button)
    layout.addWidget(point_label_widget)
    layout.addWidget(prompt_edit)
    window.setCentralWidget(group_box)

    app_state = AppState()
    app_state.sam.sam_model = "SAM3.1 (3.7 GB)"
    toolbar_controller = ToolbarController(app_state)
    submitted_prompts: list[tuple[str, str]] = []

    toolbar_module._wire_sam_controls(
        window,
        app_state,
        toolbar_controller=toolbar_controller,
        on_sam_prompt_submitted=lambda prompt_text: submitted_prompts.append(
            (prompt_text, app_state.sam.sam_prompt)
        ),
        apply_sam_model=lambda _model_name: True,
        sam_model_options=("SAM 2", "SAM3.1 (3.7 GB)"),
    )

    prompt_edit = window.findChild(QLineEdit, "samPromptLineEdit")
    assert prompt_edit is not None

    prompt_edit.setText("foreground tree")
    prompt_edit.returnPressed.emit()

    assert app_state.sam.sam_prompt == "foreground tree"
    assert submitted_prompts == [("foreground tree", "foreground tree")]


def test_sam_controls_wire_without_point_label_container_widget() -> None:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])

    window = QMainWindow()
    group_box = QGroupBox(window)
    group_box.setObjectName("samGroupBox")
    layout = QVBoxLayout(group_box)
    model_label = QLabel(group_box)
    model_label.setObjectName("samModelLabel")
    model_combo = QComboBox(group_box)
    model_combo.setObjectName("samModelComboBox")
    point_button = QToolButton(group_box)
    point_button.setObjectName("samPointModeButton")
    box_button = QToolButton(group_box)
    box_button.setObjectName("samBoxModeButton")
    point_pos = QRadioButton(group_box)
    point_pos.setObjectName("samPointPosRadio")
    point_neg = QRadioButton(group_box)
    point_neg.setObjectName("samPointNegRadio")
    prompt_edit = QLineEdit(group_box)
    prompt_edit.setObjectName("samPromptLineEdit")
    layout.addWidget(model_label)
    layout.addWidget(model_combo)
    layout.addWidget(point_button)
    layout.addWidget(box_button)
    layout.addWidget(point_pos)
    layout.addWidget(point_neg)
    layout.addWidget(prompt_edit)
    window.setCentralWidget(group_box)

    app_state = AppState()
    toolbar_controller = ToolbarController(app_state)

    toolbar_module._wire_sam_controls(
        window,
        app_state,
        toolbar_controller=toolbar_controller,
        on_sam_prompt_submitted=None,
        apply_sam_model=lambda _model_name: True,
        sam_model_options=("SAM 2", "SAM 3"),
    )

    assert model_combo.count() == 2
    assert point_button.isChecked() is True
    box_button.click()
    assert box_button.isChecked() is True
    assert point_button.isChecked() is False


def test_sam3_forces_box_mode_and_disables_point_mode_button() -> None:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])

    window = QMainWindow()
    group_box = QGroupBox(window)
    group_box.setObjectName("samGroupBox")
    layout = QVBoxLayout(group_box)
    model_label = QLabel(group_box)
    model_label.setObjectName("samModelLabel")
    model_combo = QComboBox(group_box)
    model_combo.setObjectName("samModelComboBox")
    point_button = QToolButton(group_box)
    point_button.setObjectName("samPointModeButton")
    point_button.setCheckable(True)
    box_button = QToolButton(group_box)
    box_button.setObjectName("samBoxModeButton")
    box_button.setCheckable(True)
    point_label_widget = QWidget(group_box)
    point_label_widget.setObjectName("samPointLabelWidget")
    point_pos = QRadioButton(point_label_widget)
    point_pos.setObjectName("samPointPosRadio")
    point_neg = QRadioButton(point_label_widget)
    point_neg.setObjectName("samPointNegRadio")
    prompt_edit = QLineEdit(group_box)
    prompt_edit.setObjectName("samPromptLineEdit")
    layout.addWidget(model_label)
    layout.addWidget(model_combo)
    layout.addWidget(point_button)
    layout.addWidget(box_button)
    layout.addWidget(point_label_widget)
    layout.addWidget(prompt_edit)
    window.setCentralWidget(group_box)

    app_state = AppState()
    app_state.sam.sam_model = "SAM3.1 (3.7 GB)"
    app_state.sam.sam_input_mode = "point"
    toolbar_controller = ToolbarController(app_state.tool)

    toolbar_module._wire_sam_controls(
        window,
        app_state,
        toolbar_controller=toolbar_controller,
        on_sam_prompt_submitted=None,
        apply_sam_model=lambda _model_name: True,
        sam_model_options=("SAM 2", "SAM3.1 (3.7 GB)"),
    )

    assert app_state.sam.sam_input_mode == "box"
    assert point_button.isEnabled() is False


def test_switching_from_sam3_to_sam2_reenables_point_mode_button() -> None:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])

    window = QMainWindow()
    group_box = QGroupBox(window)
    group_box.setObjectName("samGroupBox")
    layout = QVBoxLayout(group_box)
    model_label = QLabel(group_box)
    model_label.setObjectName("samModelLabel")
    model_combo = QComboBox(group_box)
    model_combo.setObjectName("samModelComboBox")
    point_button = QToolButton(group_box)
    point_button.setObjectName("samPointModeButton")
    point_button.setCheckable(True)
    box_button = QToolButton(group_box)
    box_button.setObjectName("samBoxModeButton")
    box_button.setCheckable(True)
    point_label_widget = QWidget(group_box)
    point_label_widget.setObjectName("samPointLabelWidget")
    point_pos = QRadioButton(point_label_widget)
    point_pos.setObjectName("samPointPosRadio")
    point_neg = QRadioButton(point_label_widget)
    point_neg.setObjectName("samPointNegRadio")
    prompt_edit = QLineEdit(group_box)
    prompt_edit.setObjectName("samPromptLineEdit")
    layout.addWidget(model_label)
    layout.addWidget(model_combo)
    layout.addWidget(point_button)
    layout.addWidget(box_button)
    layout.addWidget(point_label_widget)
    layout.addWidget(prompt_edit)
    window.setCentralWidget(group_box)

    app_state = AppState()
    app_state.sam.sam_model = "SAM3.1 (3.7 GB)"
    app_state.sam.sam_input_mode = "box"
    toolbar_controller = ToolbarController(app_state.tool)

    toolbar_module._wire_sam_controls(
        window,
        app_state,
        toolbar_controller=toolbar_controller,
        on_sam_prompt_submitted=None,
        apply_sam_model=lambda _model_name: True,
        sam_model_options=("SAM2.1 Tiny (39 MB)", "SAM3.1 (3.7 GB)"),
    )

    assert point_button.isEnabled() is False

    model_combo.setCurrentText("SAM2.1 Tiny (39 MB)")

    assert point_button.isEnabled() is True
    point_button.click()
    assert app_state.sam.sam_input_mode == "point"
    assert box_button.isChecked() is False
    assert point_button.isChecked() is True
    assert point_label_widget.isEnabled() is True
