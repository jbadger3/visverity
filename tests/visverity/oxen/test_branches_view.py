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
            services.window = SimpleNamespace(
                _set_project_operation_active=controller.set_project_operation_active
            )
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
def test_status_list_creates_actions_only_for_selected_rows(row_count: int) -> None:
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
    assert len(controller._discard_buttons) == (0 if row_count > 500 else row_count)

    selected = model.index(0, 0, group)
    flags = tree.selectionModel().SelectionFlag
    tree.selectionModel().select(selected, flags.ClearAndSelect | flags.Rows)
    actions = _buttons_by_tooltip(tree, selected.siblingAtColumn(1), button_class)
    assert set(actions) == {"Unstage Changes"}
    actions["Unstage Changes"].click()
    QApplication.processEvents()
    assert calls == [("unstage", ["media/item-00000.png"])]
    assert len(controller._discard_buttons) == (1 if row_count > 500 else row_count)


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
def test_metadata_only_changes_are_visible_and_stageable(path) -> None:
    from visverity.oxen.oxen_manager import OxenStatusSnapshot

    controller, calls, button_class = _status_controller()
    snapshot = OxenStatusSnapshot(
        is_repo_clean=False,
        staged=((path, "M"),),
        unstaged=((path, "U"),),
    )
    controller._on_snapshot_changed(snapshot)

    model = controller.ui.statusTreeView.model()
    assert model.rowCount() == 2
    for row in range(2):
        section = model.index(row, 0)
        group = model.index(0, 0, section)
        assert group.data() == "Project Metadata (1)"
        assert model.index(0, 0, group).data() == path.replace("\\", "/")
    assert controller._last_snapshot is snapshot
    assert not controller._last_snapshot.is_repo_clean
    tree = controller.ui.statusTreeView
    assert set(_buttons_by_tooltip(tree, model.index(1, 1), button_class)) == {
        "Stage All Changes"
    }
    unstaged_group = model.index(0, 0, model.index(1, 0))
    assert set(
        _buttons_by_tooltip(tree, model.index(0, 1, unstaged_group), button_class)
    ) == {"Stage Changes"}
    staged_group = model.index(0, 0, model.index(0, 0))
    assert not _buttons_by_tooltip(tree, model.index(0, 1, staged_group), button_class)
    controller._on_stage_clicked(path)
    controller._on_unstage_clicked(path)
    controller._on_stage_all_clicked()
    controller._on_unstage_all_clicked()
    controller._on_discard_clicked(path, "M")
    controller._discard_items(object(), [[path, "M"]])
    assert calls == [("stage", [path]), ("stage", [path])]


@pytest.mark.parametrize(
    "path", ["metadata.csv", "metadata-backup/media.csv", "media/metadata/image.png"]
)
def test_similarly_named_user_files_remain_visible_and_stageable(path) -> None:
    from visverity.oxen.oxen_manager import OxenStatusSnapshot

    controller, calls, _button_class = _status_controller()
    controller._on_snapshot_changed(OxenStatusSnapshot(unstaged=((path, "U"),)))

    assert controller.ui.statusTreeView.model().index(0, 0).data() == "Changes (1)"
    controller._on_stage_all_clicked()
    assert calls == [("stage", [path])]


def test_status_tree_has_staged_and_unstaged_sections_with_stage_buttons() -> None:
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
        "Staged Changes (2)",
        "Changes (4)",
    ]
    assert controller._last_snapshot is snapshot
    assert not snapshot.is_repo_clean
    staged_header = model.index(0, 1)
    changes_header = model.index(1, 1)
    assert set(_buttons_by_tooltip(tree, staged_header, button_class)) == {
        "Unstage All Changes"
    }
    assert set(_buttons_by_tooltip(tree, changes_header, button_class)) == {
        "Stage All Changes",
        "Discard All Changes",
    }

    staged_group = model.index(0, 0, model.index(0, 0))
    staged_file_buttons = _buttons_by_tooltip(
        tree, model.index(0, 1, staged_group), button_class
    )
    assert set(staged_file_buttons) == {"Unstage Changes"}

    annotations_group = model.index(0, 0, model.index(1, 0))
    annotation_buttons = _buttons_by_tooltip(
        tree, model.index(0, 1, annotations_group), button_class
    )
    assert set(annotation_buttons) == {"Discard Changes", "Stage Changes"}
    metadata_group = model.index(1, 0, model.index(1, 0))
    assert metadata_group.data() == "Project Metadata (2)"
    assert set(
        _buttons_by_tooltip(tree, model.index(0, 1, metadata_group), button_class)
    ) == {"Stage Changes"}
    other_group = model.index(2, 0, model.index(1, 0))
    other_buttons = _buttons_by_tooltip(
        tree, model.index(0, 1, other_group), button_class
    )
    assert set(other_buttons) == {
        "Stage Changes"
    }  # no discard for files outside media and annotations


