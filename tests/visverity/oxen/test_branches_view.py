from __future__ import annotations

import pytest
from types import SimpleNamespace
from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QApplication

from visverity.oxen.oxen_controller import OxenController
from visverity.oxen.oxen_manager import BranchRecord


@pytest.fixture(autouse=True)
def _dispose_controllers_before_garbage_collection(monkeypatch):
    app = QApplication.instance() or QApplication([])
    original = OxenController._require_services

    def services_for_requests(controller):
        services = original(controller)
        manager = services.oxen_manager
        if not hasattr(manager, "repository_ready"):
            manager.repository_ready = True
            manager.busy = False
        if not hasattr(manager, "active_repo_path"):
            manager.active_repo_path = None
        if not hasattr(manager, "last_refresh"):
            origin = (
                manager.detached_origin()
                if hasattr(manager, "detached_origin")
                else None
            )
            manager.last_refresh = {"detached_origin": origin}
        if not hasattr(services, "window"):
            services.window = SimpleNamespace()
        if not hasattr(services, "runtime_jobs"):
            services.runtime_jobs = SimpleNamespace(active_jobs=lambda: [])
        if not hasattr(manager, "request"):

            def request(action, data=None, **callbacks):
                data = data or {}
                arguments = list(data.values())
                result = getattr(manager, action)(*arguments)
                callbacks["on_finished"](
                    {"value": result} if action == "is_branch_merged" else {}
                )
                return 1

            manager.request = request
        return services

    monkeypatch.setattr(OxenController, "_require_services", services_for_requests)
    yield
    controllers = [
        widget for widget in app.topLevelWidgets() if isinstance(widget, OxenController)
    ]
    for controller in controllers:
        controller.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


@pytest.mark.parametrize(
    "row_count",
    [
        10,
        501,
        pytest.param(25000, marks=pytest.mark.large_data),
    ],
)
def test_status_list_has_no_per_file_actions(row_count: int) -> None:
    from visverity.oxen.oxen_manager import OxenStatusSnapshot

    controller, calls, button_class = _status_controller()
    controller._on_snapshot_changed(
        OxenStatusSnapshot(
            staged=tuple(
                (f"media/item-{number:05d}.png", "M") for number in range(row_count)
            )
        )
    )
    assert controller.refresh_busy is (row_count > 500)
    while controller._status_render_active:
        QApplication.processEvents()
    tree = controller.ui.statusTreeView
    model = tree.model()
    section = model.index(0, 0)
    group = model.index(0, 0, section)
    assert model.rowCount(group) == row_count
    assert len(controller.findChildren(button_class)) < 20
    selected = model.index(0, 0, group)
    flags = tree.selectionModel().SelectionFlag
    tree.selectionModel().select(selected, flags.ClearAndSelect | flags.Rows)
    actions = _buttons_by_tooltip(tree, selected.siblingAtColumn(1), button_class)
    assert actions == {}
    assert calls == []


def _refresh_controller(tmp_path):
    from types import SimpleNamespace

    controller = OxenController()
    project = SimpleNamespace(path=tmp_path)
    (tmp_path / ".oxen").mkdir()
    submissions = []
    jobs = SimpleNamespace(active_jobs=lambda: [])
    jobs.submit_worker = lambda **kwargs: (submissions.append(kwargs), "refresh-job")[1]
    controller._services = SimpleNamespace(
        runtime_jobs=jobs,
        oxen_manager=SimpleNamespace(
            repository_ready=True,
            active_repo_path=tmp_path.resolve(),
            request=lambda action, data, **kwargs: (
                submissions.append({"action": action, "data": data, **kwargs}),
                len(submissions),
            )[1],
        ),
    )
    controller._app_state = SimpleNamespace(
        project=SimpleNamespace(current_project=project)
    )
    return controller, project, submissions


def test_refresh_is_silent_and_coalesces_requests(tmp_path):
    from visverity.oxen.oxen_manager import HistoryView, OxenStatusSnapshot

    controller, project, submissions = _refresh_controller(tmp_path)
    busy = []
    controller.refreshBusyChanged.connect(busy.append)
    controller._request_refresh(include_history=True)
    controller._request_refresh(include_history=False)
    controller._request_refresh(include_history=True)
    assert len(submissions) == 1
    assert controller.refresh_busy and controller._refresh_pending
    assert submissions[0]["action"] == "refresh"
    submissions[0]["on_finished"](
        {
            "snapshot": OxenStatusSnapshot(),
            "history": HistoryView((), None, False),
            "branches": (),
        }
    )
    QApplication.processEvents()
    assert len(submissions) == 2
    submissions[1]["on_failed"]("Network unavailable")
    assert not controller.refresh_busy
    assert "Network unavailable" in controller._refresh_message.text()
    assert busy == [True, False]


