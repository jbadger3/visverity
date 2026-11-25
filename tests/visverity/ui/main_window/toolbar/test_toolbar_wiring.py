from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QGroupBox,
    QLabel,
    QLineEdit,
    QMainWindow,
    QRadioButton,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from visverity.sam.sam_manager import SAM_MODELS_BY_SELECTION
from visverity.state.app_state import AppState
from visverity.ui.main_window.sam_dock_controller import SamDockController
from visverity.ui.main_window.toolbar_controller import ToolbarController


def _pick_non_sam3_and_sam3_models() -> tuple[tuple[str, str], tuple[str, str]]:
    non_sam3_model: tuple[str, str] | None = None
    sam3_model: tuple[str, str] | None = None
    for selection, (model_spec, _variant_spec) in SAM_MODELS_BY_SELECTION.items():
        if model_spec.architecture_id == "sam3" and sam3_model is None:
            sam3_model = selection
        if model_spec.architecture_id != "sam3" and non_sam3_model is None:
            non_sam3_model = selection
        if non_sam3_model is not None and sam3_model is not None:
            break

    fallback_model = next(iter(SAM_MODELS_BY_SELECTION))
    resolved_non_sam3 = non_sam3_model or fallback_model
    resolved_sam3 = sam3_model or resolved_non_sam3
    return resolved_non_sam3, resolved_sam3


def _combo_index_for_selection(combo: QComboBox, selection: tuple[str, str]) -> int:
    return next(
        index
        for index in range(combo.count())
        if combo.itemData(index) == selection[0]
        and combo.itemData(index, SamDockController.MODEL_VARIANT_ROLE) == selection[1]
    )


def test_sam_model_dropdown_updates_state_and_emits_model_change() -> None:
    app_state = AppState()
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

    initial_model, alternate_model = _pick_non_sam3_and_sam3_models()
    app_state.sam.sam_model_id, app_state.sam.sam_variant_id = initial_model
    toolbar_controller = ToolbarController()
    toolbar_controller.bind_and_wire(app_state.tool)
    saved_models: list[str] = []
    app_state.sam.modelChanged.connect(saved_models.append)
    sam_dock_controller = SamDockController(window)
    sam_dock_controller.setWidget(group_box)

    sam_dock_controller.bind_and_wire(app_state.sam)
    assert model_combo.count() == 0
    window.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, sam_dock_controller)
    window.show()

    model_combo = window.findChild(QComboBox, "samModelComboBox")
    assert model_combo is not None
    assert model_combo.currentData() == initial_model[0]
    assert (
        model_combo.currentData(SamDockController.MODEL_VARIANT_ROLE)
        == initial_model[1]
    )

    model_combo.setItemText(model_combo.currentIndex(), "Renamed model label")
    assert model_combo.currentData() == initial_model[0]
    assert (app_state.sam.sam_model_id, app_state.sam.sam_variant_id) == initial_model
    assert saved_models == []

    model_combo.setCurrentIndex(
        _combo_index_for_selection(model_combo, alternate_model)
    )
    model_combo.activated.emit(model_combo.currentIndex())

    assert model_combo.currentData() == alternate_model[0]
    assert (
        model_combo.currentData(SamDockController.MODEL_VARIANT_ROLE)
        == alternate_model[1]
    )
    assert (app_state.sam.sam_model_id, app_state.sam.sam_variant_id) == alternate_model
    assert saved_models == [alternate_model[0]]


def test_sam3_prompt_field_enabled_for_sam3_display_name() -> None:
    app_state = AppState()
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

    _initial_model, sam3_model = _pick_non_sam3_and_sam3_models()
    app_state.sam.sam_model_id, app_state.sam.sam_variant_id = sam3_model
    toolbar_controller = ToolbarController()
    toolbar_controller.bind_and_wire(app_state.tool)
    sam_dock_controller = SamDockController(window)
    sam_dock_controller.setWidget(group_box)

    sam_dock_controller.bind_and_wire(app_state.sam)

    prompt_edit = window.findChild(QLineEdit, "samPromptLineEdit")
    assert prompt_edit is not None
    assert prompt_edit.isEnabled() is True


def test_sam_prompt_editing_finished_updates_state() -> None:
    app_state = AppState()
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

    _initial_model, sam3_model = _pick_non_sam3_and_sam3_models()
    app_state.sam.sam_model_id, app_state.sam.sam_variant_id = sam3_model
    toolbar_controller = ToolbarController()
    toolbar_controller.bind_and_wire(app_state.tool)
    sam_dock_controller = SamDockController(window)
    sam_dock_controller.setWidget(group_box)

    sam_dock_controller.bind_and_wire(app_state.sam)

    prompt_edit = window.findChild(QLineEdit, "samPromptLineEdit")
    assert prompt_edit is not None

    prompt_edit.setText("foreground tree")
    prompt_edit.editingFinished.emit()

    assert app_state.sam.sam_prompt == "foreground tree"


def test_sam_controls_wire_without_point_label_container_widget() -> None:
    app_state = AppState()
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

    toolbar_controller = ToolbarController()
    toolbar_controller.bind_and_wire(app_state.tool)
    initial_model, _sam3_model = _pick_non_sam3_and_sam3_models()
    app_state.sam.sam_model_id, app_state.sam.sam_variant_id = initial_model
    app_state.sam.sam_input_mode = "point"
    sam_dock_controller = SamDockController(window)
    sam_dock_controller.setWidget(group_box)

    sam_dock_controller.bind_and_wire(app_state.sam)
    window.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, sam_dock_controller)
    window.show()

    assert model_combo.count() == len(SAM_MODELS_BY_SELECTION) + 1
    assert point_button.isChecked() is True
    box_button.click()
    assert box_button.isChecked() is True
    assert point_button.isChecked() is False


def test_sam3_forces_box_mode_and_disables_point_mode_button() -> None:
    app_state = AppState()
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

    _initial_model, sam3_model = _pick_non_sam3_and_sam3_models()
    app_state.sam.sam_model_id, app_state.sam.sam_variant_id = sam3_model
    app_state.sam.sam_input_mode = "point"
    toolbar_controller = ToolbarController()
    toolbar_controller.bind_and_wire(app_state.tool)
    sam_dock_controller = SamDockController(window)
    sam_dock_controller.setWidget(group_box)

    sam_dock_controller.bind_and_wire(app_state.sam)

    assert app_state.sam.sam_input_mode == "box"
    assert point_button.isEnabled() is False


def test_switching_from_sam3_to_sam2_reenables_point_mode_button() -> None:
    app_state = AppState()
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

    non_sam3_model, sam3_model = _pick_non_sam3_and_sam3_models()
    app_state.sam.sam_model_id, app_state.sam.sam_variant_id = sam3_model
    app_state.sam.sam_input_mode = "box"
    toolbar_controller = ToolbarController()
    toolbar_controller.bind_and_wire(app_state.tool)
    sam_dock_controller = SamDockController(window)
    sam_dock_controller.setWidget(group_box)

    sam_dock_controller.bind_and_wire(app_state.sam)
    window.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, sam_dock_controller)
    window.show()

    assert point_button.isEnabled() is False

    model_combo.setCurrentIndex(_combo_index_for_selection(model_combo, non_sam3_model))
    model_combo.activated.emit(model_combo.currentIndex())

    assert point_button.isEnabled() is True
    point_button.click()
    assert app_state.sam.sam_input_mode == "point"
    assert box_button.isChecked() is False
    assert point_button.isChecked() is True
    assert point_label_widget.isEnabled() is True
