import subprocess
import sys

import pytest
from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication

from visverity.oxen.oxen_manager import OxenManager


def _wait_until(predicate, timeout=10000):
    if predicate():
        return
    loop = QEventLoop()
    poll = QTimer()
    poll.setInterval(5)
    poll.timeout.connect(lambda: loop.quit() if predicate() else None)
    deadline = QTimer()
    deadline.setSingleShot(True)
    deadline.timeout.connect(loop.quit)
    poll.start()
    deadline.start(timeout)
    loop.exec()
    poll.stop()
    deadline.stop()
    assert predicate(), "Timed out waiting for manager process state"


@pytest.fixture
def manager_factory():
    app = QApplication.instance() or QApplication([])
    managers = []

    def create(script=None, command=None):
        worker_command = command or (
            (sys.executable, ("-u", "-c", script)) if script is not None else None
        )
        manager = OxenManager(worker_command=worker_command)
        managers.append(manager)
        return manager

    yield create
    for manager in managers:
        manager.stop_worker()
        _wait_until(lambda: manager._process_ended)
        manager.deleteLater()
    app.processEvents()


def _echo_script(response="{'id': request['id'], 'type': 'result', 'result': {}}"):
    return "\n".join(
        [
            "import json, sys",
            "print(json.dumps({'type': 'ready', 'protocol_version': 1}), flush=True)",
            "for line in sys.stdin:",
            "    request = json.loads(line)",
            f"    print(json.dumps({response}), flush=True)",
        ]
    )


def test_default_launch_passes_child_environment(manager_factory, monkeypatch):
    from PySide6.QtCore import QProcessEnvironment
    from visverity.oxen import oxen_manager as module

    calls = []

    def launch(worker_module):
        calls.append(worker_module)
        environment = QProcessEnvironment.systemEnvironment()
        environment.insert("BRIEFCASE_MAIN_MODULE", worker_module)
        script = (
            "import os\n"
            "assert os.environ['BRIEFCASE_MAIN_MODULE'] == "
            "'visverity.oxen.oxen_process_worker'\n"
        ) + _echo_script()
        return sys.executable, ("-u", "-c", script), environment

    monkeypatch.setattr(module, "build_worker_launch_config", launch)
    manager = manager_factory()
    finished = []
    manager.requestFinished.connect(lambda *args: finished.append(args))
    manager.submit_request("refresh")
    _wait_until(lambda: bool(finished))
    assert calls == ["visverity.oxen.oxen_process_worker"]
    manager.stop_worker()
    _wait_until(lambda: not manager.worker_running)


def test_unsupported_default_launch_does_not_create_process(
    manager_factory, monkeypatch
):
    from visverity.oxen import oxen_manager as module

    def launch(worker_module):
        raise RuntimeError("Unsupported worker package")

    monkeypatch.setattr(module, "build_worker_launch_config", launch)
    manager = manager_factory()
    with pytest.raises(RuntimeError, match="Unsupported worker package"):
        manager.submit_request("refresh")
    assert not manager.worker_running
    assert not manager.busy
    assert manager._process is None


def test_real_worker_serializes_queued_requests_without_native_parent_access(
    manager_factory, tmp_path, monkeypatch
):
    from visverity.oxen import oxen_manager as module

    monkeypatch.setattr(
        module.oxen,
        "Repo",
        lambda *args, **kwargs: pytest.fail("Parent must not construct Repo"),
    )
    manager = manager_factory()
    finished, failed, output, busy = [], [], [], []
    manager.requestFinished.connect(lambda *args: finished.append(args))
    manager.requestFailed.connect(lambda *args: failed.append(args))
    manager.outputReceived.connect(output.append)
    manager.busyChanged.connect(busy.append)
    target = tmp_path / "file.txt"
    target.write_text("committed through manager")
    ids = [
        manager.submit_request("init", {"path": str(tmp_path)}),
        manager.submit_request("add", {"path": str(target)}),
        manager.submit_request("commit", {"message": "Process manager commit"}),
        manager.submit_request("refresh", {"include_history": True}),
    ]
    assert finished == []
    _wait_until(lambda: len(finished) + len(failed) == 4)
    assert failed == []
    assert [item[0] for item in finished] == ids
    assert [item[1] for item in finished] == ["init", "add", "commit", "refresh"]
    assert finished[-1][2]["history"].commits[0].message == "Process manager commit"
    assert manager.active_repo_path == tmp_path.resolve()
    assert not hasattr(manager, "repo")
    assert busy == [True, False]
    assert "oxen added" in "".join(output)
    manager.submit_request("close")
    _wait_until(lambda: len(finished) == 5)
    assert manager.active_repo_path is None


