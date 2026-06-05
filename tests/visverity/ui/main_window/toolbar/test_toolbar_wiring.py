from __future__ import annotations

from PySide6.QtWidgets import QApplication, QComboBox, QLineEdit, QMainWindow, QToolBar

import visverity.ui.main_window.toolbar.toolbar_wiring as toolbar_module
from visverity.state.app_state import AppState
from visverity.ui.main_window.toolbar.toolbar_controller import ToolbarController


def test_sam_model_dropdown_rejection_rolls_back_and_does_not_emit_model_change() -> None:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])

    window = QMainWindow()
    toolbar = QToolBar(window)
    toolbar.setObjectName("toolBar")
    window.addToolBar(toolbar)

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
    toolbar = QToolBar(window)
    toolbar.setObjectName("toolBar")
    window.addToolBar(toolbar)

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
    toolbar = QToolBar(window)
    toolbar.setObjectName("toolBar")
    window.addToolBar(toolbar)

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
