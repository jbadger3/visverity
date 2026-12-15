from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
import pytest
from visverity.services.runtime_jobs import SignalWorker
from visverity.ui.main_window import main_window_controller as module
from visverity.oxen import oxen_controller as oxen_module
from visverity.oxen.oxen_controller import OxenController

from visverity.ui.main_window.main_window_controller import MainWindowController
from visverity.projects.project import ProjectAccessMode
from visverity.oxen.oxen_types import OxenStatusSnapshot


def _submit_checkout(controller, *args, **kwargs):
    services = controller._require_services()
    services.window = controller
    controller._require_services = lambda: services
    OxenController._submit_checkout(controller, *args, **kwargs)


def _controller(tmp_path: Path, selected: Path | None, after_reload: Path | None):
    calls: list = []
    selection = SimpleNamespace(selected_image_path=selected)
    project = SimpleNamespace(load_classes=lambda: [])
    media_view = SimpleNamespace(
        set_project=lambda _project: (
            calls.append("set_project"),
            setattr(selection, "selected_image_path", after_reload),
        )
    )
    services = SimpleNamespace(
        undo_manager=SimpleNamespace(clear=lambda: calls.append("undo_clear")),
        annotation_sync=SimpleNamespace(
            annotation_cache=SimpleNamespace(clear=lambda: calls.append("cache_clear"))
        ),
    )
    fake = SimpleNamespace(
        _require_services=lambda: services,
        _app_state=SimpleNamespace(
            project=SimpleNamespace(current_project=project), selection=selection
        ),
        ui=SimpleNamespace(
            mediaDockWidget=SimpleNamespace(media_view_widget_controller=media_view)
        ),
        _handle_selected_image_path_changed=lambda path: calls.append(("reload", path)),
        classes_dock_controller=SimpleNamespace(
            set_classes_in_state=lambda classes, *, persist: None
        ),
    )
    return fake, selection, calls


def test_branch_change_reloads_classes_from_new_index(tmp_path: Path) -> None:
    fake, _selection, _calls = _controller(tmp_path, None, None)
    current_classes = [{"id": 3, "name": "New revision", "color": None}]
    fake._app_state.project.current_project.load_classes = lambda: current_classes
    updates = []
    fake.classes_dock_controller.set_classes_in_state = lambda classes, *, persist: (
        updates.append((classes, persist))
    )

    MainWindowController._reload_after_branch_change(fake)

    assert updates == [(current_classes, False)]


def test_branch_change_reloads_selected_image_when_selection_is_unchanged(
    tmp_path: Path,
) -> None:
    image = tmp_path / "a.png"
    image.write_bytes(b"x")
    fake, _selection, calls = _controller(tmp_path, image, image)

    MainWindowController._reload_after_branch_change(fake)

    assert calls == ["undo_clear", "cache_clear", "set_project", ("reload", image)]


def test_branch_change_clears_selection_when_image_is_gone(tmp_path: Path) -> None:
    image = tmp_path / "missing.png"
    fake, selection, calls = _controller(tmp_path, image, image)

    MainWindowController._reload_after_branch_change(fake)

    assert selection.selected_image_path is None
    assert ("reload", image) not in calls


def test_branch_change_leaves_a_changed_selection_to_the_normal_signal(
    tmp_path: Path,
) -> None:
    other = tmp_path / "b.png"
    fake, _selection, calls = _controller(tmp_path, tmp_path / "a.png", other)

    MainWindowController._reload_after_branch_change(fake)

    assert not any(isinstance(call, tuple) for call in calls)


