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


def _status_controller():
    from types import SimpleNamespace

    from PySide6.QtWidgets import QToolButton

    QApplication.instance() or QApplication([])
    calls: list[tuple] = []
    manager = SimpleNamespace(
        stage=lambda paths: calls.append(("stage", list(paths))),
        unstage=lambda paths: calls.append(("unstage", list(paths))),
        stage_all=lambda: calls.append(("stage_all",)),
        unstage_all=lambda: calls.append(("unstage_all",)),
    )
    controller = OxenController()
    controller._services = SimpleNamespace(oxen_manager=manager)
    controller._refresh_history = lambda: None  # type: ignore[method-assign]
    return controller, calls, QToolButton


def _buttons_by_tooltip(tree, index, button_class) -> dict:
    widget = tree.indexWidget(index)
    return {button.toolTip(): button for button in widget.findChildren(button_class)} if widget else {}


def test_status_tree_has_staged_and_unstaged_sections_with_stage_buttons() -> None:
    from visverity.oxen.oxen_manager import OxenStatusSnapshot

    controller, calls, button_class = _status_controller()
    snapshot = OxenStatusSnapshot(
        staged=(("media/a.png", "M"),),
        unstaged=(("annotations/b.png.jsonl", "M"), ("notes.txt", "U")),
    )

    controller._on_snapshot_changed(snapshot)
    tree = controller.ui.statusTreeView
    model = tree.model()

    assert [model.index(row, 0).data() for row in range(model.rowCount())] == ["Staged Changes (1)", "Changes (2)"]
    staged_header = model.index(0, 1)
    changes_header = model.index(1, 1)
    assert set(_buttons_by_tooltip(tree, staged_header, button_class)) == {"Unstage All Changes"}
    assert set(_buttons_by_tooltip(tree, changes_header, button_class)) == {"Stage All Changes", "Discard All Changes"}

    staged_group = model.index(0, 0, model.index(0, 0))
    staged_file_buttons = _buttons_by_tooltip(tree, model.index(0, 1, staged_group), button_class)
    assert set(staged_file_buttons) == {"Unstage Changes"}

    annotations_group = model.index(0, 0, model.index(1, 0))
    annotation_buttons = _buttons_by_tooltip(tree, model.index(0, 1, annotations_group), button_class)
    assert set(annotation_buttons) == {"Discard Changes", "Stage Changes"}
    other_group = model.index(1, 0, model.index(1, 0))
    other_buttons = _buttons_by_tooltip(tree, model.index(0, 1, other_group), button_class)
    assert set(other_buttons) == {"Stage Changes"}  # no discard for files outside media and annotations


def test_stage_buttons_call_the_manager() -> None:
    from visverity.oxen.oxen_manager import OxenStatusSnapshot

    controller, calls, button_class = _status_controller()
    controller._on_snapshot_changed(
        OxenStatusSnapshot(staged=(("media/a.png", "M"),), unstaged=(("notes.txt", "U"),))
    )
    tree = controller.ui.statusTreeView
    model = tree.model()

    _buttons_by_tooltip(tree, model.index(1, 1), button_class)["Stage All Changes"].click()
    _buttons_by_tooltip(tree, model.index(0, 1), button_class)["Unstage All Changes"].click()
    other_group = model.index(0, 0, model.index(1, 0))
    _buttons_by_tooltip(tree, model.index(0, 1, other_group), button_class)["Stage Changes"].click()
    media_group = model.index(0, 0, model.index(0, 0))
    _buttons_by_tooltip(tree, model.index(0, 1, media_group), button_class)["Unstage Changes"].click()
    QApplication.processEvents()

    assert calls == [("stage_all",), ("unstage_all",), ("stage", ["notes.txt"]), ("unstage", ["media/a.png"])]


def test_commit_button_needs_staged_changes_and_a_message() -> None:
    from visverity.oxen.oxen_manager import OxenStatusSnapshot

    controller, _calls, _button_class = _status_controller()
    button = controller.ui.commitPushButton

    assert not button.isEnabled()

    controller._on_snapshot_changed(OxenStatusSnapshot(staged=(("media/a.png", "M"),)))
    assert not button.isEnabled()  # no message yet

    controller.ui.messageLineEdit.setText("msg")
    assert button.isEnabled()

    controller._on_snapshot_changed(OxenStatusSnapshot(unstaged=(("media/a.png", "M"),)))
    assert not button.isEnabled()  # nothing staged

    controller._on_snapshot_changed(OxenStatusSnapshot(staged=(("media/a.png", "M"),), merge_in_progress=True))
    assert not button.isEnabled()

    controller._on_snapshot_changed(OxenStatusSnapshot(staged=(("media/a.png", "M"),)))
    controller._set_commit_in_flight(True)
    assert not button.isEnabled()


def _monitor_controller(monkeypatch, *, visible: bool, project=object()):
    from types import SimpleNamespace

    QApplication.instance() or QApplication([])
    controller = OxenController()
    controller._app_state = SimpleNamespace(project=SimpleNamespace(current_project=project))
    refreshes: list[bool] = []
    controller._refresh_snapshot = lambda: refreshes.append(True)  # type: ignore[method-assign]
    monkeypatch.setattr(controller, "isVisible", lambda: visible)
    return controller, refreshes


def test_working_tree_change_refreshes_a_visible_tab(monkeypatch) -> None:
    controller, refreshes = _monitor_controller(monkeypatch, visible=True)

    controller._on_working_tree_changed()

    assert refreshes == [True]


def test_working_tree_change_only_marks_a_hidden_tab_stale(monkeypatch) -> None:
    controller, refreshes = _monitor_controller(monkeypatch, visible=False)

    controller._on_working_tree_changed()

    assert refreshes == []
    assert controller._stale


