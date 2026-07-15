from __future__ import annotations

from PySide6.QtCore import QItemSelectionModel, Qt
from PySide6.QtWidgets import QApplication

from visverity.ui.main_window.view_controllers.annotation_tableview_controller import (
    AnnotationTableViewController,
)


def _ensure_app() -> None:
    app = QApplication.instance()
    if app is None:
        QApplication([])


def test_clicking_unselected_row_keeps_it_selected() -> None:
    _ensure_app()

    controller = AnnotationTableViewController()
    controller.annotation_table_model.set_rows(
        [
            ("id:1", True, "1", "Cat", "bbox", ""),
            ("id:2", True, "2", "Dog", "segmentation", ""),
        ]
    )

    proxy_index = controller._proxy_model.index(0, 0)
    selection_model = controller.selectionModel()
    assert selection_model is not None

    controller._on_table_pressed(proxy_index)
    selection_model.select(
        proxy_index,
        QItemSelectionModel.SelectionFlag.ClearAndSelect
        | QItemSelectionModel.SelectionFlag.Rows,
    )
    controller._on_table_clicked(proxy_index)

    assert controller.selected_annotation_keys() == ["id:1"]


def test_space_visibility_toggle_does_not_clear_selection() -> None:
    _ensure_app()

    controller = AnnotationTableViewController()
    controller.annotation_table_model.set_rows(
        [
            ("id:1", True, "1", "Cat", "bbox", ""),
        ]
    )
    controller.apply_click_selection("id:1", Qt.KeyboardModifier.NoModifier)

    toggled = controller.toggle_selected_annotations_visibility()

    assert toggled is True
    assert controller.selected_annotation_keys() == ["id:1"]