def test_clearing_selection_during_project_close_supersedes_pending_image_load(
    monkeypatch, tmp_path, caplog
):
    import logging

    from visverity.app_support import performance_trace as perf

    monkeypatch.setenv("VISVERITY_PERFORMANCE_TRACE", "1")
    caplog.set_level(logging.INFO, logger="visverity.performance")
    queued, calls = [], []
    services = SimpleNamespace(
        ui_state=SimpleNamespace(image_update_generation=0),
        annotation_sync=SimpleNamespace(
            refresh_annotation_visibility=lambda: None,
            queue_annotation_render_cache_rebuild=lambda: None,
        ),
        sam_manager=SimpleNamespace(
            clear_prompts=lambda: calls.append("clear_prompts")
        ),
    )
    fake = SimpleNamespace(
        _project_operation_active=False,
        _annotation_save_close_pending=False,
        _require_services=lambda: services,
        _app_state=SimpleNamespace(
            selection=SimpleNamespace(selected_image_path=tmp_path / "image.png")
        ),
        annotation_view_controller=SimpleNamespace(
            flush_brush_session=lambda: calls.append("flush")
        ),
        annotation_workflow_controller=SimpleNamespace(
            update_selected_image=lambda path, **kwargs: (
                calls.append(("update", path)),
                perf.event("test.update"),
            ),
        ),
    )
    monkeypatch.setattr(
        module.QTimer, "singleShot", lambda delay, callback: queued.append(callback)
    )

    MainWindowController._handle_selected_image_path_changed(
        fake, tmp_path / "image.png"
    )
    fake._project_operation_active = True
    fake._app_state.selection.selected_image_path = None
    MainWindowController._handle_selected_image_path_changed(fake, None)
    for callback in queued:
        callback()

    assert services.ui_state.image_update_generation == 2
    assert calls == ["flush", ("update", None), "clear_prompts"]
    entries = [
        record.fields
        for record in caplog.records
        if record.name == "visverity.performance"
    ]
    assert [
        entry["annotation_load_id"]
        for entry in entries
        if entry["event"] == "annotation_load.requested"
    ] == [1, 2]
    assert (
        next(
            entry for entry in entries if entry["event"] == "annotation_load.discarded"
        )["annotation_load_id"]
        == 1
    )
    assert (
        next(entry for entry in entries if entry["event"] == "test.update")[
            "annotation_load_id"
        ]
        == 2
    )
    assert (
        next(
            entry
            for entry in entries
            if entry["event"] == "annotation_load.image_update"
        )["annotation_load_id"]
        == 2
    )


def test_project_operation_still_blocks_selecting_an_image(monkeypatch, tmp_path):
    queued = []
    fake = SimpleNamespace(_project_operation_active=True)
    monkeypatch.setattr(
        module.QTimer, "singleShot", lambda delay, callback: queued.append(callback)
    )

    MainWindowController._handle_selected_image_path_changed(
        fake, tmp_path / "image.png"
    )

    assert queued == []


def test_checkout_request_asks_main_window_to_prepare(tmp_path: Path) -> None:
    calls = []
    project = SimpleNamespace(path=tmp_path)
    services = SimpleNamespace(
        runtime_jobs=SimpleNamespace(active_jobs=lambda: []),
        oxen_manager=SimpleNamespace(repository_ready=True),
    )
    fake = SimpleNamespace(
        _project_operation_active=False,
        _pending_revision=None,
        _require_services=lambda: services,
        _require_app_state=lambda: SimpleNamespace(
            project=SimpleNamespace(current_project=project)
        ),
        _request_revision_preparation=lambda *args: calls.append(args),
    )
    OxenController._start_checkout(fake, "feature", False)
    assert calls == [(project, "checkout", "feature", False, False)]


@pytest.mark.parametrize("operation", ["commit", "checkout"])
def test_revision_operation_stops_if_brush_save_requests_close(operation, tmp_path):
    project = SimpleNamespace(path=tmp_path, write_block_reason=None)
    services = SimpleNamespace(
        runtime_jobs=SimpleNamespace(active_jobs=lambda: []),
        ui_state=SimpleNamespace(image_update_generation=0),
        oxen_manager=SimpleNamespace(repository_ready=True),
    )
    fake = SimpleNamespace(
        _project_operation_active=False,
        _annotation_save_close_pending=False,
        _require_services=lambda: services,
        _app_state=SimpleNamespace(project=SimpleNamespace(current_project=project)),
        annotation_view_controller=SimpleNamespace(),
        operationPreparationCompleted=SimpleNamespace(
            emit=lambda *args: calls.append(args)
        ),
    )
    calls = []
    fake.annotation_view_controller.flush_brush_session = lambda: setattr(
        fake, "_project_operation_active", True
    )

    MainWindowController._prepare_oxen_operation(fake, project, 1, operation)

    assert services.ui_state.image_update_generation == 0
    assert calls == [(project, 1, False)]