def test_working_tree_change_waits_for_a_running_commit(monkeypatch) -> None:
    controller, refreshes = _monitor_controller(monkeypatch, visible=True)
    controller._commit_in_flight = True

    controller._on_working_tree_changed()

    assert refreshes == []
    assert controller._stale


def test_working_tree_change_without_a_project_does_nothing(monkeypatch) -> None:
    controller, refreshes = _monitor_controller(monkeypatch, visible=True, project=None)

    controller._on_working_tree_changed()

    assert refreshes == []
    assert not controller._stale


def test_refresh_button_exists_in_the_top_row_next_to_the_message_box() -> None:
    QApplication.instance() or QApplication([])
    controller = OxenController()
    ui = controller.ui

    layout = ui.messageRowLayout
    assert layout.indexOf(ui.messageLineEdit) == 0
    assert layout.indexOf(ui.refreshToolButton) == 1
    assert ui.verticalLayout.indexOf(layout) == 0


def _discard_all_controller(monkeypatch, *, unstaged, answer):
    from types import SimpleNamespace

    from PySide6.QtWidgets import QMessageBox

    import visverity.oxen.oxen_controller as controller_module
    from visverity.oxen.oxen_manager import DiscardResult, OxenStatusSnapshot

    QApplication.instance() or QApplication([])
    calls: dict[str, list] = {"discarded": [], "reconciled": [], "questions": [], "infos": [], "changed": []}
    manager = SimpleNamespace(
        discard_many=lambda items: (
            calls["discarded"].append(list(items)),
            [DiscardResult(path, letter) for path, letter in items],
        )[1],
    )

    class _Reconciler:
        def __init__(self, project, oxen_manager) -> None:
            pass

        def reconcile_many(self, results):
            calls["reconciled"].append([r.rel_path for r in results])
            return True

    controller = OxenController()
    controller._services = SimpleNamespace(oxen_manager=manager)
    controller._app_state = SimpleNamespace(project=SimpleNamespace(current_project=object()))
    controller._last_snapshot = OxenStatusSnapshot(unstaged=tuple(unstaged))
    controller._refresh_snapshot = lambda: None  # type: ignore[method-assign]
    controller.changesDiscarded.connect(lambda changed: calls["changed"].append(changed))
    monkeypatch.setattr(controller_module, "DiscardReconciler", _Reconciler)
    monkeypatch.setattr(QMessageBox, "question", lambda *args: (calls["questions"].append(args[2]), answer)[1])
    monkeypatch.setattr(QMessageBox, "information", lambda *args: calls["infos"].append(args[2]))
    return controller, calls


def test_discard_all_discards_media_and_annotations_only_after_confirming(monkeypatch) -> None:
    from PySide6.QtWidgets import QMessageBox

    unstaged = [("media/a.png", "M"), ("annotations/a.png.jsonl", "U"), ("metadata/media.csv", "M")]
    controller, calls = _discard_all_controller(monkeypatch, unstaged=unstaged, answer=QMessageBox.StandardButton.Yes)

    controller._on_discard_all_clicked()

    assert calls["discarded"] == [[("media/a.png", "M"), ("annotations/a.png.jsonl", "U")]]
    assert calls["reconciled"] == [["media/a.png", "annotations/a.png.jsonl"]]
    assert calls["changed"] == [True]
    text = calls["questions"][0]
    assert "1 untracked files are permanently deleted" in text
    assert "1 other unstaged files are not touched" in text


def test_discard_all_does_nothing_when_declined(monkeypatch) -> None:
    from PySide6.QtWidgets import QMessageBox

    controller, calls = _discard_all_controller(
        monkeypatch, unstaged=[("media/a.png", "M")], answer=QMessageBox.StandardButton.No
    )

    controller._on_discard_all_clicked()

    assert calls["discarded"] == [] and calls["changed"] == []


def test_discard_all_with_nothing_to_discard_only_informs(monkeypatch) -> None:
    from PySide6.QtWidgets import QMessageBox

    controller, calls = _discard_all_controller(
        monkeypatch, unstaged=[("metadata/media.csv", "M")], answer=QMessageBox.StandardButton.Yes
    )

    controller._on_discard_all_clicked()

    assert calls["questions"] == []
    assert len(calls["infos"]) == 1
    assert calls["discarded"] == []


def test_view_settings_round_trip_sections_and_column_widths() -> None:
    from PySide6.QtGui import QStandardItemModel

    QApplication.instance() or QApplication([])
    controller = OxenController()
    assert controller.view_settings() == {
        "graph_expanded": False,
        "branches_expanded": False,
        "history_column_widths": [260, 100, 100, 70],
    }
    controller.ui.historyTreeView.setModel(QStandardItemModel(0, 4, controller))

    controller.apply_view_settings(
        {"graph_expanded": True, "branches_expanded": True, "history_column_widths": "300,90,80,60"}
    )

    assert not controller.ui.historyTreeView.isHidden()
    assert not controller.ui.branchesTreeView.isHidden()
    assert controller.view_settings()["history_column_widths"] == [300, 90, 80, 60]
    header = controller.ui.historyTreeView.header()
    assert [header.sectionSize(column) for column in range(4)] == [300, 90, 80, 60]


def test_view_settings_ignore_invalid_column_widths() -> None:
    QApplication.instance() or QApplication([])
    controller = OxenController()

    for bad in ("", "1,2,3", "a,b,c,d", "0,1,2,3", "1,2,3,4,5", None):
        controller.apply_view_settings({"history_column_widths": bad})
        assert controller.view_settings()["history_column_widths"] == [260, 100, 100, 70]
