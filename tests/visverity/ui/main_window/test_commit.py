from pathlib import Path
from types import SimpleNamespace
import pytest
from visverity.services.runtime_jobs import SignalWorker

from visverity.oxen import oxen_controller as module
from visverity.oxen.oxen_controller import OxenController


def _window(tmp_path: Path):
    calls = []
    project = SimpleNamespace(
        path=tmp_path,
        write_block_reason=None,
        metadata_dir=tmp_path / "metadata",
        project_descriptor_path=tmp_path / ".visverity",
        oxenignore_path=tmp_path / ".oxenignore",
    )
    controller = SimpleNamespace(
        _set_commit_in_flight=lambda active: calls.append(("commit_active", active)),
        ui=SimpleNamespace(
            messageLineEdit=SimpleNamespace(clear=lambda: calls.append("clear_message"))
        ),
    )
    services = SimpleNamespace(
        runtime_jobs=SimpleNamespace(active_jobs=lambda: []),
        ui_state=SimpleNamespace(image_update_generation=3),
        oxen_manager=SimpleNamespace(repository_ready=True),
    )
    window = SimpleNamespace(
        _project_operation_active=False,
        _pending_revision=None,
        _operation_generation=0,
        _require_services=lambda: services,
        _app_state=SimpleNamespace(project=SimpleNamespace(current_project=project)),
        _set_commit_in_flight=lambda active: calls.append(("commit_active", active)),
        operationActiveRequested=SimpleNamespace(
            emit=lambda _project, _generation, active: calls.append(("locked", active))
        ),
        statusMessageRequested=SimpleNamespace(
            emit=lambda text, _timeout: calls.append(("status", text))
        ),
        ui=controller.ui,
        _request_revision_preparation=lambda *args: calls.append(("prepare", args)),
    )
    window._require_app_state = lambda: window._app_state
    services.window = window
    return window, project, services, calls


def test_commit_requests_project_preparation(tmp_path: Path, monkeypatch) -> None:
    window, project, services, calls = _window(tmp_path)
    OxenController._start_commit(window, "  Save changes  ")
    assert calls == [("prepare", (project, "commit", "Save changes"))]


def test_commit_rejects_competing_jobs_before_flushing_or_locking(
    tmp_path: Path, monkeypatch
) -> None:
    window, project, services, calls = _window(tmp_path)
    services.runtime_jobs.active_jobs = lambda: [object()]
    monkeypatch.setattr(module.QMessageBox, "information", lambda *args: None)

    OxenController._start_commit(window, "Save changes")

    assert calls == []


def test_commit_success_clears_message_and_unlocks_without_reloading_project(
    tmp_path: Path,
) -> None:
    window, project, services, calls = _window(tmp_path)
    OxenController._commit_finished(window, project, 0, {"message": "Save changes"})
    assert calls == [
        "clear_message",
        ("commit_active", False),
        ("locked", False),
        ("status", "Committed: Save changes"),
    ]


def test_commit_refresh_failure_is_reported_as_success_not_retry(
    tmp_path: Path, monkeypatch
) -> None:
    window, project, services, calls = _window(tmp_path)
    warnings = []
    monkeypatch.setattr(
        module.QMessageBox, "warning", lambda *args: warnings.append(args[2])
    )
    OxenController._commit_finished(
        window, project, 0, {"message": "Saved", "refresh_error": "Read failed"}
    )
    assert "clear_message" in calls
    assert "commit succeeded" in warnings[0]
    assert "Do not repeat" in warnings[0]


def test_commit_failure_retains_message_and_unlocks_project(
    tmp_path: Path, monkeypatch
) -> None:
    window, project, services, calls = _window(tmp_path)
    warnings = []
    monkeypatch.setattr(
        module.QMessageBox, "warning", lambda *args: warnings.append(args[2])
    )
    state = {"commit_started": True, "staging_started": True, "phase": "commit"}
    OxenController._commit_failed(window, project, 0, state, "Native commit error")
    assert calls == [("commit_active", False), ("locked", False)]
    assert "Verify repository history before retrying" in warnings[0]


def test_noop_commit_retains_message_and_reports_no_changes(tmp_path: Path) -> None:
    window, project, _services, calls = _window(tmp_path)
    OxenController._commit_finished(
        window, project, 0, {"message": "Draft", "no_changes": True}
    )
    assert calls == [
        ("commit_active", False),
        ("locked", False),
        (
            "status",
            "No changes to commit; project metadata is already up to date.",
        ),
    ]