def test_checkout_completion_reloads_only_the_matching_project() -> None:
    calls = []
    project = SimpleNamespace(set_access_mode=lambda *args, **kwargs: None)
    fake = SimpleNamespace(
        _operation_generation=2,
        _revision_operation_project=project,
        _revision_operation_locked=True,
        _app_state=SimpleNamespace(project=SimpleNamespace(current_project=project)),
        _set_oxen_operation_active=lambda _project, _generation, active: calls.append(
            ("locked", active)
        ),
        _reload_after_branch_change=lambda: calls.append("reload"),
        ui=SimpleNamespace(
            mediaDockWidget=SimpleNamespace(
                oxen_controller=SimpleNamespace(
                    _request_refresh=lambda **kwargs: calls.append(("refresh", kwargs)),
                )
            )
        ),
        statusBar=lambda: SimpleNamespace(showMessage=lambda *args: None),
    )
    MainWindowController._checkout_finished(fake, project, 1)
    assert calls == []
    MainWindowController._checkout_finished(fake, object(), 2)
    assert calls == []
    MainWindowController._checkout_finished(fake, project, 2)
    assert calls == [("locked", False), "reload"]


def test_checkout_view_reload_failure_blocks_project_and_offers_recovery() -> None:
    calls = []
    project = SimpleNamespace(
        set_access_mode=lambda mode, **kwargs: calls.append(("access", mode))
    )

    def fail_reload():
        raise OSError("reload failed")

    fake = SimpleNamespace(
        _operation_generation=1,
        _revision_operation_project=project,
        _revision_operation_locked=True,
        _app_state=SimpleNamespace(project=SimpleNamespace(current_project=project)),
        _set_oxen_operation_active=lambda _project, _generation, active: calls.append(
            ("locked", active)
        ),
        _reload_after_branch_change=fail_reload,
        _show_view_reload_recovery=lambda _project, _generation, message: calls.append(
            ("recovery", message)
        ),
    )
    MainWindowController._checkout_finished(fake, project, 1)

    assert calls[:3] == [
        ("locked", False),
        ("access", ProjectAccessMode.BLOCKED),
        ("locked", True),
    ]
    assert "reload failed" in calls[3][1]


def test_checkout_rebuild_failure_stays_locked_and_requests_recovery() -> None:
    calls = []
    project = SimpleNamespace(
        set_access_mode=lambda mode, **kwargs: calls.append(("access", mode))
    )
    fake = SimpleNamespace(
        _operation_generation=1,
        _require_app_state=lambda: SimpleNamespace(
            project=SimpleNamespace(current_project=project)
        ),
        operationActiveRequested=SimpleNamespace(
            emit=lambda _project, _generation, active: calls.append(("locked", active))
        ),
        _show_checkout_recovery=lambda *args, **kwargs: calls.append(
            ("recovery", args)
        ),
    )
    OxenController._checkout_failed(
        fake,
        project,
        1,
        {
            "requires_recovery": True,
            "checkout_completed": True,
        },
        "invalid metadata",
    )
    assert calls[0] == ("access", ProjectAccessMode.BLOCKED)
    assert calls[1][0] == "recovery"
    assert "revision switched" in calls[1][1][2]


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_revision_resolution_buttons_fit_their_labels(qapp, monkeypatch, theme):
    import qdarktheme
    from PySide6.QtWidgets import QMainWindow, QMessageBox

    original_stylesheet = qapp.styleSheet()
    original_palette = qapp.palette()
    qapp.setStyleSheet(qdarktheme.load_stylesheet(theme))
    qapp.setPalette(qdarktheme.load_palette(theme))
    operation = SignalWorker(cancelable=False)
    failures = []
    snapshot = OxenStatusSnapshot(is_repo_clean=False, unstaged=(("notes.txt", "M"),))

    def begin(**kwargs):
        operation.failed.connect(kwargs["on_failed"])
        return operation

    def request(action, _data, **callbacks):
        assert action == "read_oxen_snapshot"
        callbacks["on_finished"]({"snapshot": snapshot})

    operation.run_local = lambda _task, **callbacks: callbacks["on_finished"]({})
    window = QMainWindow()
    window._require_services = lambda: SimpleNamespace(
        runtime_jobs=SimpleNamespace(begin_operation=begin),
        oxen_manager=SimpleNamespace(request=request),
    )
    window._checkout_finished = lambda *_args: pytest.fail("Checkout was canceled")
    window._checkout_failed = lambda _project, _generation, state, message: (
        failures.append((dict(state), message))
    )

    def cancel_dialog(dialog):
        dialog.show()
        qapp.processEvents()
        buttons = dialog.buttons()
        assert {button.text().replace("&", "") for button in buttons} == {
            "Save and Commit",
            "Discard Changes",
            "Cancel",
        }
        assert all(button.width() >= button.sizeHint().width() for button in buttons)
        dialog.button(QMessageBox.StandardButton.Cancel).click()
        return dialog.result()

    monkeypatch.setattr(QMessageBox, "exec", cancel_dialog)
    try:
        _submit_checkout(
            window,
            SimpleNamespace(access_mode=ProjectAccessMode.EDITABLE),
            "main",
            False,
            1,
        )
        assert failures[0][0]["canceled"]
    finally:
        window.deleteLater()
        qapp.setPalette(original_palette)
        qapp.setStyleSheet(original_stylesheet)