def test_status_refresh_preserves_old_view_and_skips_unneeded_history(tmp_path):
    from visverity.oxen.oxen_manager import OxenStatusSnapshot

    controller, project, submissions = _refresh_controller(tmp_path)
    controller._history_stale = False
    controller._history_commit_id = "head"
    controller._on_snapshot_changed(
        OxenStatusSnapshot(commit_id="head", staged=(("media/old.png", "A"),))
    )
    previous = controller.ui.statusTreeView.model()
    controller._request_refresh(include_history=False)
    assert controller.ui.statusTreeView.model() is previous
    assert not submissions[0]["data"]["include_history"]
    submissions[0]["on_finished"]({"snapshot": OxenStatusSnapshot(commit_id="head")})
    assert controller.ui.statusTreeView.model() is not previous
    assert not controller.refresh_busy


def test_refresh_waits_for_repository_mutation_but_not_unrelated_jobs(tmp_path):
    from types import SimpleNamespace

    controller, project, submissions = _refresh_controller(tmp_path)
    controller._services.runtime_jobs.active_jobs = lambda: [
        SimpleNamespace(category="oxen_commit")
    ]
    controller._request_refresh(include_history=True)
    assert submissions == []
    assert controller.refresh_busy and controller._refresh_pending
    controller._services.runtime_jobs.active_jobs = lambda: [
        SimpleNamespace(category="sam_model")
    ]
    controller._run_pending_refresh()
    assert len(submissions) == 1


def test_refresh_result_from_previous_project_is_ignored(tmp_path):
    from visverity.oxen.oxen_manager import OxenStatusSnapshot

    controller, project, submissions = _refresh_controller(tmp_path)
    controller._request_refresh(include_history=True)
    controller._app_state.project.current_project = object()
    submissions[0]["on_finished"]({"snapshot": OxenStatusSnapshot(commit_id="stale")})
    assert controller._last_snapshot is None
    assert not controller.refresh_busy


def test_untracked_project_prompts_without_refresh_and_starts_tracking(tmp_path):
    from PySide6.QtCore import QObject, Signal

    class ProjectController(QObject):
        activeProjectChanged = Signal(object)
        oxenTrackingChanged = Signal(object)

        def __init__(self):
            super().__init__()
            self.starts = 0

        def start_oxen_tracking(self):
            self.starts += 1

    class Manager(QObject):
        oxenSnapshotChanged = Signal(object)
        repository_ready = False
        active_repo_path = None

        def request(self, *args, **kwargs):
            pytest.fail("untracked project must not request repository status")

    class Monitor(QObject):
        workingTreeChanged = Signal()

    controller = OxenController()
    project = SimpleNamespace(path=tmp_path)
    state = SimpleNamespace(project=SimpleNamespace(current_project=project))
    project_controller = ProjectController()
    services = SimpleNamespace(
        project_controller=project_controller,
        oxen_manager=Manager(),
        working_tree_monitor=Monitor(),
        runtime_jobs=SimpleNamespace(active_jobs=lambda: []),
    )
    controller.bind_and_wire(services, state)
    assert not controller._tracking_prompt.isHidden()
    assert controller.ui.sectionsScrollArea.isHidden()
    assert not controller.refresh_busy
    controller._request_refresh(include_history=True)
    controller._on_working_tree_changed()
    controller._start_tracking_button.click()
    assert project_controller.starts == 1
    controller.set_project_operation_active(True)
    assert not controller._start_tracking_button.isEnabled()
    controller._on_start_tracking_clicked()
    assert project_controller.starts == 1
    controller.set_project_operation_active(False)
    assert controller._start_tracking_button.isEnabled()
    controller.prepare_shutdown()
    assert not controller._start_tracking_button.isEnabled()


