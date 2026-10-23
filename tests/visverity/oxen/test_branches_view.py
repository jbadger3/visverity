from __future__ import annotations

from PySide6.QtWidgets import QApplication

from visverity.oxen.oxen_controller import OxenController
from visverity.oxen.oxen_manager import BranchRecord


def test_checkout_button_shows_only_for_selected_non_current_branch() -> None:
    app = QApplication.instance() or QApplication([])
    controller = OxenController()
    controller._populate_branches(
        [BranchRecord("main", "a" * 32, True), BranchRecord("feat", "b" * 32, False)]
    )
    tree = controller.ui.branchesTreeView
    model = tree.model()
    (button, _item), = controller._checkout_buttons

    assert (model.rowCount(), model.index(0, 0).data(), model.index(1, 1).data()) == (2, "main", "bbbbbbb")
    assert button.isHidden()

    tree.selectionModel().select(model.index(1, 0), tree.selectionModel().SelectionFlag.ClearAndSelect | tree.selectionModel().SelectionFlag.Rows)
    assert not button.isHidden()

    tree.selectionModel().clearSelection()
    assert button.isHidden()
    assert app is not None


def test_graph_and_branches_start_collapsed_and_toggle() -> None:
    QApplication.instance() or QApplication([])
    controller = OxenController()
    ui = controller.ui

    assert ui.historyTreeView.isHidden() and ui.branchesTreeView.isHidden()
    assert ui.historyContainer.maximumHeight() < 100

    ui.historyToggleToolButton.setChecked(True)
    assert not ui.historyTreeView.isHidden()
    assert ui.historyContainer.maximumHeight() > 1000

    ui.historyToggleToolButton.setChecked(False)
    assert ui.historyTreeView.isHidden()