@pytest.mark.parametrize(
    "failure_action", ["unstage_all", "discard_many", "checkout_branch"]
)
def test_confirmed_discard_failure_reports_error_and_closes_project(
    qapp, monkeypatch, tmp_path, failure_action
):
    from PySide6.QtWidgets import QMainWindow, QMessageBox

    operation = SignalWorker(cancelable=False)
    calls, notices = [], []
    project = SimpleNamespace(
        access_mode=ProjectAccessMode.EDITABLE,
        set_access_mode=lambda mode, **kwargs: calls.append(("access", mode)),
    )
    initial = OxenStatusSnapshot(
        is_repo_clean=False,
        staged=(("notes.txt", "M"),) if failure_action == "unstage_all" else (),
        unstaged=(("notes.txt", "M"),),
    )

    def begin(**kwargs):
        operation.failed.connect(kwargs["on_failed"])
        return operation

    def request(action, data, **callbacks):
        calls.append(action)
        if action == failure_action:
            callbacks["on_failed"](f"Oxen {action} failed")
        elif action == "read_oxen_snapshot":
            callbacks["on_finished"]({"snapshot": initial})
        else:
            callbacks["on_finished"]({})

    operation.run_local = lambda _task, **callbacks: callbacks["on_finished"]({})
    window = QMainWindow()
    services = SimpleNamespace(
        runtime_jobs=SimpleNamespace(begin_operation=begin),
        oxen_manager=SimpleNamespace(request=request),
        project_controller=SimpleNamespace(
            close_active_project=lambda: calls.append("close")
        ),
    )
    window._require_services = lambda: services
    window._operation_generation = 1
    window._app_state = SimpleNamespace(
        project=SimpleNamespace(current_project=project)
    )
    window._require_app_state = lambda: window._app_state
    window.operationActiveRequested = SimpleNamespace(
        emit=lambda _project, _generation, active: calls.append(("locked", active))
    )
    window._annotation_workflow_controller = None
    window._checkout_failed = lambda project, generation, state, message: (
        OxenController._checkout_failed(window, project, generation, state, message)
    )
    window._checkout_finished = lambda *_args: pytest.fail("Must not finish checkout")
    window._show_checkout_recovery = lambda *_args, **_kwargs: pytest.fail(
        "Must close after a confirmed discard fails"
    )

    def choose_discard(dialog):
        if "Resolve all project" in dialog.text():
            next(
                button
                for button in dialog.buttons()
                if button.text() == "Discard Changes"
            ).click()
        else:
            dialog.button(QMessageBox.StandardButton.Discard).click()
        return dialog.result()

    monkeypatch.setattr(QMessageBox, "exec", choose_discard)
    monkeypatch.setattr(
        QMessageBox,
        "critical",
        lambda _parent, title, text: notices.append((title, text)),
    )

    _submit_checkout(window, project, "main", False, 1)

    assert ("access", ProjectAccessMode.BLOCKED) in calls
    assert calls[-2:] == [("locked", False), "close"]
    assert len(notices) == 1
    expected_step = {
        "unstage_all": "Unstaging repository changes",
        "discard_many": "Discarding unstaged repository changes",
        "checkout_branch": "Switching revisions",
    }[failure_action]
    assert expected_step in notices[0][1]
    assert f"Oxen {failure_action} failed" in notices[0][1]
    assert "known-good commit on a named branch" in notices[0][1]
    assert "not available yet" in notices[0][1]
    if failure_action != "checkout_branch":
        assert "checkout_branch" not in calls
    window.deleteLater()