def test_project_initial_commit_tracks_oxenignore_through_manager(
    manager_factory, tmp_path
):
    from types import SimpleNamespace

    from visverity.projects.project import Project
    from visverity.projects.project_controller import ProjectController

    manager = manager_factory()
    project = Project.create(tmp_path / "project")
    contents = project.oxenignore_path.read_text()
    controller = ProjectController(SimpleNamespace(oxen_manager=manager))
    activated, failed, finished = [], [], []
    controller._activate_project = activated.append
    controller._lifecycle_failed = failed.append
    manager.requestFinished.connect(lambda *args: finished.append(args))

    controller._create_initial_oxen_commit(project)
    _wait_until(lambda: bool(activated or failed))
    assert failed == []
    assert activated == [project]
    manager.submit_request("refresh", {"include_history": True})
    _wait_until(lambda: finished[-1][1] == "refresh")
    commits = finished[-1][2]["history"].commits
    assert len(commits) == 1
    assert commits[0].message == "Initial project commit."
    assert project.oxenignore_path.read_text() == contents
    project.oxenignore_path.write_text("changed\n")
    manager.submit_request("read_oxen_snapshot")
    _wait_until(lambda: finished[-1][1] == "read_oxen_snapshot")
    assert (".oxenignore", "M") in finished[-1][2]["snapshot"].unstaged
    manager.submit_request(
        "discard_changes", {"rel_path": ".oxenignore", "letter": "M"}
    )
    _wait_until(lambda: finished[-1][1] == "discard_changes")
    assert project.oxenignore_path.read_text() == contents