def test_tracking_activation_refreshes_only_current_ready_repository(tmp_path):
    from visverity.oxen.oxen_manager import OxenStatusSnapshot

    controller, project, submissions = _refresh_controller(tmp_path)
    (tmp_path / ".oxen").rmdir()
    controller._on_active_project_changed(project)
    assert not controller._tracking_prompt.isHidden()
    controller._on_oxen_tracking_changed(SimpleNamespace(path=tmp_path))
    assert not submissions
    (tmp_path / ".oxen").mkdir()
    controller._services.oxen_manager.repository_ready = False
    controller._on_oxen_tracking_changed(project)
    assert controller._tracking_prompt.isHidden()
    assert not submissions and not controller.refresh_busy
    controller._services.oxen_manager.repository_ready = True
    controller._services.oxen_manager.active_repo_path = tmp_path / "other"
    controller._request_refresh(include_history=True)
    assert not submissions
    controller._services.oxen_manager.active_repo_path = tmp_path.resolve()
    controller._on_oxen_tracking_changed(project)
    assert len(submissions) == 1
    submissions[0]["on_finished"]({"snapshot": OxenStatusSnapshot()})
    assert controller._last_snapshot is not None


def test_switch_to_untracked_clears_state_and_ignores_old_refresh(tmp_path):
    from visverity.oxen.oxen_manager import OxenStatusSnapshot

    controller, project, submissions = _refresh_controller(tmp_path)
    controller._on_snapshot_changed(
        OxenStatusSnapshot(staged=(("media/old.png", "A"),), merge_in_progress=True)
    )
    controller.ui.messageLineEdit.setText("old message")
    controller._request_refresh(include_history=False)
    untracked = SimpleNamespace(path=tmp_path / "untracked")
    controller._app_state.project.current_project = untracked
    controller._on_active_project_changed(untracked)
    assert controller._last_snapshot is None
    assert controller.ui.statusTreeView.model() is None
    assert controller.ui.mergeBanner.isHidden()
    assert not controller.ui.messageLineEdit.text()
    assert not controller.refresh_busy
    submissions[0]["on_finished"]({"snapshot": OxenStatusSnapshot(commit_id="old")})
    assert controller._last_snapshot is None
    assert len(submissions) == 1
    controller._on_snapshot_changed(OxenStatusSnapshot(commit_id="old"))
    assert controller._last_snapshot is None


def test_repository_removal_and_close_clear_pending_refresh_and_ui(tmp_path):
    from visverity.oxen.oxen_manager import OxenStatusSnapshot

    controller, project, submissions = _refresh_controller(tmp_path)
    controller._on_snapshot_changed(OxenStatusSnapshot(staged=(("old.png", "A"),)))
    controller._request_refresh(include_history=True)
    controller._request_refresh(include_history=True)
    (tmp_path / ".oxen").rmdir()
    controller._refresh_snapshot()
    assert not controller._tracking_prompt.isHidden()
    assert controller._last_snapshot is None
    assert not controller._refresh_pending and not controller.refresh_busy
    submissions[0]["on_failed"]("stale failure")
    assert controller._refresh_message.isHidden()
    controller._app_state.project.current_project = None
    controller._on_active_project_changed(None)
    assert controller._tracking_prompt.isHidden()
    assert not controller.refresh_busy
    assert len(submissions) == 1