def test_confirmed_discard_close_failure_keeps_project_blocked(monkeypatch):
    calls, notices = [], []
    project = SimpleNamespace(
        set_access_mode=lambda mode, **kwargs: calls.append(("access", mode))
    )

    def close_project():
        raise RuntimeError("close failed")

    fake = SimpleNamespace(
        _operation_generation=1,
        _require_app_state=lambda: SimpleNamespace(
            project=SimpleNamespace(current_project=project)
        ),
        operationActiveRequested=SimpleNamespace(
            emit=lambda _project, _generation, active: calls.append(("locked", active))
        ),
        _require_services=lambda: SimpleNamespace(
            project_controller=SimpleNamespace(close_active_project=close_project)
        ),
    )
    monkeypatch.setattr(
        module.QMessageBox,
        "critical",
        lambda _parent, title, text: notices.append((title, text)),
    )

    OxenController._checkout_failed(
        fake,
        project,
        1,
        {
            "requires_recovery": True,
            "discard_confirmed": True,
            "failure_step": "Discarding repository changes",
        },
        "discard failed",
    )

    assert calls == [
        ("access", ProjectAccessMode.BLOCKED),
        ("locked", False),
        ("locked", True),
    ]
    assert len(notices) == 2
    assert "close failed" in notices[1][1]


def test_discard_without_a_commit_does_not_change_files() -> None:
    operation = SignalWorker(cancelable=False)
    failures, requests = [], []

    def begin(**kwargs):
        operation.finished.connect(kwargs["on_finished"])
        operation.failed.connect(kwargs["on_failed"])
        return operation

    def request(action, data, **callbacks):
        requests.append(action)
        callbacks["on_finished"]({"snapshot": OxenStatusSnapshot()})

    services = SimpleNamespace(
        runtime_jobs=SimpleNamespace(begin_operation=begin),
        oxen_manager=SimpleNamespace(request=request),
    )
    fake = SimpleNamespace(
        _require_services=lambda: services,
        _checkout_finished=lambda *_args: pytest.fail("Nothing should be discarded"),
        _checkout_failed=lambda _project, _generation, state, message: failures.append(
            (dict(state), message)
        ),
    )
    project = SimpleNamespace(access_mode=ProjectAccessMode.EDITABLE)

    _submit_checkout(fake, project, None, False, 1, discard_only=True)

    assert requests == ["read_oxen_snapshot"]
    assert not failures[0][0]["requires_recovery"]
    assert "no committed revision" in failures[0][1]


