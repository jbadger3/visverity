from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
import pytest
from visverity.services.runtime_jobs import SignalWorker
from visverity.ui.main_window import main_window_controller as module

from visverity.ui.main_window.main_window_controller import MainWindowController


def _controller(tmp_path: Path, selected: Path | None, after_reload: Path | None):
    calls: list = []
    selection = SimpleNamespace(selected_image_path=selected)
    project = SimpleNamespace(load_classes=lambda: None, classes=[])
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
            set_classes_in_state=lambda classes: None
        ),
    )
    return fake, selection, calls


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


def test_checkout_request_flushes_and_locks_before_submission(tmp_path: Path) -> None:
    calls = []
    project = SimpleNamespace(path=tmp_path)
    services = SimpleNamespace(
        runtime_jobs=SimpleNamespace(active_jobs=lambda: []),
        ui_state=SimpleNamespace(image_update_generation=4),
        oxen_manager=SimpleNamespace(repository_ready=True),
    )
    fake = SimpleNamespace(
        _project_operation_active=False,
        _operation_generation=0,
        _require_services=lambda: services,
        _app_state=SimpleNamespace(project=SimpleNamespace(current_project=project)),
        annotation_view_controller=SimpleNamespace(
            flush_brush_session=lambda: calls.append("flush")
        ),
        _set_project_operation_active=lambda active: calls.append(("locked", active)),
        _submit_checkout=lambda *args: calls.append(("submit", args)),
    )
    MainWindowController._start_checkout(fake, "feature", False)
    assert calls == [
        "flush",
        ("locked", True),
        ("submit", (project, "feature", False, 1)),
    ]
    assert services.ui_state.image_update_generation == 5