def test_tab_spinner_has_stable_size_and_animates():
    from visverity.ui.main_window.media_dock_controller import (
        MediaDockController,
        OXEN_TAB_INDEX,
    )
    from PySide6.QtWidgets import QTabBar

    dock = MediaDockController()
    bar = QTabBar(dock)
    bar.addTab("Files")
    bar.addTab("Oxen")
    dock._apply_tab_icons(bar)
    assert bar.font().pointSize() > 11
    assert bar.font().bold()
    badge = bar.tabButton(OXEN_TAB_INDEX, QTabBar.ButtonPosition.RightSide)
    size = badge.size()
    dock._oxen_spinner.set_busy(True)
    angle = dock._oxen_spinner._angle
    dock._oxen_spinner._advance()
    assert dock._oxen_spinner._angle != angle
    assert dock._oxen_spinner._timer.isActive()
    assert badge.size() == size
    dock._oxen_spinner.set_busy(False)
    assert dock._oxen_spinner.isHidden()
    assert not dock._oxen_spinner._timer.isActive()
    assert badge.size() == size
    dock.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def test_tab_spinner_tracks_refresh_busy_signal():
    from PySide6.QtWidgets import QTabWidget
    from visverity.ui.main_window.media_dock_controller import MediaDockController
    from visverity.ui.main_window.view_controllers.media_view_widget_controller import (
        MediaViewWidgetController,
    )

    dock = MediaDockController()
    tabs = QTabWidget(dock)
    tabs.setObjectName("mediaTabWidget")
    dock.setWidget(tabs)
    files = MediaViewWidgetController()
    files.setObjectName("mediaViewWidgetController")
    controller = OxenController()
    controller.setObjectName("oxenController")
    tabs.addTab(files, "Files")
    tabs.addTab(controller, "Oxen")
    controller._set_refresh_busy(True)

    dock._wire_ui()

    assert not dock._oxen_spinner.isHidden()
    assert dock._oxen_spinner._timer.isActive()
    controller._set_refresh_busy(False)
    assert dock._oxen_spinner.isHidden()
    assert not dock._oxen_spinner._timer.isActive()
    controller._set_refresh_busy(True)
    assert not dock._oxen_spinner.isHidden()
    assert dock._oxen_spinner._timer.isActive()
    dock.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def test_checkout_button_shows_only_for_selected_non_current_branch() -> None:
    app = QApplication.instance() or QApplication([])
    controller = OxenController()
    controller._populate_branches(
        [BranchRecord("main", "a" * 32, True), BranchRecord("feat", "b" * 32, False)]
    )
    tree = controller.ui.branchesTreeView
    model = tree.model()
    ((button, _item),) = controller._checkout_buttons

    assert (model.rowCount(), model.index(0, 0).data(), model.index(1, 1).data()) == (
        2,
        "main",
        "bbbbbbb",
    )
    assert button.isHidden()

    tree.selectionModel().select(
        model.index(1, 0),
        tree.selectionModel().SelectionFlag.ClearAndSelect
        | tree.selectionModel().SelectionFlag.Rows,
    )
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
    controller._services = SimpleNamespace(
        oxen_manager=SimpleNamespace(detached_origin=lambda: "feat")
    )
    branches = [
        BranchRecord("main", "a" * 32, False),
        BranchRecord("feat", "b" * 32, False),
    ]
    ui = controller.ui

    controller._update_detached_banner(True, "c" * 32, branches)

    assert not ui.detachedBanner.isHidden()
    assert ui.detachedLabel.text() == "HEAD detached at ccccccc"
    assert ui.returnToBranchButton.text() == "Return to feat"

    controller._services = SimpleNamespace(
        oxen_manager=SimpleNamespace(detached_origin=lambda: None)
    )
    controller._update_detached_banner(True, "c" * 32, branches)
    assert ui.returnToBranchButton.text() == "Return to main"

    controller._update_detached_banner(False, None, branches)
    assert ui.detachedBanner.isHidden()


def test_return_button_checks_out_the_resolved_branch() -> None:
    from types import SimpleNamespace

    QApplication.instance() or QApplication([])
    controller = OxenController()
    controller._services = SimpleNamespace(
        oxen_manager=SimpleNamespace(detached_origin=lambda: "feat")
    )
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
    controller._services = SimpleNamespace(
        oxen_manager=SimpleNamespace(detached_origin=lambda: None)
    )
    checked_out: list[str] = []
    controller._on_checkout_clicked = checked_out.append  # type: ignore[method-assign]

    controller._update_detached_banner(
        True, "c" * 32, [BranchRecord("dev", "b" * 32, False)]
    )
    controller._on_return_to_branch_clicked()

    assert not controller.ui.returnToBranchButton.isEnabled()
    assert checked_out == []


def test_checkout_emits_requests_instead_of_running_repository_work() -> None:
    _app = QApplication.instance() or QApplication([])
    controller = OxenController()
    requests = []
    controller.checkoutRequested.connect(
        lambda target, detached: requests.append((target, detached))
    )
    controller._on_checkout_clicked("feature")
    controller._on_checkout_commit_requested("commit")
    controller.set_project_operation_active(True)
    controller._on_checkout_clicked("blocked")
    assert requests == [("feature", False), ("commit", True)]


def test_historical_branch_creation_uses_coordinated_checkout(monkeypatch) -> None:
    from PySide6.QtWidgets import QInputDialog
    from visverity.projects.project import ProjectAccessMode

    controller, calls, _button_class = _status_controller()
    controller._app_state = SimpleNamespace(
        project=SimpleNamespace(
            current_project=SimpleNamespace(
                access_mode=ProjectAccessMode.HISTORICAL_READ_ONLY,
                write_block_reason="Read-only",
            )
        )
    )
    requests = []
    controller.createBranchRequested.connect(requests.append)
    monkeypatch.setattr(QInputDialog, "getText", lambda *_args: ("new-branch", True))

    controller._on_new_branch_clicked()

    assert requests == ["new-branch"]
    assert calls == []