@pytest.mark.parametrize("detached", [False, True])
@pytest.mark.parametrize(
    "failure", [None, "export", "preflight", "checkout", "rebuild"]
)
def test_checkout_handler_sequences_requests_and_preserves_recovery_state(
    tmp_path, monkeypatch, detached, failure
):
    operation = SignalWorker(cancelable=False)
    requests, rebuilt, finished, failed, exports = [], [], [], [], []
    messages, output, warnings = [], [], []
    monkeypatch.setattr(
        oxen_module.QMessageBox,
        "warning",
        lambda _parent, title, text: warnings.append((title, text)),
    )
    operation.progress.connect(lambda value, total, message: messages.append(message))
    operation.output.connect(lambda channel, text: output.append(text))
    monkeypatch.setattr(oxen_module, "perf_counter", lambda: 12.0)
    project = SimpleNamespace(
        path=tmp_path,
        access_mode=ProjectAccessMode.EDITABLE,
        recovered_class_notice="Review recovered classes.",
        set_access_mode=lambda *args, **kwargs: None,
        metadata_dir=tmp_path / "metadata",
        annotations_dir=tmp_path / "annotations",
        media_dir=tmp_path / "media",
        validate_project_descriptor=lambda: 3,
        upgrade_pending=False,
        rehydrate_project_index=lambda **kwargs: rebuilt.append(
            (tmp_path / "project_index.sqlite", tmp_path / "metadata")
        ),
    )

    def begin(**kwargs):
        operation.finished.connect(kwargs["on_finished"])
        operation.failed.connect(kwargs["on_failed"])
        return operation

    def request(action, data, **callbacks):
        requests.append((action, data))
        if action == "read_oxen_snapshot":
            callbacks["on_finished"]({"snapshot": OxenStatusSnapshot()})
            return
        if action == "is_detached":
            callbacks["on_finished"]({"value": detached})
            return
        if action == "complete_checkout":
            callbacks["on_finished"]({})
            return
        phase = "preflight" if action == "ensure_clean" else "checkout"
        callbacks["on_failed"](f"{phase} failed") if failure == phase else callbacks[
            "on_finished"
        ]({})

    def local(task, **callbacks):
        if isinstance(task, oxen_module.ProjectIndexArchiveWorker):
            exports.append(True)
            if failure == "export":
                callbacks["on_failed"]("export failed")
            else:
                callbacks["on_finished"]({})
        elif failure == "rebuild":
            callbacks["on_failed"]("rebuild failed")
        else:
            callbacks["on_finished"](task._task(lambda *args: None))

    services = SimpleNamespace(
        runtime_jobs=SimpleNamespace(begin_operation=begin),
        oxen_manager=SimpleNamespace(request=request),
    )
    fake = SimpleNamespace(
        _require_services=lambda: services,
        _annotation_workflow_controller=None,
        _checkout_finished=lambda project, generation: finished.append(generation),
        _checkout_failed=lambda project, generation, state, message: failed.append(
            (dict(state), message)
        ),
    )
    operation.run_local = local
    _submit_checkout(fake, project, "target", detached, 1)
    assert exports == [True]
    if failure != "export":
        assert ("ensure_clean", {"action": "switching revisions"}) in requests
    else:
        assert requests == [("read_oxen_snapshot", {})]
    if failure:
        assert warnings == []
        assert finished == []
        assert failed[0][1] == f"{failure} failed"
        assert failed[0][0]["requires_recovery"] == (
            failure not in ("export", "preflight")
        )
        assert failed[0][0]["checkout_completed"] == (failure == "rebuild")
        assert not project.annotations_dir.exists()
        assert not project.media_dir.exists()
    else:
        assert warnings == [("Recovered Classes", "Review recovered classes.")]
        assert failed == []
        assert finished == [1]
        assert (
            "checkout_commit" if detached else "checkout_branch",
            {"commit_id": "target"} if detached else {"name": "target"},
        ) in requests
        assert rebuilt == [(tmp_path / "project_index.sqlite", tmp_path / "metadata")]
        assert project.annotations_dir.is_dir() is not detached
        assert project.media_dir.is_dir() is not detached
        assert (
            "Restoring revision files with Oxen (media, annotations and metadata)..."
            in messages
        )
        assert "Rebuilding project index from metadata CSVs..." in messages
        assert "Oxen revision file restoration completed in 0.0s.\n" in output
        assert (
            "[0.0s] Project index rebuilt in 0.0s. Reloading project views...\n"
            in output
        )


def test_checkout_handler_rebuild_retry_does_not_repeat_repository_mutation(
    tmp_path, monkeypatch
):
    operation = SignalWorker(cancelable=False)
    finished = []

    def begin(**kwargs):
        operation.finished.connect(kwargs["on_finished"])
        return operation

    operation.run_local = lambda task, **callbacks: callbacks["on_finished"]({})
    fake = SimpleNamespace(
        _require_services=lambda: SimpleNamespace(
            runtime_jobs=SimpleNamespace(begin_operation=begin),
            oxen_manager=SimpleNamespace(
                request=lambda action, data, **callbacks: callbacks["on_finished"](
                    {"value": False} if action == "is_detached" else {}
                )
            ),
        ),
        _annotation_workflow_controller=None,
        _checkout_finished=lambda project, generation: finished.append(True),
        _checkout_failed=lambda *args: pytest.fail("Rebuild retry failed"),
    )
    _submit_checkout(
        fake,
        SimpleNamespace(
            path=tmp_path,
            access_mode=ProjectAccessMode.BLOCKED,
            recovered_class_notice=None,
            set_access_mode=lambda *args, **kwargs: None,
            validate_project_descriptor=lambda: 3,
            upgrade_pending=False,
        ),
        None,
        False,
        1,
    )
    assert finished == [True]