def test_close_releases_native_locks_before_completion(manager_factory, tmp_path):
    manager = manager_factory()
    finished, failed = [], []
    manager.requestFinished.connect(lambda *args: finished.append(args))
    manager.requestFailed.connect(lambda *args: failed.append(args))
    target = tmp_path / "base.txt"
    target.write_text("base")
    manager.submit_request("init", {"path": str(tmp_path)})
    manager.submit_request("add", {"path": str(target)})
    manager.submit_request("commit", {"message": "base"})
    manager.submit_request("refresh", {"include_history": True})
    manager.submit_request("close")
    _wait_until(lambda: len(finished) + len(failed) == 5)
    assert failed == []
    assert not manager.worker_running
    assert not manager.repository_ready
    assert manager.active_repo_path is None

    verification = subprocess.run(
        [
            sys.executable,
            "-c",
            "\n".join(
                [
                    "import sys",
                    "from pathlib import Path",
                    "from oxen import Repo",
                    "root = Path(sys.argv[1])",
                    "repo = Repo(str(root))",
                    "assert len(repo.log()) == 1",
                    "target = root / 'external.txt'",
                    "target.write_text('external change')",
                    "repo.add(str(target))",
                    "assert 'external.txt' in [str(path) for path in repo.status().added_files()]",
                    "repo.commit('external commit')",
                    "assert repo.log()[0].message == 'external commit'",
                ]
            ),
            str(tmp_path),
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert verification.returncode == 0, verification.stdout + verification.stderr
    manager.submit_request("open", {"path": str(tmp_path)})
    manager.submit_request("log")
    _wait_until(lambda: len(finished) + len(failed) == 7)
    assert failed == []
    assert finished[-1][2]["commits"][0].message == "external commit"


def test_active_path_changes_only_after_success_and_survives_failed_open(
    manager_factory, tmp_path
):
    manager = manager_factory()
    results, errors = [], []
    manager.requestFinished.connect(lambda *args: results.append(args))
    manager.requestFailed.connect(lambda *args: errors.append(args))
    manager.submit_request("init", {"path": str(tmp_path)})
    assert manager.active_repo_path is None
    _wait_until(lambda: len(results) == 1)
    manager.submit_request("open", {"path": str(tmp_path / "missing")})
    _wait_until(lambda: len(errors) == 1)
    assert manager.active_repo_path == tmp_path.resolve()
    assert errors[0][2]["code"] == "repository_initialization_failed"
    manager.submit_request("close")
    _wait_until(lambda: len(results) == 2)
    assert manager.active_repo_path is None


def test_stop_drains_requests_before_worker_exit(manager_factory):
    manager = manager_factory(_echo_script())
    finished, stopped = [], []
    manager.requestFinished.connect(lambda *args: finished.append(args))
    manager.workerStopped.connect(lambda: stopped.append(True))
    ids = [manager.submit_request("close") for _ in range(3)]
    manager.stop_worker()
    with pytest.raises(RuntimeError, match="previous worker"):
        manager.submit_request("close")
    _wait_until(lambda: bool(stopped))
    assert [item[0] for item in finished] == ids
    assert not manager.busy
    assert not manager.worker_ready


def test_worker_start_failure_fails_each_request_once(manager_factory, tmp_path):
    manager = manager_factory(command=(str(tmp_path / "missing-python"), ()))
    failures, stopped = [], []
    manager.requestFailed.connect(lambda *args: failures.append(args))
    manager.workerStopped.connect(lambda: stopped.append(True))
    ids = [manager.submit_request("close"), manager.submit_request("close")]
    _wait_until(lambda: bool(stopped))
    assert [item[0] for item in failures] == ids
    assert all(item[2]["code"] == "worker_startup_failed" for item in failures)
    assert not manager.busy


def test_crash_retains_active_path_and_never_replays_mutations(
    manager_factory, tmp_path
):
    script = "\n".join(
        [
            "import json, os, sys",
            "print(json.dumps({'type': 'ready', 'protocol_version': 1}), flush=True)",
            "for line in sys.stdin:",
            "    request = json.loads(line)",
            "    if request['action'] == 'commit': os._exit(7)",
            "    print(json.dumps({'id': request['id'], 'type': 'result', 'result': {}}), flush=True)",
        ]
    )
    manager = manager_factory(script)
    finished, failed, stopped = [], [], []
    manager.requestFinished.connect(lambda *args: finished.append(args))
    manager.requestFailed.connect(lambda *args: failed.append(args))
    manager.workerStopped.connect(lambda: stopped.append(True))
    manager.submit_request("open", {"path": str(tmp_path)})
    _wait_until(lambda: len(finished) == 1)
    mutation = manager.submit_request("commit", {"message": "unknown outcome"})
    queued = manager.submit_request("stage", {"paths": ["not-executed.txt"]})
    _wait_until(lambda: bool(stopped))
    assert [item[0] for item in failed] == [mutation, queued]
    assert "unknown" in failed[0][2]["details"]
    assert failed[1][2]["details"] == "Request was not executed."
    assert manager.active_repo_path == tmp_path.resolve()
    manager.start_worker()
    _wait_until(lambda: manager.worker_ready)
    assert len(finished) == 1
    assert len(failed) == 2
    reopened = manager.submit_request("open", {"path": str(manager.active_repo_path)})
    _wait_until(lambda: len(finished) == 2)
    assert reopened > queued


@pytest.mark.parametrize(
    "frame",
    [
        "not json",
        "[]",
        '{"type":"ready","protocol_version":2}',
        '{"type":"ready","protocol_version":true}',
    ],
)
def test_invalid_startup_protocol_fails_pending_request(manager_factory, frame):
    manager = manager_factory(
        f"import sys\nprint({frame!r}, flush=True)\nsys.stdin.read()"
    )
    failed = []
    manager.requestFailed.connect(lambda *args: failed.append(args))
    manager.submit_request("close")
    _wait_until(lambda: manager._process_ended)
    assert len(failed) == 1
    assert failed[0][2]["code"] == "worker_protocol_error"


@pytest.mark.parametrize(
    "response",
    [
        "{'id': request['id'] + 1, 'type': 'result', 'result': {}}",
        "{'id': request['id'], 'type': 'result', 'result': []}",
        "{'id': request['id'], 'type': 'error', 'error': {'message': 'incomplete'}}",
        "{'id': request['id'], 'type': 'result', 'result': {'snapshot': {}}}",
    ],
)
def test_invalid_response_fails_active_and_queued_requests_once(
    manager_factory, response
):
    manager = manager_factory(_echo_script(response))
    failed = []
    manager.requestFailed.connect(lambda *args: failed.append(args))
    ids = [manager.submit_request("close"), manager.submit_request("close")]
    _wait_until(lambda: manager._process_ended)
    assert [item[0] for item in failed] == ids
    assert all(item[2]["code"] == "worker_protocol_error" for item in failed)


def test_worker_startup_timeout(manager_factory):
    manager = manager_factory("import sys\nsys.stdin.read()")
    manager._startup_timer.setInterval(50)
    failed = []
    manager.requestFailed.connect(lambda *args: failed.append(args))
    manager.submit_request("close")
    _wait_until(lambda: manager._process_ended)
    assert len(failed) == 1
    assert failed[0][2]["code"] == "worker_startup_failed"


def test_manager_named_methods_only_submit_process_requests(
    manager_factory, monkeypatch, tmp_path
):
    manager = manager_factory(_echo_script())
    finished = []
    manager.requestFinished.connect(lambda *args: finished.append(args))
    ids = [manager.init(tmp_path), manager.open(tmp_path), manager.close()]
    assert finished == []
    _wait_until(lambda: len(finished) == 3)
    assert [item[0] for item in finished] == ids
    assert not hasattr(manager, "repo")
    assert not hasattr(manager, "_repo")


def test_fragmented_utf8_and_large_response_are_reassembled(manager_factory):
    script = "\n".join(
        [
            "import json, os, sys",
            "print(json.dumps({'type': 'ready', 'protocol_version': 1}), flush=True)",
            "for line in sys.stdin:",
            "    request = json.loads(line)",
            "    raw = (json.dumps({'id': request['id'], 'type': 'result', 'result': {'text': '\\u00e9' * 70000}}, ensure_ascii=False) + '\\n').encode('utf-8')",
            "    for offset in range(0, len(raw), 4095):",
            "        os.write(1, raw[offset:offset+4095])",
        ]
    )
    manager = manager_factory(script)
    finished = []
    manager.requestFinished.connect(lambda *args: finished.append(args))
    manager.submit_request("close")
    _wait_until(lambda: bool(finished))
    assert finished[0][2] == {"text": "\u00e9" * 70000}


def test_partial_response_on_exit_fails_without_losing_cached_path(
    manager_factory, tmp_path
):
    script = "\n".join(
        [
            "import json, sys",
            "print(json.dumps({'type': 'ready', 'protocol_version': 1}), flush=True)",
            "for line in sys.stdin:",
            "    request = json.loads(line)",
            "    if request['action'] == 'open':",
            "        print(json.dumps({'id': request['id'], 'type': 'result', 'result': {}}), flush=True)",
            "    else:",
            "        sys.stdout.write('{\\\"id\\\":')",
            "        sys.stdout.flush()",
            "        break",
        ]
    )
    manager = manager_factory(script)
    finished, failed = [], []
    manager.requestFinished.connect(lambda *args: finished.append(args))
    manager.requestFailed.connect(lambda *args: failed.append(args))
    manager.submit_request("open", {"path": str(tmp_path)})
    _wait_until(lambda: len(finished) == 1)
    manager.submit_request("refresh", {"include_history": False})
    _wait_until(lambda: manager._process_ended)
    assert len(failed) == 1
    assert failed[0][2]["code"] == "worker_protocol_error"
    assert manager.active_repo_path == tmp_path.resolve()


def test_nonfinite_json_result_is_protocol_error(manager_factory):
    manager = manager_factory(
        _echo_script(
            "{'id': request['id'], 'type': 'result', 'result': {'value': float('nan')}}"
        )
    )
    failed = []
    manager.requestFailed.connect(lambda *args: failed.append(args))
    manager.submit_request("close")
    _wait_until(lambda: manager._process_ended)
    assert len(failed) == 1
    assert failed[0][2]["code"] == "worker_protocol_error"


def test_request_payload_is_copied_before_queueing(manager_factory):
    manager = manager_factory(
        _echo_script(
            "{'id': request['id'], 'type': 'result', 'result': request['data']}"
        )
    )
    finished = []
    manager.requestFinished.connect(lambda *args: finished.append(args))
    data = {"paths": ["original.txt"]}
    manager.submit_request("echo", data)
    data["paths"].append("later.txt")
    _wait_until(lambda: bool(finished))
    assert finished[0][2] == {"paths": ("original.txt",)}


def test_worker_calls_must_use_manager_thread(manager_factory):
    from concurrent.futures import ThreadPoolExecutor

    manager = manager_factory(_echo_script())
    with ThreadPoolExecutor(max_workers=1) as pool:
        with pytest.raises(RuntimeError, match="Qt thread"):
            pool.submit(manager.submit_request, "close").result(timeout=5)
    assert manager._process is None


def test_real_worker_can_be_restarted_and_explicitly_reopen_cached_repository(
    manager_factory, tmp_path
):
    manager = manager_factory()
    finished, failed, stopped, worker_errors = [], [], [], []
    manager.requestFinished.connect(lambda *args: finished.append(args))
    manager.requestFailed.connect(lambda *args: failed.append(args))
    manager.workerStopped.connect(lambda: stopped.append(True))
    manager.workerFailed.connect(worker_errors.append)
    target = tmp_path / "file.txt"
    target.write_text("committed")
    manager.submit_request("init", {"path": str(tmp_path)})
    manager.submit_request("add", {"path": str(target)})
    manager.submit_request("commit", {"message": "before crash"})
    _wait_until(lambda: len(finished) + len(failed) == 3)
    assert failed == []
    assert manager._process is not None
    manager._process.kill()
    _wait_until(lambda: len(stopped) == 1)
    assert len(worker_errors) == 1
    assert worker_errors[0]["code"] == "worker_failed"
    assert manager.active_repo_path == tmp_path.resolve()
    assert not manager.worker_ready
    manager.start_worker()
    _wait_until(lambda: manager.worker_ready)
    assert len(finished) == 3
    manager.submit_request("open", {"path": str(manager.active_repo_path)})
    manager.submit_request("refresh", {"include_history": True})
    _wait_until(lambda: len(finished) + len(failed) == 5)
    assert failed == []
    assert finished[-1][2]["history"].commits[0].message == "before crash"


def test_failed_close_does_not_clear_recovery_path(manager_factory, tmp_path):
    script = "\n".join(
        [
            "import json, sys",
            "print(json.dumps({'type': 'ready', 'protocol_version': 1}), flush=True)",
            "for line in sys.stdin:",
            "    request = json.loads(line)",
            "    if request['action'] == 'close':",
            "        response = {'id': request['id'], 'type': 'error', 'error': {'code': 'operation_failed', 'title': 'close', 'message': 'failed', 'details': ''}}",
            "    else:",
            "        response = {'id': request['id'], 'type': 'result', 'result': {}}",
            "    print(json.dumps(response), flush=True)",
        ]
    )
    manager = manager_factory(script)
    finished, failed = [], []
    manager.requestFinished.connect(lambda *args: finished.append(args))
    manager.requestFailed.connect(lambda *args: failed.append(args))
    manager.submit_request("open", {"path": str(tmp_path)})
    _wait_until(lambda: len(finished) == 1)
    manager.submit_request("close")
    _wait_until(lambda: len(failed) == 1)
    assert manager.active_repo_path == tmp_path.resolve()


def test_request_callbacks_are_correlated_and_removed_before_completion(
    manager_factory,
):
    manager = manager_factory(
        _echo_script(
            "{'id': request['id'], 'type': 'result', 'result': request['data']}"
        )
    )
    completed, failed = [], []

    def finished(payload):
        assert not manager._request_callbacks
        completed.append(payload)

    request_id = manager.request(
        "echo", {"answer": 42}, on_finished=finished, on_failed=failed.append
    )
    assert completed == []
    assert request_id in manager._request_callbacks
    manager.requestFinished.emit(request_id + 100, "echo", {})
    assert completed == []
    _wait_until(lambda: bool(completed or failed))
    assert completed == [{"answer": 42}]
    assert failed == []
    manager.requestFinished.emit(request_id, "echo", {"answer": "duplicate"})
    assert completed == [{"answer": 42}]


def test_request_callbacks_handle_submission_and_response_errors(
    manager_factory, tmp_path
):
    manager = manager_factory()
    completed, failed = [], []
    manager.request(
        "open",
        {"path": str(tmp_path / "missing")},
        on_finished=completed.append,
        on_failed=failed.append,
    )
    _wait_until(lambda: bool(failed))
    assert completed == []
    assert "Could not set up" in failed[0]
    assert not manager._request_callbacks
    manager.stop_worker()
    assert (
        manager.request("close", on_finished=completed.append, on_failed=failed.append)
        is None
    )
    assert len(failed) == 2
    assert not manager._request_callbacks


def test_request_callback_exception_fails_consumer_without_breaking_transport(
    manager_factory,
):
    manager = manager_factory(_echo_script())
    failed, completed = [], []

    def fail(payload):
        raise RuntimeError("could not apply result")

    manager.request("echo", on_finished=fail, on_failed=failed.append)
    _wait_until(lambda: bool(failed))
    assert failed == ["could not apply result"]
    assert manager.worker_ready
    manager.request("echo", on_finished=completed.append, on_failed=failed.append)
    _wait_until(lambda: bool(completed))
    assert completed == [{}]
    assert not manager._request_callbacks


def test_request_callbacks_are_cleared_on_crash_without_replay(manager_factory):
    script = "\n".join(
        [
            "import json, os, sys",
            "print(json.dumps({'type': 'ready', 'protocol_version': 1}), flush=True)",
            "sys.stdin.readline()",
            "os._exit(7)",
        ]
    )
    manager = manager_factory(script)
    completed, failed = [], []
    manager.request(
        "commit",
        {"message": "unknown"},
        on_finished=completed.append,
        on_failed=failed.append,
    )
    manager.request(
        "stage",
        {"paths": ["not-run"]},
        on_finished=completed.append,
        on_failed=failed.append,
    )
    _wait_until(lambda: manager._process_ended)
    assert completed == []
    assert len(failed) == 2
    assert "unknown" in failed[0]
    assert "not executed" in failed[1]
    assert not manager._request_callbacks


def test_request_output_is_forwarded_before_completion(manager_factory):
    script = "\n".join(
        [
            "import json, sys",
            "print(json.dumps({'type': 'ready', 'protocol_version': 1}), flush=True)",
            "for line in sys.stdin:",
            "    request = json.loads(line)",
            "    print('repository progress', file=sys.stderr, flush=True)",
            "    print(json.dumps({'id': request['id'], 'type': 'result', 'result': {}}), flush=True)",
        ]
    )
    manager = manager_factory(script)
    completed, failed, output = [], [], []

    def finished(payload):
        assert "repository progress" in "".join(output)
        completed.append(payload)

    manager.request(
        "close", on_finished=finished, on_failed=failed.append, on_output=output.append
    )
    _wait_until(lambda: bool(completed or failed))
    assert failed == []
    assert completed == [{}]


def test_project_lifecycle_publishes_only_after_worker_acknowledgement(
    manager_factory, tmp_path
):
    from types import SimpleNamespace
    from PySide6.QtWidgets import QMainWindow
    from visverity.projects.project import Project
    from visverity.projects.project_controller import ProjectController

    project = Project.create(tmp_path / "project")
    manager = manager_factory()
    initialized, errors = [], []
    manager.init(project.path, on_finished=initialized.append, on_failed=errors.append)
    _wait_until(lambda: bool(initialized or errors))
    assert errors == []
    window = QMainWindow()
    locks, recent = [], []
    window._set_project_operation_active = locks.append
    state = SimpleNamespace(
        project=SimpleNamespace(current_project=None),
        selection=SimpleNamespace(),
        display_name="Test",
        workspace_dataset_view=SimpleNamespace(
            set_provider=lambda value: None, set_writer=lambda value: None
        ),
    )
    services = SimpleNamespace(
        window=window,
        oxen_manager=manager,
        app_state=state,
        runtime_jobs=SimpleNamespace(active_jobs=lambda: []),
        recent_projects=SimpleNamespace(add_project=recent.append),
        annotation_sync=SimpleNamespace(clear_annotation_render_cache=lambda: None),
        undo_manager=SimpleNamespace(clear=lambda: None),
    )
    controller = ProjectController(services)
    controller.set_active_project(project)
    assert state.project.current_project is None
    assert locks == [True]
    _wait_until(lambda: state.project.current_project is project)
    assert locks == [True, False]
    assert recent == [project.path]
    controller.close_active_project()
    assert state.project.current_project is project
    _wait_until(lambda: state.project.current_project is None)
    assert manager.active_repo_path is None
    assert not manager.repository_ready
    window.deleteLater()


def test_import_staging_and_discard_reconciliation_use_one_process_owner(
    manager_factory, tmp_path
):
    from visverity.importers.base import ImportWorkerBase
    from visverity.importers.import_controller import _ImportJob
    from visverity.oxen.discard_reconciler import DiscardJob
    from visverity.projects.project import Project
    from visverity.services.runtime_jobs import RuntimeJobsService

    project = Project.create(tmp_path / "project")
    manager = manager_factory()
    initialized, failed = [], []
    manager.init(project.path, on_finished=initialized.append, on_failed=failed.append)
    _wait_until(lambda: bool(initialized or failed))
    assert failed == []

    class Import(ImportWorkerBase):
        def run(self):
            path = project.media_dir / "imported.png"
            path.write_bytes(b"image")
            index = project.get_index()
            index.upsert_media(rel_path="media/imported.png")
            index.close()
            self._complete_import(project, {"oxen_paths": ["media/imported.png"]})

    importer = Import()
    importer.stage_with_oxen = True
    service = RuntimeJobsService()
    imported = []
    service.submit_worker(
        worker=_ImportJob(importer, manager),
        category="import",
        on_finished=imported.append,
        on_failed=failed.append,
    )
    assert service.active_jobs()
    _wait_until(lambda: bool(imported or failed))
    assert failed == []
    assert imported[0]["oxen_staged"]
    assert not service.active_jobs()
    discarded = []
    service.submit_worker(
        worker=DiscardJob(manager, project, [["media/imported.png", "A"]]),
        category="oxen_discard",
        on_finished=discarded.append,
        on_failed=failed.append,
    )
    _wait_until(lambda: bool(discarded or failed))
    assert failed == []
    assert discarded == [{"media_set_changed": True}]
    assert not service.active_jobs()
    assert not (project.media_dir / "imported.png").exists()
    index = project.get_index()
    try:
        assert index.find_media_by_rel_path("media/imported.png") is None
    finally:
        index.close()


def test_window_close_drains_signal_jobs_before_stopping_worker(manager_factory):
    from types import SimpleNamespace
    from PySide6.QtWidgets import QMainWindow
    from visverity.services.runtime_jobs import RuntimeJobsService, SignalWorker
    from visverity.ui.main_window.main_window_controller import MainWindowController

    manager = manager_factory()
    manager.start_worker()
    _wait_until(lambda: manager.worker_ready)
    service = RuntimeJobsService()
    prepared = []
    window = QMainWindow()
    window.ui = SimpleNamespace(
        mediaDockWidget=SimpleNamespace(
            oxen_controller=SimpleNamespace(
                prepare_shutdown=lambda: prepared.append(True)
            ),
        )
    )
    window._app_state = SimpleNamespace(
        tool=SimpleNamespace(brush_size_px=10, eraser_size_px=10),
        sam=SimpleNamespace(sam_prompt=""),
    )
    services = SimpleNamespace(
        runtime_jobs=service,
        oxen_manager=manager,
        settings_controller=SimpleNamespace(
            save_window_settings=lambda *args: None, save_setting=lambda *args: None
        ),
        annotation_sync=SimpleNamespace(shutdown_annotation_cache_jobs=lambda: None),
        sam_manager=SimpleNamespace(begin_shutdown=lambda: None, shutdown=lambda: None),
        inference_service=SimpleNamespace(
            shutdown_pending=False, begin_shutdown=lambda: None, shutdown=lambda: None
        ),
        shutdown_runtime_jobs=lambda: None,
    )
    window._require_services = lambda: services
    window._confirm_close_with_unsaved_changes = lambda: True
    MainWindowController._wire_application_shutdown(window)

    class Job(SignalWorker):
        def run(self):
            QTimer.singleShot(100, lambda: self.finished.emit({}))

    finished = []
    service.submit_worker(
        worker=Job(cancelable=False),
        category="oxen_commit",
        on_finished=finished.append,
        on_failed=lambda message: pytest.fail(message),
    )
    window.show()
    assert not window.close()
    assert window.isVisible()
    assert manager.worker_running
    _wait_until(lambda: not window.isVisible() and not manager.worker_running)
    assert finished == [{}]
    assert prepared == [True]
    assert not service.active_jobs()
    assert manager._process.exitCode() == 0
    QApplication.instance().removeEventFilter(window._close_persistence_filter)
    window._close_persistence_filter.deleteLater()
    window.deleteLater()


def test_real_process_commit_and_checkout_jobs_keep_local_index_work_in_app(
    manager_factory, tmp_path
):
    from types import SimpleNamespace
    from PySide6.QtWidgets import QMainWindow
    from visverity.ui.main_window.main_window_controller import MainWindowController
    from visverity.projects.project import Project
    from visverity.services.runtime_jobs import RuntimeJobsService

    project = Project.create(tmp_path / "project")
    media = project.media_dir / "one.png"
    media.write_bytes(b"image")
    index = project.get_index()
    index.upsert_media(rel_path="media/one.png")
    index.close()
    manager = manager_factory()
    setup, errors = [], []
    manager.requestFinished.connect(lambda *args: setup.append(args))
    manager.requestFailed.connect(lambda *args: errors.append(args))
    manager.submit_request("init", {"path": str(project.path)})
    manager.submit_request("stage_all")
    manager.submit_request("commit", {"message": "initial"})
    _wait_until(lambda: len(setup) + len(errors) == 3)
    assert errors == []

    service = RuntimeJobsService()
    committed, failed = [], []
    window = QMainWindow()
    window._project_operation_active = False
    window._operation_generation = 0
    window._app_state = SimpleNamespace(
        project=SimpleNamespace(current_project=project)
    )
    window.annotation_view_controller = SimpleNamespace(
        flush_brush_session=lambda: None
    )
    window.ui = SimpleNamespace(
        mediaDockWidget=SimpleNamespace(
            oxen_controller=SimpleNamespace(_set_commit_in_flight=lambda active: None),
        )
    )
    services = SimpleNamespace(
        runtime_jobs=service,
        oxen_manager=manager,
        ui_state=SimpleNamespace(image_update_generation=0),
    )
    window._require_services = lambda: services
    window._set_project_operation_active = lambda active: setattr(
        window, "_project_operation_active", active
    )
    window._commit_finished = lambda project, generation, payload: (
        committed.append(payload),
        window._set_project_operation_active(False),
    )
    window._commit_failed = lambda project, generation, state, message: failed.append(
        message
    )
    MainWindowController._start_commit(window, "Exported metadata")
    assert service.active_jobs()
    _wait_until(lambda: bool(committed or failed))
    assert failed == []
    assert committed[0]["refresh_error"] == ""
    assert service.active_jobs() == []
    assert not hasattr(manager, "repo")

    index = project.get_index()
    index.upsert_media(rel_path="media/later.png")
    index.close()
    checked_out = []
    window._checkout_finished = lambda project, generation: checked_out.append(True)
    window._checkout_failed = lambda project, generation, state, message: failed.append(
        message
    )
    MainWindowController._submit_checkout(
        window, project, "main", False, window._operation_generation
    )
    _wait_until(lambda: bool(checked_out or failed))
    assert len(failed) == 1
    assert "Commit or discard all pending changes" in failed[0]
    assert checked_out == []
    assert service.active_jobs() == []
    index = project.get_index()
    try:
        assert index.find_media_by_rel_path("media/one.png") is not None
        assert index.find_media_by_rel_path("media/later.png") is not None
    finally:
        index.close()
    failed.clear()
    snapshots = []
    manager.request(
        "read_oxen_snapshot",
        on_finished=lambda payload: snapshots.append(payload["snapshot"]),
        on_failed=failed.append,
    )
    _wait_until(lambda: bool(snapshots or failed))
    assert failed == []
    metadata_paths = [
        path for path, _letter in snapshots[0].unstaged if path.startswith("metadata/")
    ]
    assert metadata_paths
    staged = []
    manager.request(
        "stage",
        {"paths": metadata_paths},
        on_finished=staged.append,
        on_failed=failed.append,
    )
    _wait_until(lambda: bool(staged or failed))
    assert failed == []
    MainWindowController._start_commit(window, "Preserve index-only changes")
    _wait_until(lambda: len(committed) == 2 or bool(failed))
    assert failed == []
    MainWindowController._submit_checkout(
        window, project, "main", False, window._operation_generation
    )
    _wait_until(lambda: bool(checked_out or failed))
    assert failed == []
    assert checked_out == [True]
    window.deleteLater()