def _checkout_from_history(
    monkeypatch,
    *,
    branch_names=("main",),
    head_id="a" * 32,
    selected_id="b" * 32,
    detached=True,
    busy=False,
):
    from PySide6.QtWidgets import QMenu

    from visverity.oxen.history_graph import GRAPH_ROLE
    from visverity.oxen.oxen_manager import (
        CommitRecord,
        HistoryView,
        OxenStatusSnapshot,
    )

    controller = OxenController()
    controller._last_snapshot = OxenStatusSnapshot(
        branch_name=head_id if detached else "main",
        commit_id=head_id,
        is_detached=detached,
    )
    commits = (
        CommitRecord("b" * 32, ("a" * 32,), "tip", "User", "", None),
        CommitRecord("a" * 32, (), "base", "User", "", None),
    )
    branches = [
        BranchRecord(name, "b" * 32, not detached and name == "main")
        for name in branch_names
    ]
    controller._apply_history(HistoryView(commits, head_id, detached), branches, None)
    controller.set_project_operation_active(busy)
    controller.ui.historyToggleToolButton.setChecked(True)
    controller.resize(600, 800)
    controller.show()
    QApplication.processEvents()
    requests = []
    controller.checkoutRequested.connect(
        lambda target, is_detached: requests.append((target, is_detached))
    )
    actions = []

    def select_action(menu, _position):
        action = menu.actions()[0]
        actions.append((action.text(), action.isEnabled()))
        return action if action.isEnabled() else None

    def create_menu(parent):
        menu = QMenu(parent)
        # This Qt binding ignores class-level exec stubs on QMenu instances.
        menu.exec = lambda position: select_action(menu, position)
        return menu

    monkeypatch.setattr("visverity.oxen.oxen_controller.QMenu", create_menu)
    tree = controller.ui.historyTreeView
    model = tree.model()
    index = next(
        model.index(row, 0)
        for row in range(model.rowCount())
        if model.index(row, 0).data(GRAPH_ROLE).commit_id == selected_id
    )
    controller._on_history_context_menu(tree.visualRect(index).center())
    return controller, requests, actions


@pytest.mark.parametrize(
    "head_id, detached, enabled",
    [("a" * 32, True, True), ("b" * 32, True, True), ("b" * 32, False, False)],
)
def test_history_branch_tip_checks_out_named_branch(
    monkeypatch, head_id, detached, enabled
):
    controller, requests, actions = _checkout_from_history(
        monkeypatch, head_id=head_id, detached=detached
    )
    assert actions == [("Switch to main", enabled)]
    assert requests == ([("main", False)] if enabled else [])


@pytest.mark.parametrize("accepted", [True, False])
def test_history_shared_tip_requires_branch_choice(monkeypatch, accepted):
    from PySide6.QtWidgets import QInputDialog

    choices = []

    def choose(_parent, _title, _label, items, current, editable):
        choices.append((items, editable))
        return "experiment", accepted

    monkeypatch.setattr(QInputDialog, "getItem", choose)
    controller, requests, actions = _checkout_from_history(
        monkeypatch, branch_names=("main", "experiment")
    )
    assert actions == [("Choose branch...", True)]
    assert choices == [(["main", "experiment"], False)]
    assert requests == ([("experiment", False)] if accepted else [])


@pytest.mark.parametrize("already_selected", [True, False])
def test_history_non_tip_still_uses_commit_checkout(monkeypatch, already_selected):
    controller, requests, actions = _checkout_from_history(
        monkeypatch,
        head_id=("a" if already_selected else "b") * 32,
        selected_id="a" * 32,
        detached=already_selected,
    )
    assert actions == [("Checkout commit (detached HEAD)", not already_selected)]
    assert requests == ([] if already_selected else [("a" * 32, True)])


def test_history_branch_checkout_is_disabled_during_project_operation(monkeypatch):
    controller, requests, actions = _checkout_from_history(monkeypatch, busy=True)
    assert actions == [("Switch to main", False)]
    assert requests == []


def test_abort_merge_refuses_to_mutate_while_background_work_is_active(
    monkeypatch,
) -> None:
    from types import SimpleNamespace
    from PySide6.QtWidgets import QMessageBox

    _app = QApplication.instance() or QApplication([])
    controller = OxenController()
    aborted = []
    controller._services = SimpleNamespace(
        runtime_jobs=SimpleNamespace(active_jobs=lambda: [object()]),
        oxen_manager=SimpleNamespace(abort_merge=lambda: aborted.append(True)),
    )
    monkeypatch.setattr(
        QMessageBox, "question", lambda *args: QMessageBox.StandardButton.Yes
    )
    monkeypatch.setattr(QMessageBox, "information", lambda *args: None)
    controller._on_abort_merge_clicked()
    assert aborted == []