@pytest.mark.parametrize("staged", [(), (("notes.txt", "M"),)])
def test_commit_after_export_checks_staged_changes_before_committing(tmp_path, staged):
    window, project, services, _calls = _window(tmp_path)
    operation = SignalWorker(cancelable=False)
    commands, finished, snapshots = [], [], []
    snapshot = SimpleNamespace(staged=staged, unstaged=())
    window._commit_finished = lambda _project, _generation, payload: finished.append(
        payload
    )
    window._commit_failed = lambda *_args: pytest.fail("Commit should not fail")

    def begin(**kwargs):
        operation.finished.connect(kwargs["on_finished"])
        operation.failed.connect(kwargs["on_failed"])
        return operation

    def request(action, data=None, **callbacks):
        commands.append(action)
        callbacks["on_finished"](
            {"snapshot": snapshot}
            if action in ("read_oxen_snapshot", "refresh")
            else {}
        )

    services.runtime_jobs.begin_operation = begin
    services.oxen_manager.request = request
    services.oxen_manager.oxenSnapshotChanged = SimpleNamespace(emit=snapshots.append)
    operation.run_local = lambda _task, **callbacks: callbacks["on_finished"]({})

    OxenController._submit_commit(window, project, 0, "Draft")

    assert finished == [
        {
            "message": "Draft",
            "refresh_error": "",
            **({"no_changes": True} if not staged else {}),
        }
    ]
    assert ("commit" in commands) == bool(staged)
    assert snapshots == [snapshot]


def test_stale_commit_completion_does_not_change_a_new_operation(
    tmp_path: Path,
) -> None:
    window, project, services, calls = _window(tmp_path)
    window._operation_generation = 2
    OxenController._commit_finished(window, project, 1, {})
    assert calls == []


def test_commit_completion_for_old_project_does_not_clear_new_message(
    tmp_path: Path,
) -> None:
    window, project, services, calls = _window(tmp_path)
    window._app_state.project.current_project = object()
    OxenController._commit_finished(window, project, 0, {"message": "Old project"})
    assert calls == [("commit_active", False), ("locked", False)]


@pytest.mark.parametrize(
    "failure", [None, "preflight", "export", "staging", "commit", "refresh"]
)
def test_commit_handler_sequences_phases_and_preserves_partial_success(
    tmp_path, monkeypatch, failure
):
    window, project, services, calls = _window(tmp_path)
    operation = SignalWorker(cancelable=False)
    commands, phases, finished, failed = [], [], [], []
    window._commit_finished = lambda project, generation, payload: finished.append(
        payload
    )
    window._commit_failed = lambda project, generation, state, message: failed.append(
        (dict(state), message)
    )

    def begin(**kwargs):
        operation.finished.connect(kwargs["on_finished"])
        operation.failed.connect(kwargs["on_failed"])
        return operation

    def request(action, data=None, **callbacks):
        commands.append((action, data))
        phase = {
            "ensure_no_merge": "preflight",
            "add": "staging",
            "read_oxen_snapshot": "snapshot",
            "stage": "staging",
            "commit": "commit",
            "refresh": "refresh",
        }[action]
        phases.append(phase)
        if failure == phase:
            callbacks["on_failed"](f"{phase} failed")
        else:
            callbacks["on_finished"](
                {"snapshot": SimpleNamespace(unstaged=(("notes.txt", "U"),))}
                if action == "read_oxen_snapshot"
                else {"snapshot": object()}
                if action == "refresh"
                else {}
            )

    def local(task, **callbacks):
        phases.append("export")
        callbacks["on_failed"]("export failed") if failure == "export" else callbacks[
            "on_finished"
        ]({})

    services.runtime_jobs.begin_operation = begin
    services.oxen_manager.request = request
    services.oxen_manager.oxenSnapshotChanged = SimpleNamespace(emit=lambda value: None)
    monkeypatch.setattr(module, "ProjectIndexArchiveWorker", lambda project: object())
    operation.run_local = local
    OxenController._submit_commit(window, project, 0, "Save changes")
    if failure in (None, "refresh"):
        assert failed == []
        assert finished == [
            {
                "message": "Save changes",
                "refresh_error": "refresh failed" if failure else "",
            }
        ]
        assert phases == [
            "preflight",
            "export",
            "staging",
            "staging",
            "staging",
            "snapshot",
            "staging",
            "commit",
            "refresh",
        ]
        assert sum(action == "commit" for action, data in commands) == 1
        assert commands[1:4] == [
            ("add", {"path": str(path)})
            for path in (
                project.project_descriptor_path,
                project.oxenignore_path,
                project.metadata_dir,
            )
        ]
        assert ("stage", {"paths": ["notes.txt"]}) in commands
    else:
        assert finished == []
        assert failed[0][1] == f"{failure} failed"
        assert failed[0][0]["phase"] == failure
        assert failed[0][0]["commit_started"] == (failure == "commit")