def test_checkout_completion_reloads_only_the_matching_project() -> None:
    calls = []
    project = object()
    fake = SimpleNamespace(
        _operation_generation=2,
        _app_state=SimpleNamespace(project=SimpleNamespace(current_project=project)),
        _set_project_operation_active=lambda active: calls.append(("locked", active)),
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
    assert calls == [("locked", False)]
    calls.clear()
    MainWindowController._checkout_finished(fake, project, 2)
    assert calls == [
        ("locked", False),
        "reload",
        ("refresh", {"include_history": True}),
    ]


def test_checkout_preflight_failure_refreshes_changes_and_warns(monkeypatch) -> None:
    calls = []
    project = object()
    fake = SimpleNamespace(
        _operation_generation=1,
        _app_state=SimpleNamespace(project=SimpleNamespace(current_project=project)),
        _set_project_operation_active=lambda active: calls.append(("locked", active)),
        ui=SimpleNamespace(
            mediaDockWidget=SimpleNamespace(
                oxen_controller=SimpleNamespace(
                    _request_refresh=lambda *, include_history: calls.append(
                        ("refresh", include_history)
                    )
                )
            )
        ),
    )
    monkeypatch.setattr(
        module.QMessageBox,
        "warning",
        lambda _parent, title, message: calls.append((title, message)),
    )

    MainWindowController._checkout_failed(
        fake, project, 1, {"requires_recovery": False}, "Commit pending changes"
    )

    assert calls == [
        ("locked", False),
        ("refresh", False),
        ("Revision Switch Failed", "Commit pending changes"),
    ]


def test_checkout_rebuild_failure_stays_locked_and_requests_recovery() -> None:
    calls = []
    project = object()
    fake = SimpleNamespace(
        _operation_generation=1,
        _app_state=SimpleNamespace(project=SimpleNamespace(current_project=project)),
        _set_project_operation_active=lambda active: calls.append(("locked", active)),
        _show_checkout_recovery=lambda *args: calls.append(("recovery", args)),
    )
    MainWindowController._checkout_failed(
        fake,
        project,
        1,
        {
            "requires_recovery": True,
            "checkout_completed": True,
        },
        "invalid metadata",
    )
    assert len(calls) == 1 and calls[0][0] == "recovery"
    assert "revision switched" in calls[0][1][2]


def test_branch_change_requests_rebuild_instead_of_running_it() -> None:
    requests = []
    fake = SimpleNamespace(_start_checkout=lambda target: requests.append(target))
    MainWindowController._handle_branch_changed(fake)
    assert requests == [None]


@pytest.mark.parametrize("detached", [False, True])
@pytest.mark.parametrize(
    "failure", [None, "export", "preflight", "checkout", "rebuild"]
)
def test_checkout_handler_sequences_requests_and_preserves_recovery_state(
    tmp_path, monkeypatch, detached, failure
):
    operation = SignalWorker(cancelable=False)
    requests, rebuilt, finished, failed, exports = [], [], [], [], []
    messages, output = [], []
    operation.progress.connect(lambda value, total, message: messages.append(message))
    operation.output.connect(lambda channel, text: output.append(text))
    monkeypatch.setattr(module, "perf_counter", lambda: 12.0)
    project = SimpleNamespace(
        path=tmp_path,
        metadata_dir=tmp_path / "metadata",
        annotations_dir=tmp_path / "annotations",
        media_dir=tmp_path / "media",
        validate_project_descriptor=lambda: 2,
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
        phase = "preflight" if action == "ensure_clean" else "checkout"
        callbacks["on_failed"](f"{phase} failed") if failure == phase else callbacks[
            "on_finished"
        ]({})

    def local(task, **callbacks):
        if isinstance(task, module.ProjectIndexArchiveWorker):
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
        _checkout_finished=lambda project, generation: finished.append(generation),
        _checkout_failed=lambda project, generation, state, message: failed.append(
            (dict(state), message)
        ),
    )
    operation.run_local = local
    MainWindowController._submit_checkout(fake, project, "target", detached, 1)
    assert exports == [True]
    if failure != "export":
        assert requests[0] == ("ensure_clean", {"action": "switching revisions"})
    else:
        assert requests == []
    if failure:
        assert finished == []
        assert failed[0][1] == f"{failure} failed"
        assert failed[0][0]["requires_recovery"] == (
            failure not in ("export", "preflight")
        )
        assert failed[0][0]["checkout_completed"] == (failure == "rebuild")
        assert not project.annotations_dir.exists()
        assert not project.media_dir.exists()
    else:
        assert failed == []
        assert finished == [1]
        assert requests[1] == (
            "checkout_commit" if detached else "checkout_branch",
            {"commit_id": "target"} if detached else {"name": "target"},
        )
        assert rebuilt == [(tmp_path / "project_index.sqlite", tmp_path / "metadata")]
        assert project.annotations_dir.is_dir()
        assert project.media_dir.is_dir()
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
            runtime_jobs=SimpleNamespace(begin_operation=begin)
        ),
        _checkout_finished=lambda project, generation: finished.append(True),
        _checkout_failed=lambda *args: pytest.fail("Rebuild retry failed"),
    )
    MainWindowController._submit_checkout(
        fake,
        SimpleNamespace(
            path=tmp_path,
            validate_project_descriptor=lambda: 2,
            upgrade_pending=False,
        ),
        None,
        False,
        1,
    )
    assert finished == [True]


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
        callbacks["on_finished"]({})

    def local(task, **callbacks):
        try:
            if isinstance(task, module.ProjectIndexArchiveWorker):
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

    MainWindowController._submit_checkout(fake, project, "future", False, 1)

    assert len(failures) == 1
    assert "version 999" in failures[0]
    assert project.index_path.read_bytes() == before


@pytest.mark.parametrize("consent", [False, True])
def test_old_checkout_requires_upgrade_and_reminds_user_to_commit(
    tmp_path, monkeypatch, consent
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
            project.project_descriptor_path.write_bytes(b'{"version":1}\n')
            (project.metadata_dir / "manifest.jsonl").unlink()
        callbacks["on_finished"]({})

    def local(task, **callbacks):
        if isinstance(task, module.ProjectIndexArchiveWorker):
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
        _checkout_finished=lambda *args: completed.append(True),
        _checkout_failed=lambda _project, _generation, state, message: failures.append(
            (dict(state), message)
        ),
    )

    MainWindowController._submit_checkout(fake, project, "historical", False, 1)

    assert prompts == ["Upgrade Historical Project"]
    if consent:
        assert completed == [True]
        assert failures == []
        assert project.validate_project_descriptor() == 2
        assert not project.upgrade_pending
        assert "Commit" in notices[0]
    else:
        assert completed == []
        assert failures[0][0]["requires_recovery"]
        assert "declined" in failures[0][1]
        assert project.validate_project_descriptor() == 1
        assert notices == []
