from __future__ import annotations

from PySide6.QtWidgets import QApplication, QComboBox, QMainWindow, QToolBar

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