@pytest.mark.parametrize("actual_detached", [True, False, None])
def test_rebuild_retry_uses_actual_checkout_state(tmp_path, actual_detached):
    operation = SignalWorker(cancelable=False)
    calls, completed, failed = [], [], []
    project = SimpleNamespace(
        path=tmp_path,
        access_mode=ProjectAccessMode.BLOCKED,
        recovered_class_notice=None,
        upgrade_pending=False,
        annotations_dir=tmp_path / "annotations",
        media_dir=tmp_path / "media",
        validate_project_descriptor=lambda: 3,
        rehydrate_project_index=lambda **kwargs: calls.append(kwargs["historical"]),
        set_access_mode=lambda mode, **kwargs: setattr(project, "access_mode", mode),
    )

    def begin(**kwargs):
        operation.finished.connect(kwargs["on_finished"])
        operation.failed.connect(kwargs["on_failed"])
        return operation

    def request(action, data, **callbacks):
        calls.append(action)
        callbacks["on_finished"](
            {"value": actual_detached} if action == "is_detached" else {}
        )

    operation.run_local = lambda task, **callbacks: callbacks["on_finished"](
        task._task(lambda *args: None)
    )
    fake = SimpleNamespace(
        _require_services=lambda: SimpleNamespace(
            runtime_jobs=SimpleNamespace(begin_operation=begin),
            oxen_manager=SimpleNamespace(request=request),
        ),
        _annotation_workflow_controller=None,
        _checkout_finished=lambda *_args: completed.append(True),
        _checkout_failed=lambda _project, _generation, state, message: failed.append(
            (dict(state), message)
        ),
    )

    _submit_checkout(fake, project, None, False, 1)

    assert calls[:2] == ["ensure_clean", "is_detached"]
    if actual_detached is None:
        assert not completed
        assert "invalid checkout state" in failed[0][1]
        assert project.access_mode is ProjectAccessMode.BLOCKED
    else:
        assert completed == [True]
        assert calls[2] is actual_detached
        assert project.access_mode is (
            ProjectAccessMode.HISTORICAL_READ_ONLY
            if actual_detached
            else ProjectAccessMode.EDITABLE
        )


def test_unexpected_checkout_state_never_archives_or_offers_rebuild(tmp_path):
    operation = SignalWorker(cancelable=False)
    failures = []

    def begin(**kwargs):
        operation.failed.connect(kwargs["on_failed"])
        return operation

    fake = SimpleNamespace(
        _require_services=lambda: SimpleNamespace(
            runtime_jobs=SimpleNamespace(begin_operation=begin),
            oxen_manager=SimpleNamespace(
                request=lambda _action, _data, **callbacks: callbacks["on_finished"](
                    {"snapshot": OxenStatusSnapshot(is_detached=True)}
                )
            ),
        ),
        _checkout_finished=lambda *_args: pytest.fail("Must not switch"),
        _checkout_failed=lambda _project, _generation, state, message: failures.append(
            (dict(state), message)
        ),
    )
    operation.run_local = lambda *_args, **_kwargs: pytest.fail("Must not archive")
    _submit_checkout(
        fake, SimpleNamespace(access_mode=ProjectAccessMode.EDITABLE), "main", False, 1
    )
    assert failures[0][0]["requires_recovery"]
    assert not failures[0][0]["rebuild_permitted"]
    assert "outside the application" in failures[0][1]


@pytest.mark.parametrize("unexported", [False, True])
def test_upgrade_required_checkout_protects_unexported_index_changes(
    tmp_path, unexported
):
    from visverity.projects.project import Project

    project = Project.create(tmp_path / "demo")
    if unexported:
        project.save_classes([{"id": 1, "name": "local"}])
    project.set_access_mode(ProjectAccessMode.UPGRADE_REQUIRED)
    operation = SignalWorker(cancelable=False)
    failures, actions = [], []

    def begin(**kwargs):
        operation.failed.connect(kwargs["on_failed"])
        return operation

    def request(action, _data, **callbacks):
        actions.append(action)
        if action == "read_oxen_snapshot":
            callbacks["on_finished"]({"snapshot": OxenStatusSnapshot()})

    fake = SimpleNamespace(
        _require_services=lambda: SimpleNamespace(
            runtime_jobs=SimpleNamespace(begin_operation=begin),
            oxen_manager=SimpleNamespace(request=request),
        ),
        _checkout_finished=lambda *_args: pytest.fail("Must not switch"),
        _checkout_failed=lambda _project, _generation, state, message: failures.append(
            message
        ),
    )
    operation.run_local = lambda *_args, **_kwargs: pytest.fail("Must not archive")

    _submit_checkout(fake, project, "main", False, 1)

    if unexported:
        assert actions == ["read_oxen_snapshot"]
        assert "not been exported" in failures[0]
    else:
        assert actions == ["read_oxen_snapshot", "ensure_clean"]
        assert failures == []