def _delete_controller(monkeypatch, *, merged: bool, answer):
    from types import SimpleNamespace

    from PySide6.QtWidgets import QMessageBox

    QApplication.instance() or QApplication([])
    calls: dict[str, list] = {"deleted": [], "warnings": [], "questions": []}
    manager = SimpleNamespace(
        is_branch_merged=lambda name: merged,
        list_branches=lambda: [
            BranchRecord("main", "a" * 32, True),
            BranchRecord("feat", "b" * 32, False),
        ],
        delete_branch=calls["deleted"].append,
    )
    controller = OxenController()
    controller._services = SimpleNamespace(oxen_manager=manager)
    controller._app_state = SimpleNamespace(
        project=SimpleNamespace(current_project=None)
    )
    monkeypatch.setattr(
        QMessageBox, "warning", lambda *args: calls["warnings"].append(args[2])
    )
    monkeypatch.setattr(
        QMessageBox,
        "question",
        lambda *args: (calls["questions"].append(args[2]), answer)[1],
    )
    return controller, calls


def test_deleting_an_unmerged_branch_explains_and_does_not_delete(monkeypatch) -> None:
    controller, calls = _delete_controller(monkeypatch, merged=False, answer=None)

    controller._on_delete_branch_requested("feat")

    assert calls["deleted"] == []
    assert calls["questions"] == []
    assert "unmerged commits" in calls["warnings"][0]


def test_deleting_a_merged_branch_requires_confirmation(monkeypatch) -> None:
    from PySide6.QtWidgets import QMessageBox

    controller, calls = _delete_controller(
        monkeypatch, merged=True, answer=QMessageBox.StandardButton.No
    )
    controller._on_delete_branch_requested("feat")
    QApplication.processEvents()
    assert calls["deleted"] == []

    controller, calls = _delete_controller(
        monkeypatch, merged=True, answer=QMessageBox.StandardButton.Yes
    )
    controller._on_delete_branch_requested("feat")
    QApplication.processEvents()
    assert calls["deleted"] == ["feat"]
    assert "fully merged" in calls["questions"][0]


def test_merge_banner_follows_the_snapshot_and_abort_asks_first(monkeypatch) -> None:
    from types import SimpleNamespace

    from PySide6.QtWidgets import QMessageBox

    from visverity.oxen.oxen_manager import OxenStatusSnapshot

    QApplication.instance() or QApplication([])
    aborted: list[bool] = []
    controller = OxenController()
    controller._require_app_state = lambda: (
        controller._app_state
        or SimpleNamespace(project=SimpleNamespace(current_project=None))
    )
    controller._services = SimpleNamespace(
        oxen_manager=SimpleNamespace(abort_merge=lambda: aborted.append(True))
    )
    controller._refresh_history = lambda: None  # type: ignore[method-assign]
    changed: list[bool] = []
    controller.branchChanged.connect(lambda: changed.append(True))

    controller._on_snapshot_changed(OxenStatusSnapshot(merge_in_progress=True))
    assert not controller.ui.mergeBanner.isHidden()
    controller._on_snapshot_changed(OxenStatusSnapshot(merge_in_progress=False))
    assert controller.ui.mergeBanner.isHidden()

    monkeypatch.setattr(
        QMessageBox, "question", lambda *args: QMessageBox.StandardButton.No
    )
    controller._on_abort_merge_clicked()
    assert aborted == [] and changed == []

    monkeypatch.setattr(
        QMessageBox, "question", lambda *args: QMessageBox.StandardButton.Yes
    )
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
    controller._require_app_state = lambda: (
        controller._app_state
        or SimpleNamespace(project=SimpleNamespace(current_project=None))
    )
    controller._refresh_history = lambda: None  # type: ignore[method-assign]
    return controller, calls, QToolButton


def _buttons_by_tooltip(tree, index, button_class) -> dict:
    widget = tree.indexWidget(index)
    return (
        {button.toolTip(): button for button in widget.findChildren(button_class)}
        if widget
        else {}
    )


