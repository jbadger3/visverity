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


def test_detached_banner_offers_return_to_origin_branch() -> None:
    from types import SimpleNamespace

    QApplication.instance() or QApplication([])
    controller = OxenController()
    controller._services = SimpleNamespace(oxen_manager=SimpleNamespace(detached_origin=lambda: "feat"))
    branches = [BranchRecord("main", "a" * 32, False), BranchRecord("feat", "b" * 32, False)]
    ui = controller.ui

    controller._update_detached_banner(True, "c" * 32, branches)

    assert not ui.detachedBanner.isHidden()
    assert ui.detachedLabel.text() == "HEAD detached at ccccccc"
    assert ui.returnToBranchButton.text() == "Return to feat"

    controller._services = SimpleNamespace(oxen_manager=SimpleNamespace(detached_origin=lambda: None))
    controller._update_detached_banner(True, "c" * 32, branches)
    assert ui.returnToBranchButton.text() == "Return to main"

    controller._update_detached_banner(False, None, branches)
    assert ui.detachedBanner.isHidden()


def test_return_button_checks_out_the_resolved_branch() -> None:
    from types import SimpleNamespace

    QApplication.instance() or QApplication([])
    controller = OxenController()
    controller._services = SimpleNamespace(oxen_manager=SimpleNamespace(detached_origin=lambda: "feat"))
    checked_out: list[str] = []
    controller._on_checkout_clicked = checked_out.append  # type: ignore[method-assign]
    branches = [BranchRecord("feat", "b" * 32, False)]

    controller._update_detached_banner(True, "c" * 32, branches)
    controller._on_return_to_branch_clicked()

    assert checked_out == ["feat"]


def test_return_button_is_disabled_when_no_branch_can_be_resolved() -> None:
    from types import SimpleNamespace

    QApplication.instance() or QApplication([])
    controller = OxenController()
    controller._services = SimpleNamespace(oxen_manager=SimpleNamespace(detached_origin=lambda: None))
    checked_out: list[str] = []
    controller._on_checkout_clicked = checked_out.append  # type: ignore[method-assign]

    controller._update_detached_banner(True, "c" * 32, [BranchRecord("dev", "b" * 32, False)])
    controller._on_return_to_branch_clicked()

    assert not controller.ui.returnToBranchButton.isEnabled()
    assert checked_out == []


def _delete_controller(monkeypatch, *, merged: bool, answer):
    from types import SimpleNamespace

    from PySide6.QtWidgets import QMessageBox

    QApplication.instance() or QApplication([])
    calls: dict[str, list] = {"deleted": [], "warnings": [], "questions": []}
    manager = SimpleNamespace(
        is_branch_merged=lambda name: merged,
        list_branches=lambda: [BranchRecord("main", "a" * 32, True), BranchRecord("feat", "b" * 32, False)],
        delete_branch=calls["deleted"].append,
    )
    controller = OxenController()
    controller._services = SimpleNamespace(oxen_manager=manager)
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: calls["warnings"].append(args[2]))
    monkeypatch.setattr(QMessageBox, "question", lambda *args: (calls["questions"].append(args[2]), answer)[1])
    return controller, calls


def test_deleting_an_unmerged_branch_explains_and_does_not_delete(monkeypatch) -> None:
    controller, calls = _delete_controller(monkeypatch, merged=False, answer=None)

    controller._on_delete_branch_requested("feat")

    assert calls["deleted"] == []
    assert calls["questions"] == []
    assert "not merged into 'main'" in calls["warnings"][0]


def test_deleting_a_merged_branch_requires_confirmation(monkeypatch) -> None:
    from PySide6.QtWidgets import QMessageBox

    controller, calls = _delete_controller(monkeypatch, merged=True, answer=QMessageBox.StandardButton.No)
    controller._on_delete_branch_requested("feat")
    assert calls["deleted"] == []

    controller, calls = _delete_controller(monkeypatch, merged=True, answer=QMessageBox.StandardButton.Yes)
    controller._on_delete_branch_requested("feat")
    assert calls["deleted"] == ["feat"]
    assert "fully merged into 'main'" in calls["questions"][0]


def test_merge_banner_follows_the_snapshot_and_abort_asks_first(monkeypatch) -> None:
    from types import SimpleNamespace

    from PySide6.QtWidgets import QMessageBox

    from visverity.oxen.oxen_manager import OxenStatusSnapshot

    QApplication.instance() or QApplication([])
    aborted: list[bool] = []
    controller = OxenController()
    controller._services = SimpleNamespace(oxen_manager=SimpleNamespace(abort_merge=lambda: aborted.append(True)))
    controller._refresh_history = lambda: None  # type: ignore[method-assign]
    changed: list[bool] = []
    controller.branchChanged.connect(lambda: changed.append(True))

    controller._on_snapshot_changed(OxenStatusSnapshot(merge_in_progress=True))
    assert not controller.ui.mergeBanner.isHidden()
    controller._on_snapshot_changed(OxenStatusSnapshot(merge_in_progress=False))
    assert controller.ui.mergeBanner.isHidden()

    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.StandardButton.No)
    controller._on_abort_merge_clicked()
    assert aborted == [] and changed == []

    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.StandardButton.Yes)
    controller._on_abort_merge_clicked()
    assert aborted == [True] and changed == [True]