def test_checkout_rejects_future_project_before_rebuilding_index(
    tmp_path: Path, monkeypatch
) -> None:
    from visverity.projects.project import Project

    project = Project.create(tmp_path / "demo")
    before = project.index_path.read_bytes()
    operation = SignalWorker(cancelable=False)
    failures: list[str] = []

    def begin(**kwargs):
        operation.failed.connect(kwargs["on_failed"])
        return operation

    def request(action, data, **callbacks):
        if action == "checkout_branch":
            project.project_descriptor_path.write_text(
                '{"version":999}', encoding="utf-8"
            )
        callbacks["on_finished"](
            {"snapshot": OxenStatusSnapshot()}
            if action == "read_oxen_snapshot"
            else {"value": False}
            if action == "is_detached"
            else {}
        )

    def local(task, **callbacks):
        try:
            if isinstance(task, oxen_module.ProjectIndexArchiveWorker):
                result = {}
            else:
                result = task._task(lambda *args: None)
        except ValueError as exc:
            callbacks["on_failed"](str(exc))
        else:
            callbacks["on_finished"](result)

    operation.run_local = local
    fake = SimpleNamespace(
        _require_services=lambda: SimpleNamespace(
            runtime_jobs=SimpleNamespace(begin_operation=begin),
            oxen_manager=SimpleNamespace(request=request),
        ),
        _annotation_workflow_controller=None,
        _checkout_finished=lambda *_args: pytest.fail("Checkout must not succeed"),
        _checkout_failed=lambda _project, _generation, _state, message: failures.append(
            message
        ),
    )
    monkeypatch.setattr(
        project,
        "rehydrate_project_index",
        lambda **_kwargs: pytest.fail("Index must not be rebuilt"),
    )

    _submit_checkout(fake, project, "future", False, 1)

    assert len(failures) == 1
    assert "version 999" in failures[0]
    assert project.index_path.read_bytes() == before


@pytest.mark.parametrize("consent", [False, True])
def test_old_checkout_offers_upgrade_or_read_only_view(
    tmp_path, monkeypatch, consent, legacy_archive
):
    from visverity.projects.project import Project

    project = Project.create(tmp_path / "demo")
    operation = SignalWorker(cancelable=False)
    completed, failures, notices, prompts = [], [], [], []

    def begin(**kwargs):
        operation.finished.connect(kwargs["on_finished"])
        operation.failed.connect(kwargs["on_failed"])
        return operation

    def request(action, data, **callbacks):
        if action == "checkout_branch":
            legacy_archive(project.metadata_dir, 1)
            project.project_descriptor_path.write_bytes(b'{"version":1}\n')
        callbacks["on_finished"](
            {"snapshot": OxenStatusSnapshot()}
            if action == "read_oxen_snapshot"
            else {"value": False}
            if action == "is_detached"
            else {}
        )

    def local(task, **callbacks):
        if isinstance(task, oxen_module.ProjectIndexArchiveWorker):
            task.finished.connect(callbacks["on_finished"])
            task.run()
        else:
            callbacks["on_finished"](task._task(lambda *args: None))

    def confirm(_parent, title, _text, *args):
        prompts.append(title)
        return (
            module.QMessageBox.StandardButton.Yes
            if consent
            else module.QMessageBox.StandardButton.No
        )

    operation.run_local = local
    monkeypatch.setattr(module.QMessageBox, "question", confirm)
    monkeypatch.setattr(
        module.QMessageBox,
        "information",
        lambda _parent, _title, text: notices.append(text),
    )
    fake = SimpleNamespace(
        _require_services=lambda: SimpleNamespace(
            runtime_jobs=SimpleNamespace(begin_operation=begin),
            oxen_manager=SimpleNamespace(request=request),
        ),
        _annotation_workflow_controller=None,
        _checkout_finished=lambda *args: completed.append(True),
        _checkout_failed=lambda _project, _generation, state, message: failures.append(
            (dict(state), message)
        ),
    )

    _submit_checkout(fake, project, "historical", False, 1)

    assert prompts == ["Update Project"]
    if consent:
        assert completed == [True]
        assert failures == []
        assert project.validate_project_descriptor() == 3
        assert not project.upgrade_pending
        assert "Commit" in notices[0]
    else:
        assert completed == [True]
        assert failures == []
        assert project.access_mode is ProjectAccessMode.UPGRADE_REQUIRED
        assert project.validate_project_descriptor() == 1
        assert not (project.metadata_dir / "manifest.jsonl").exists()
        assert notices == []