@pytest.mark.parametrize(
    "path",
    [
        "metadata",
        "metadata/",
        "metadata/media.csv",
        "metadata/nested/extra.csv",
        "metadata\\media.csv",
        "./metadata/classes.csv",
        ".visverity",
        ".oxenignore",
    ],
)
def test_metadata_changes_are_grouped_in_one_row(path) -> None:
    from visverity.oxen.oxen_manager import OxenStatusSnapshot

    controller, calls, _button_class = _status_controller()
    snapshot = OxenStatusSnapshot(
        is_repo_clean=False,
        staged=((path, "M"),),
        unstaged=((path, "U"),),
    )
    controller._on_snapshot_changed(snapshot)

    model = controller.ui.statusTreeView.model()
    assert model.index(0, 0).data() == "Changes (1)"
    assert model.index(0, 0, model.index(0, 0)).data() == "Index metadata"
    assert controller._last_snapshot is snapshot
    assert not controller._last_snapshot.is_repo_clean
    assert calls == []


@pytest.mark.parametrize("edited", [False, True])
def test_rebuilt_index_shows_metadata_only_after_edits(tmp_path, edited) -> None:
    from visverity.oxen.oxen_manager import OxenStatusSnapshot
    from visverity.projects.project import Project

    project = Project.create(tmp_path / "project")
    (project.path / ".oxen").mkdir()
    project.rehydrate_project_index()
    controller, _calls, _button_class = _status_controller()
    controller._app_state = SimpleNamespace(
        project=SimpleNamespace(current_project=project)
    )
    controller._services.oxen_manager.repository_ready = True
    controller._services.oxen_manager.active_repo_path = project.path.resolve()
    if edited:
        index = project.get_index()
        index.upsert_class(class_id=1, name="Cat", color=None)
        index.close()

    controller._on_snapshot_changed(OxenStatusSnapshot())
    controller.ui.messageLineEdit.setText("Update classes")

    model = controller.ui.statusTreeView.model()
    if edited:
        assert model.index(0, 0).data() == "Changes (1)"
        assert model.index(0, 0, model.index(0, 0)).data() == "Index metadata"
    else:
        assert model.rowCount() == 0
    assert controller.ui.commitPushButton.isEnabled() == edited


@pytest.mark.parametrize(
    "path", ["metadata.csv", "metadata-backup/media.csv", "media/metadata/image.png"]
)
def test_similarly_named_user_files_remain_visible(path) -> None:
    from visverity.oxen.oxen_manager import OxenStatusSnapshot

    controller, calls, _button_class = _status_controller()
    controller._on_snapshot_changed(OxenStatusSnapshot(unstaged=((path, "U"),)))

    assert controller.ui.statusTreeView.model().index(0, 0).data() == "Changes (1)"
    assert calls == []


def test_status_tree_combines_changes_and_offers_only_discard_all() -> None:
    from visverity.oxen.oxen_manager import OxenStatusSnapshot

    controller, calls, button_class = _status_controller()
    snapshot = OxenStatusSnapshot(
        is_repo_clean=False,
        staged=(("media/a.png", "M"), ("metadata/classes.csv", "M")),
        unstaged=(
            ("annotations/b.png.jsonl", "M"),
            ("notes.txt", "U"),
            ("metadata", "U"),
            ("metadata/media.csv", "M"),
        ),
    )

    controller._on_snapshot_changed(snapshot)
    tree = controller.ui.statusTreeView
    model = tree.model()

    assert [model.index(row, 0).data() for row in range(model.rowCount())] == [
        "Changes (4)",
    ]
    assert controller._last_snapshot is snapshot
    assert not snapshot.is_repo_clean
    assert set(_buttons_by_tooltip(tree, model.index(0, 1), button_class)) == {
        "Discard All Changes",
    }
    section = model.index(0, 0)
    assert [model.index(i, 0, section).data() for i in range(4)] == [
        "Media (1)",
        "Annotations (1)",
        "Other (1)",
        "Index metadata",
    ]
    assert calls == []


def test_status_deduplicates_staged_and_unstaged_paths() -> None:
    from visverity.oxen.oxen_manager import OxenStatusSnapshot

    controller, calls, button_class = _status_controller()
    controller._on_snapshot_changed(
        OxenStatusSnapshot(
            staged=(("media/a.png", "M"), ("metadata/classes.csv", "M")),
            unstaged=(("media/a.png", "D"), ("notes.txt", "U")),
        )
    )
    tree = controller.ui.statusTreeView
    model = tree.model()

    section = model.index(0, 0)
    assert section.data() == "Changes (3)"
    media_group = model.index(0, 0, section)
    assert media_group.data() == "Media (1)"
    assert model.index(0, 2, media_group).data() == "D"
    assert calls == []