def test_stage_buttons_call_the_manager() -> None:
    from visverity.oxen.oxen_manager import OxenStatusSnapshot

    controller, calls, button_class = _status_controller()
    controller._on_snapshot_changed(
        OxenStatusSnapshot(
            staged=(("media/a.png", "M"), ("metadata/classes.csv", "M")),
            unstaged=(("notes.txt", "U"), ("metadata/media.csv", "M")),
        )
    )
    tree = controller.ui.statusTreeView
    model = tree.model()

    _buttons_by_tooltip(tree, model.index(1, 1), button_class)[
        "Stage All Changes"
    ].click()
    _buttons_by_tooltip(tree, model.index(0, 1), button_class)[
        "Unstage All Changes"
    ].click()
    other_group = model.index(1, 0, model.index(1, 0))
    _buttons_by_tooltip(tree, model.index(0, 1, other_group), button_class)[
        "Stage Changes"
    ].click()
    media_group = model.index(0, 0, model.index(0, 0))
    _buttons_by_tooltip(tree, model.index(0, 1, media_group), button_class)[
        "Unstage Changes"
    ].click()
    QApplication.processEvents()

    assert calls == [
        ("stage", ["notes.txt", "metadata/media.csv"]),
        ("unstage", ["media/a.png"]),
        ("stage", ["notes.txt"]),
        ("unstage", ["media/a.png"]),
    ]


def test_commit_button_needs_staged_changes_and_a_message() -> None:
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
    assert not button.isEnabled()  # nothing staged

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
        project=SimpleNamespace(current_project=SimpleNamespace(path=tmp_path))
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


def _discard_all_controller(monkeypatch, *, unstaged, answer):
    from types import SimpleNamespace

    from PySide6.QtWidgets import QMessageBox

    from visverity.oxen.oxen_manager import DiscardResult, OxenStatusSnapshot

    QApplication.instance() or QApplication([])
    calls: dict[str, list] = {
        "discarded": [],
        "reconciled": [],
        "questions": [],
        "infos": [],
        "changed": [],
    }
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
    controller._app_state = SimpleNamespace(
        project=SimpleNamespace(current_project=object())
    )
    controller._last_snapshot = OxenStatusSnapshot(unstaged=tuple(unstaged))
    controller._refresh_snapshot = lambda: None  # type: ignore[method-assign]
    controller.changesDiscarded.connect(
        lambda changed: calls["changed"].append(changed)
    )

    def discard_items(project, items):
        calls["discarded"].append([tuple(item) for item in items])
        calls["reconciled"].append([path for path, letter in items])
        controller.changesDiscarded.emit(True)

    controller._discard_items = discard_items
    monkeypatch.setattr(
        QMessageBox,
        "question",
        lambda *args: (calls["questions"].append(args[2]), answer)[1],
    )
    monkeypatch.setattr(
        QMessageBox, "information", lambda *args: calls["infos"].append(args[2])
    )
    return controller, calls


def test_discard_all_discards_media_and_annotations_only_after_confirming(
    monkeypatch,
) -> None:
    from PySide6.QtWidgets import QMessageBox

    unstaged = [
        ("media/a.png", "M"),
        ("annotations/a.png.jsonl", "U"),
        ("metadata/media.csv", "M"),
        ("notes.txt", "U"),
    ]
    controller, calls = _discard_all_controller(
        monkeypatch, unstaged=unstaged, answer=QMessageBox.StandardButton.Yes
    )

    controller._on_discard_all_clicked()

    assert calls["discarded"] == [
        [("media/a.png", "M"), ("annotations/a.png.jsonl", "U")]
    ]
    assert calls["reconciled"] == [["media/a.png", "annotations/a.png.jsonl"]]
    assert calls["changed"] == [True]
    text = calls["questions"][0]
    assert "1 untracked files are permanently deleted" in text
    assert "1 other unstaged files are not touched" in text


def test_discard_all_does_nothing_when_declined(monkeypatch) -> None:
    from PySide6.QtWidgets import QMessageBox

    controller, calls = _discard_all_controller(
        monkeypatch,
        unstaged=[("media/a.png", "M")],
        answer=QMessageBox.StandardButton.No,
    )

    controller._on_discard_all_clicked()

    assert calls["discarded"] == [] and calls["changed"] == []


def test_discard_all_with_nothing_to_discard_only_informs(monkeypatch) -> None:
    from PySide6.QtWidgets import QMessageBox

    controller, calls = _discard_all_controller(
        monkeypatch,
        unstaged=[("metadata/media.csv", "M")],
        answer=QMessageBox.StandardButton.Yes,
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