def test_commit_button_needs_changes_and_a_message() -> None:
    from visverity.oxen.oxen_manager import OxenStatusSnapshot

    controller, _calls, _button_class = _status_controller()
    button = controller.ui.commitPushButton

    assert not button.isEnabled()

    controller._on_snapshot_changed(OxenStatusSnapshot(staged=(("media/a.png", "M"),)))
    assert not button.isEnabled()  # no message yet

    controller.ui.messageLineEdit.setText("msg")
    assert button.isEnabled()

    controller._on_snapshot_changed(
        OxenStatusSnapshot(unstaged=(("media/a.png", "M"),))
    )
    assert button.isEnabled()

    controller._on_snapshot_changed(
        OxenStatusSnapshot(staged=(("media/a.png", "M"),), merge_in_progress=True)
    )
    assert not button.isEnabled()

    controller._on_snapshot_changed(OxenStatusSnapshot(staged=(("media/a.png", "M"),)))
    controller._set_commit_in_flight(True)
    assert not button.isEnabled()


def test_commit_emits_a_request_without_running_repository_work(tmp_path) -> None:
    from types import SimpleNamespace
    from visverity.oxen.oxen_manager import OxenStatusSnapshot

    controller, calls, button_class = _status_controller()
    (tmp_path / ".oxen").mkdir()
    controller._app_state = SimpleNamespace(
        project=SimpleNamespace(
            current_project=SimpleNamespace(path=tmp_path, write_block_reason=None)
        )
    )
    controller._services.oxen_manager.repository_ready = True
    controller._services.oxen_manager.active_repo_path = tmp_path.resolve()
    controller._on_snapshot_changed(OxenStatusSnapshot(staged=(("media/a.png", "M"),)))
    controller.ui.messageLineEdit.setText("  Save changes  ")
    requests = []
    controller.commitRequested.connect(requests.append)

    controller._on_commit_clicked()
    controller.set_project_operation_active(True)
    controller._on_commit_clicked()

    assert requests == ["Save changes"]
    assert calls == []


def _monitor_controller(monkeypatch, *, visible: bool, project=object()):
    from types import SimpleNamespace

    QApplication.instance() or QApplication([])
    controller = OxenController()
    controller._app_state = SimpleNamespace(
        project=SimpleNamespace(current_project=project)
    )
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


def test_discard_all_requests_project_preparation() -> None:
    from visverity.oxen.oxen_manager import OxenStatusSnapshot

    controller, _calls, _button_class = _status_controller()
    project = SimpleNamespace(write_block_reason=None)
    controller._app_state = SimpleNamespace(
        project=SimpleNamespace(current_project=project)
    )
    controller._services.oxen_manager.repository_ready = True
    controller._services.runtime_jobs = SimpleNamespace(active_jobs=lambda: [])
    controller._last_snapshot = OxenStatusSnapshot(unstaged=(("notes.txt", "U"),))
    requests = []
    controller.operationPreparationRequested.connect(
        lambda project, generation, title: requests.append((project, title))
    )

    controller._on_discard_all_clicked()

    assert requests == [(project, "Discard Changes")]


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
        {
            "graph_expanded": True,
            "branches_expanded": True,
            "history_column_widths": "300,90,80,60",
        }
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
        assert controller.view_settings()["history_column_widths"] == [
            260,
            100,
            100,
            70,
        ]


def test_branch_merge_menu_reports_unsupported_without_merging(monkeypatch) -> None:
    from PySide6.QtWidgets import QMenu, QMessageBox

    QApplication.instance() or QApplication([])
    controller = OxenController()
    controller._populate_branches(
        [BranchRecord("main", "a" * 32, True), BranchRecord("feat", "b" * 32, False)]
    )
    merges: list[object] = []
    messages: list[str] = []
    monkeypatch.setattr(
        controller, "_run_manager_action", lambda *args, **kwargs: merges.append(args)
    )
    monkeypatch.setattr(
        QMessageBox,
        "information",
        lambda _parent, _title, text, *args: messages.append(text),
    )

    def create_menu(parent):
        menu = QMenu(parent)
        menu.exec = lambda _position: next(
            action for action in menu.actions() if action.text().startswith("Merge")
        )
        return menu

    monkeypatch.setattr("visverity.oxen.oxen_controller.QMenu", create_menu)
    tree = controller.ui.branchesTreeView
    controller.resize(600, 800)
    controller.show()
    QApplication.processEvents()
    controller._on_branches_context_menu(
        tree.visualRect(tree.model().index(1, 0)).center()
    )

    assert merges == []
    assert len(messages) == 1 and "isn't supported yet" in messages[0]
