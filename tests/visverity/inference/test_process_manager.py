from __future__ import annotations

import sys
import os
import json
import signal
import subprocess
from pathlib import Path

import numpy as np
import pytest
from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication

from visverity.inference import inference_process_manager
from visverity.inference.inference_process_manager import InferenceProcessManager
from visverity.inference.inference_service import InferenceService
from visverity.inference.protocol import (
    FileInput,
    InferRequest,
    InferenceProtocolError,
    WorkerRuntimeSpec,
)
from visverity.inference.inference_model_spec import (
    ResolvedArtifact,
    ResolvedArtifactBundle,
    ResolvedModelSpec,
)


def wait_until(predicate, timeout: int = 10000) -> None:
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
    assert predicate(), "Timed out waiting for inference worker"


def alternate_model(selection: tuple, model_id: str) -> tuple:
    return (model_id, *selection[1:])


def select_model(manager, selection: tuple) -> None:
    manager.select_model(ResolvedModelSpec(*selection))


def artifact_selection(
    model_id: str,
    variant_id: str,
    architecture_id: str,
    artifact_paths: dict[str, str],
    runtime: WorkerRuntimeSpec | None = None,
) -> tuple:
    return (
        model_id,
        variant_id,
        architecture_id,
        ResolvedArtifactBundle(
            "test-bundle",
            tuple(
                ResolvedArtifact(artifact_id, artifact_id, path)
                for artifact_id, path in artifact_paths.items()
            ),
        ),
        runtime or WorkerRuntimeSpec(),
        "onnxruntime",
    )


def echo_script(infer_action: str = "pass", load_action: str = "pass") -> str:
    return "\n".join(
        [
            "import json, sys, os",
            "from visverity.inference.protocol import ErrorResponse, InspectRequest, InspectResponse, InferResponse, LoadModelRequest, LoadResponse, ReadyResponse, UnloadModelRequest, UnloadModelResponse, request_from_dict",
            "token = os.environ.get('VISVERITY_INFERENCE_PROCESS_TOKEN', '')",
            "print(json.dumps(ReadyResponse(process_token=token).to_dict()), flush=True)",
            "for line in sys.stdin:",
            "    request = request_from_dict(json.loads(line))",
            "    if isinstance(request, LoadModelRequest):",
            f"        {load_action}",
            "        response = LoadResponse(request.id, request.process_token, request.inference_token)",
            "    elif isinstance(request, UnloadModelRequest):",
            "        response = UnloadModelResponse(request.id, request.process_token, request.inference_token)",
            "    elif isinstance(request, InspectRequest):",
            "        response = InspectResponse(request.id, request.process_token, request.inference_token, {'inputs': [{'name': 'image'}]})",
            "    else:",
            f"        {infer_action}",
            "        import numpy as np",
            "        from visverity.inference.shared_inference_output import SharedInferenceOutput",
            "        outputs = [SharedInferenceOutput.from_dict(SharedInferenceOutput.write(SharedInferenceOutput(directory=request.output_directory, request_id=request.id, name=name).to_dict(), array)) for name, array in (('masks', np.ones((1,2,2),dtype=np.uint8)), ('scores', np.array([0.75],dtype=np.float32)))]",
            "        response = InferResponse(request.id, request.process_token, outputs, request.inference_token)",
            "    print(json.dumps(response.to_dict()),flush=True)",
        ]
    )


@pytest.fixture
def manager_factory():
    app = QApplication.instance() or QApplication([])
    managers = []

    def create(script: str | None = None, **kwargs):
        kwargs.setdefault("switch_timeout_ms", 500)
        manager = InferenceProcessManager(
            stop_timeout_ms=100,
            **kwargs,
        )
        manager._worker_commands["onnx"] = (
            sys.executable,
            ("-u", "-c", script or echo_script()),
        )
        managers.append(manager)
        return manager

    yield create
    for manager in managers:
        manager.stop()
        wait_until(lambda: not manager.worker_running)
        manager.deleteLater()
    app.processEvents()


@pytest.mark.parametrize(
    "state, expected",
    [
        ("idle", True),
        ("starting", False),
        ("ready", True),
        ("busy", True),
        ("failed", True),
        ("loading", False),
        ("unloading", False),
        ("switching", False),
        ("stopping", False),
    ],
)
def test_can_select_model_reflects_worker_transition_state(
    state: str, expected: bool
) -> None:
    manager = InferenceProcessManager()
    manager._state = state
    assert manager.can_select_model() is expected
    manager._shutting_down = True
    assert manager.can_select_model() is False


@pytest.mark.parametrize("queue_second", [False, True])
def test_service_activity_tracks_loading_and_discarded_inference(
    session, media, tmp_path, queue_second
) -> None:
    app = QApplication.instance() or QApplication([])
    release_load = tmp_path / "release-load"
    release_inference = tmp_path / "release-inference"
    script = echo_script(
        f"while not os.path.exists({str(release_inference)!r}): __import__('time').sleep(0.005)",
        f"while not os.path.exists({str(release_load)!r}): __import__('time').sleep(0.005)",
    )
    service = InferenceService()
    manager = service.process_manager
    manager._worker_commands["onnx"] = (sys.executable, ("-u", "-c", script))
    client = service.create_client()
    activity = []
    service.activityChanged.connect(activity.append)
    try:
        assert (
            client.select_model(
                ResolvedModelSpec(*session), display_name="Example model"
            ).status
            == "loading"
        )
        assert service.active_work
        assert service.activity_description == "Loading Example model..."
        wait_until(lambda: manager.state == "loading")
        release_load.touch()
        wait_until(lambda: manager.state == "ready")
        assert activity == [True, False]
        assert service.activity_description == ""

        first = client.predict(media, {})
        assert service.active_work
        assert service.activity_description == "Running Example model inference..."
        client.cancel(first)
        assert service.active_work
        assert service.activity_description == "Running Example model inference..."
        if queue_second:
            client.predict(media, {})
            assert service.activity_description == "Running Example model inference..."
        release_inference.touch()
        wait_until(lambda: not service.active_work)
        assert activity == [True, False, True, False]
        assert service.activity_description == ""
    finally:
        client.close()
        service.shutdown()
        app.processEvents()


def test_activity_description_tracks_model_switch_during_inference(
    session, media, tmp_path
) -> None:
    app = QApplication.instance() or QApplication([])
    release_load = tmp_path / "release-load"
    release_inference = tmp_path / "release-inference"
    release_load.touch()
    script = echo_script(
        f"while not os.path.exists({str(release_inference)!r}): __import__('time').sleep(0.005)",
        f"while not os.path.exists({str(release_load)!r}): __import__('time').sleep(0.005)",
    )
    service = InferenceService()
    manager = service.process_manager
    manager._worker_commands["onnx"] = (sys.executable, ("-u", "-c", script))
    client = service.create_client()
    descriptions = []
    service.activityDescriptionChanged.connect(
        lambda: descriptions.append(service.activity_description)
    )
    try:
        client.select_model(ResolvedModelSpec(*session), display_name="First model")
        wait_until(lambda: manager.state == "ready")
        release_load.unlink()
        client.predict(media, {})
        target = ResolvedModelSpec(*alternate_model(session, "replacement"))
        client.select_model(target, display_name="Second model")
        assert service.activity_description == "Running First model inference..."
        release_inference.touch()
        wait_until(lambda: manager.state == "loading")
        assert service.activity_description == "Loading Second model..."
        release_load.touch()
        wait_until(lambda: manager.state == "ready")
        assert service.activity_description == ""
        assert "Running First model inference..." in descriptions
        assert "Loading Second model..." in descriptions
    finally:
        client.close()
        service.shutdown()
        app.processEvents()


def test_service_activity_clears_after_worker_failure(session) -> None:
    app = QApplication.instance() or QApplication([])
    service = InferenceService()
    manager = service.process_manager
    manager._worker_commands["onnx"] = ("/nonexistent/visverity-worker", ())
    activity = []
    service.activityChanged.connect(activity.append)
    try:
        service.create_client().select_model(ResolvedModelSpec(*session))
        wait_until(lambda: manager.state == "failed" and not service.active_work)
        assert activity == [True, False]
        assert service.activity_description == ""
    finally:
        service.shutdown()
        app.processEvents()


def test_activity_remains_visible_until_cancelled_load_stops(
    manager_factory, session, tmp_path
) -> None:
    release = tmp_path / "release-load"
    script = echo_script(
        load_action=f"while not os.path.exists({str(release)!r}): __import__('time').sleep(0.005)"
    )
    manager = manager_factory(script)
    activity = []
    manager.activityChanged.connect(activity.append)
    select_model(manager, session)
    wait_until(lambda: manager.state == "loading")
    manager.stop()
    assert manager.active_work
    wait_until(lambda: not manager.worker_running)
    assert not manager.active_work
    assert activity == [True, False]


def test_registered_module_preserves_launch_and_session_environment(
    manager_factory, session, monkeypatch, tmp_path
):
    from PySide6.QtCore import QProcessEnvironment
    from visverity.inference import inference_process_manager as module

    calls = []

    def launch(worker_module):
        calls.append(worker_module)
        environment = QProcessEnvironment.systemEnvironment()
        environment.insert("BRIEFCASE_MAIN_MODULE", worker_module)
        script = (
            "import os,pathlib\n"
            "assert os.environ['BRIEFCASE_MAIN_MODULE'] == "
            "'visverity.inference.inference_process_worker'\n"
            "directory = pathlib.Path(os.environ['VISVERITY_INFERENCE_SESSION_DIR'])\n"
            "assert (directory / '.owner').read_text() == "
            "os.environ['VISVERITY_INFERENCE_PROCESS_TOKEN']\n"
        ) + echo_script()
        return sys.executable, ("-u", "-c", script), environment

    monkeypatch.setattr(module, "build_worker_launch_config", launch)
    manager = manager_factory()
    manager._worker_commands["onnx"] = "visverity.inference.inference_process_worker"
    select_model(manager, session)
    wait_until(lambda: manager.state == "ready")
    assert calls == ["visverity.inference.inference_process_worker"]
    results = []
    manager.resultReady.connect(lambda *args: results.append(args))
    manager.predict(FileInput(str(tmp_path / "image.jpg")))
    wait_until(lambda: manager.state == "ready")
    assert len(results) == 1
    manager.stop()
    wait_until(lambda: not manager.worker_running)


def test_unsupported_module_launch_reports_failure(
    manager_factory, session, monkeypatch
):
    from visverity.inference import inference_process_manager as module

    def launch(worker_module):
        raise RuntimeError("Unsupported worker package")

    monkeypatch.setattr(module, "build_worker_launch_config", launch)
    manager = manager_factory()
    manager._worker_commands["onnx"] = "visverity.inference.inference_process_worker"
    failures = []
    manager.sessionFailed.connect(failures.append)
    select_model(manager, session)
    assert failures == ["Unsupported worker package"]
    assert manager.state == "failed"
    assert not manager.worker_running
    assert manager._session_directory is None


@pytest.fixture
def session(tmp_path):
    return (
        "test-sam2",
        "tiny",
        "sam2",
        ResolvedArtifactBundle(
            "test-bundle",
            (ResolvedArtifact("encoder", "encoder", str(tmp_path / "encoder")),),
        ),
        WorkerRuntimeSpec(),
        "onnxruntime",
    )


@pytest.fixture
def media(tmp_path):
    path = tmp_path / "image.png"
    path.write_bytes(b"image")
    return FileInput.from_path(path)


def test_inference_trace_covers_request_lifecycle(
    manager_factory, session, media, monkeypatch, caplog
) -> None:
    import logging

    monkeypatch.setenv("VISVERITY_PERFORMANCE_TRACE", "1")
    caplog.set_level(logging.INFO, logger="visverity.performance")
    manager = manager_factory()
    select_model(manager, session)
    wait_until(lambda: manager.state == "ready")
    results = []
    manager.resultReady.connect(lambda *args: results.append(args))
    request_id = manager.predict(media)
    wait_until(lambda: bool(results))
    events = [
        record.fields
        for record in caplog.records
        if record.name == "visverity.performance"
        and record.fields.get("request_id") == request_id
    ]
    assert [entry["event"] for entry in events] == [
        "inference.submitted",
        "inference.sent",
        "inference.response_received",
        "inference.output_read",
        "inference.completed",
    ]
    assert all(entry["worker_pid"] > 0 for entry in events)
    assert not events[-1]["discarded"]


def test_inspection_round_trip_uses_loaded_session(manager_factory, session) -> None:
    manager = manager_factory()
    results = []
    manager.inspectionReady.connect(
        lambda request_id, metadata: results.append((request_id, metadata))
    )
    select_model(manager, session)
    wait_until(lambda: manager.state == "ready")

    request_id = manager.inspect()
    wait_until(lambda: bool(results))

    assert results == [(request_id, {"inputs": [{"name": "image"}]})]
    assert manager.state == "ready"


def test_worker_crash_during_inspection_reports_request_failure(
    manager_factory, session
) -> None:
    script = echo_script().replace(
        "response = InspectResponse(request.id, request.process_token, request.inference_token, {'inputs': [{'name': 'image'}]})",
        "os._exit(9)",
    )
    manager = manager_factory(script)
    failures = []
    manager.requestFailed.connect(lambda *args: failures.append(args))
    select_model(manager, session)
    wait_until(lambda: manager.state == "ready")

    request_id = manager.inspect()
    wait_until(lambda: bool(failures))

    assert failures[0][0] == request_id
    assert "exited" in failures[0][1]


def test_cancelled_inspection_drains_before_pending_inference(
    manager_factory, session, media
) -> None:
    script = echo_script().replace(
        "response = InspectResponse(request.id, request.process_token, request.inference_token, {'inputs': [{'name': 'image'}]})",
        "sys.stdin.readline(); response = InspectResponse(request.id, request.process_token, request.inference_token, {'inputs': []})",
    )
    manager = manager_factory(script)
    inspected, results, failed = [], [], []
    manager.inspectionReady.connect(lambda *args: inspected.append(args))
    manager.resultReady.connect(lambda *args: results.append(args))
    manager.requestFailed.connect(lambda *args: failed.append(args))
    select_model(manager, session)
    wait_until(lambda: manager.state == "ready")
    request_id = manager.inspect()
    manager.cancel(request_id)
    assert manager.has_inference_work
    inference_id = manager.predict(media)
    assert manager._process is not None
    manager._process.write(b"continue\n")

    wait_until(lambda: bool(results))

    assert inspected == []
    assert [item[0] for item in failed] == [request_id]
    assert [item[0] for item in results] == [inference_id]
    assert manager.state == "ready"


def test_switch_during_inspection_discards_result_and_reloads(
    manager_factory, session
) -> None:
    script = echo_script().replace(
        "response = InspectResponse(request.id, request.process_token, request.inference_token, {'inputs': [{'name': 'image'}]})",
        "sys.stdin.readline(); response = InspectResponse(request.id, request.process_token, request.inference_token, {'inputs': []})",
    )
    manager = manager_factory(script)
    inspected = []
    manager.inspectionReady.connect(lambda *args: inspected.append(args))
    select_model(manager, session)
    wait_until(lambda: manager.state == "ready")
    manager.inspect()
    replacement = ResolvedModelSpec(*alternate_model(session, "replacement"))
    manager.select_model(replacement)
    assert manager._process is not None
    manager._process.write(b"continue\n")

    wait_until(
        lambda: manager.state == "ready" and manager.loaded_model_spec == replacement
    )

    assert inspected == []


def test_reuses_session_and_round_trips_shared_masks(
    manager_factory, session, media
) -> None:
    manager = manager_factory()
    ready, results = [], []
    manager.sessionReady.connect(
        lambda model_id, variant_id: ready.append((model_id, variant_id))
    )
    manager.resultReady.connect(lambda *args: results.append(args))
    select_model(manager, session)
    select_model(manager, session)
    wait_until(lambda: manager.state == "ready")
    pid = manager.process_id
    select_model(manager, session)
    request_id = manager.predict(media, {"points": [[1, 2, "pos"]]})
    wait_until(lambda: bool(results))
    assert ready == [(session[0], session[1])]
    assert manager.process_id == pid
    assert results[0][0] == request_id
    assert np.array_equal(results[0][1]["masks"], np.ones((1, 2, 2)))
    assert manager._active is None


def test_worker_result_does_not_require_masks(
    manager_factory, session, media, qtbot
) -> None:
    script = echo_script().replace(
        "(('masks', np.ones((1,2,2),dtype=np.uint8)), ('scores', np.array([0.75],dtype=np.float32)))",
        "(('labels', np.array([7], dtype=np.int64)),)",
    )
    manager = manager_factory(script)
    select_model(manager, session)
    wait_until(lambda: manager.state == "ready")
    with qtbot.waitSignal(manager.resultReady, timeout=1000) as delivered:
        request_id = manager.predict(media)
    assert delivered.args[0] == request_id
    assert set(delivered.args[1]) == {"labels"}
    assert np.array_equal(delivered.args[1]["labels"], [7])


def test_service_requires_explicit_takeover_and_reuses_loaded_model(
    qtbot, session
) -> None:
    from visverity.inference.inference_service import InferenceService

    service = InferenceService()
    manager = service.process_manager
    manager._worker_commands["onnx"] = (sys.executable, ("-u", "-c", echo_script()))
    first_owner, second_owner = service.create_client(), service.create_client()
    model = ResolvedModelSpec(*session)
    try:
        assert (
            first_owner.select_model(model, display_name="SAM Preview").status
            == "loading"
        )
        assert second_owner.select_model(model, takeover=True).status == "transitioning"
        qtbot.waitUntil(lambda: manager.state == "ready")
        pid = manager.process_id
        assert second_owner.select_model(model).status == "owned"
        assert second_owner.select_model(model, takeover=True).status == "ready"
        assert first_owner.select_model(model).status == "owned"
        assert manager.process_id == pid

        replacement = ResolvedModelSpec(*alternate_model(session, "replacement"))
        assert first_owner.select_model(replacement, takeover=True).status == "loading"
        qtbot.waitUntil(lambda: manager.state == "ready")
        assert manager.loaded_model_spec == replacement
        assert manager.process_id == pid
    finally:
        manager.shutdown()


def test_service_refuses_takeover_while_cancelled_inference_still_runs(
    qtbot, session, media
) -> None:
    from visverity.inference.inference_service import InferenceService, ModelSelection

    script = echo_script("sys.stdin.readline()")
    service = InferenceService()
    manager = service.process_manager
    manager._worker_commands["onnx"] = (sys.executable, ("-u", "-c", script))
    first_owner, second_owner = service.create_client(), service.create_client()
    model = ResolvedModelSpec(*session)
    try:
        first_owner.select_model(model, display_name="SAM Preview")
        qtbot.waitUntil(lambda: manager.state == "ready")
        request_id = first_owner.predict(media)
        first_owner.cancel(request_id)

        assert second_owner.select_model(model, takeover=True) == ModelSelection(
            "busy", "SAM Preview"
        )
        assert manager.state == "busy"
        assert manager._process is not None
        manager._process.write(b"continue\n")
        qtbot.waitUntil(lambda: manager.state == "ready")
        assert second_owner.select_model(model, takeover=True).status == "ready"
    finally:
        manager.shutdown()


def test_cancel_immediately_after_submit_keeps_worker(
    manager_factory, session, media
) -> None:
    manager = manager_factory()
    failed, results = [], []
    manager.requestFailed.connect(lambda *args: failed.append(args))
    manager.resultReady.connect(lambda *args: results.append(args))
    select_model(manager, session)
    wait_until(lambda: manager.state == "ready")
    pid = manager.process_id
    request_id = manager.predict(media, {})
    manager.cancel(request_id)
    QApplication.processEvents()
    assert len(failed) == 1 and failed[0][0] == request_id
    assert results == []
    assert manager.process_id == pid


def test_latest_pending_snapshot_wins(manager_factory, session, media) -> None:
    manager = manager_factory()
    results, failed = [], []
    manager.resultReady.connect(lambda *args: results.append(args))
    manager.requestFailed.connect(lambda *args: failed.append(args))
    select_model(manager, session)
    wait_until(lambda: manager.state == "ready")
    first = manager.predict(media, {"text": "first"})
    second = manager.predict(media, {"text": "second"})
    output_directory = manager._pending_inference_request.output_directory
    last = manager.predict(media, {"text": "last"})
    assert isinstance(manager._pending_inference_request, InferRequest)
    assert manager._pending_inference_request.id == last
    assert not list(Path(output_directory).glob(f"output-{second}-*.bin"))
    wait_until(lambda: bool(results))
    assert [item[0] for item in results] == [last]
    assert set(results[0][1]) == {"masks", "scores"}
    assert results[0][1]["masks"].shape == (1, 2, 2)
    assert results[0][1]["scores"] == [0.75]
    assert [item[0] for item in failed] == [first, second]


def test_switch_reuses_compatible_worker_and_rejects_selection_during_transition(
    manager_factory, session
) -> None:
    manager = manager_factory()
    ready, stopped = [], []
    manager.sessionReady.connect(
        lambda model_id, variant_id: ready.append((model_id, variant_id))
    )
    manager.sessionStopped.connect(lambda: stopped.append(manager.process_id))
    select_model(manager, session)
    wait_until(lambda: manager.state == "ready")
    process_id = manager.process_id
    previous_inference_token = manager._inference_token
    second = alternate_model(session, "second")
    third = alternate_model(session, "third")
    select_model(manager, second)
    assert manager.can_select_model() is False
    with pytest.raises(RuntimeError, match="unloading"):
        select_model(manager, third)
    wait_until(lambda: ready == [(session[0], session[1]), ("second", session[1])])
    assert stopped == []
    assert manager.process_id == process_id
    assert manager._inference_token != previous_inference_token


def test_switch_drains_and_discards_running_inference_before_reuse(
    manager_factory, session, media, tmp_path
) -> None:
    release = tmp_path / "release-inference"
    infer_action = (
        f"while not os.path.exists({str(release)!r}): __import__('time').sleep(0.005)"
    )
    manager = manager_factory(echo_script(infer_action))
    ready, results, failed = [], [], []
    manager.sessionReady.connect(
        lambda model_id, variant_id: ready.append((model_id, variant_id))
    )
    manager.resultReady.connect(lambda *args: results.append(args))
    manager.requestFailed.connect(lambda *args: failed.append(args))
    select_model(manager, session)
    wait_until(lambda: manager.state == "ready")
    process_id = manager.process_id
    previous_inference_token = manager._inference_token
    request_id = manager.predict(media, {})
    wait_until(lambda: manager.state == "busy")

    target = alternate_model(session, "replacement")
    select_model(manager, target)
    assert manager.state == "switching"
    with pytest.raises(RuntimeError, match="Select a model"):
        manager.predict(media, {})

    release.write_text("continue", encoding="ascii")
    wait_until(lambda: ready == [(session[0], session[1]), ("replacement", session[1])])
    assert manager.process_id == process_id
    assert manager._inference_token != previous_inference_token
    assert results == []
    assert any(failed_request_id == request_id for failed_request_id, _ in failed)


def test_switch_force_stops_worker_when_inference_exceeds_deadline(
    manager_factory, session, media
) -> None:
    script = echo_script("__import__('threading').Event().wait()")
    manager = manager_factory(script, switch_timeout_ms=100)
    ready = []
    activity = []
    manager.activityChanged.connect(activity.append)
    manager.sessionReady.connect(
        lambda model_id, variant_id: ready.append((model_id, variant_id))
    )
    select_model(manager, session)
    wait_until(lambda: manager.state == "ready")
    old_process_id = manager.process_id
    manager.predict(media, {})
    wait_until(lambda: manager.state == "busy")
    select_model(manager, alternate_model(session, "replacement"))

    wait_until(lambda: ready == [(session[0], session[1]), ("replacement", session[1])])
    assert manager.process_id != old_process_id
    assert manager._inference_token is not None
    assert activity == [True, False, True, False]


def test_switch_reloads_model_when_only_adapter_changes(
    manager_factory, session
) -> None:
    manager = manager_factory()
    select_model(manager, session)
    wait_until(lambda: manager.state == "ready")
    process_id = manager.process_id
    target = (*session[:-1], "test-other-adapter")

    select_model(manager, target)
    wait_until(
        lambda: (
            manager.state == "ready"
            and manager.loaded_model_spec == ResolvedModelSpec(*target)
        )
    )
    assert manager.process_id == process_id


def test_unregistered_backend_does_not_start_or_replace_worker(
    manager_factory, session, tmp_path
) -> None:
    manager = manager_factory()
    target = (
        *session[:4],
        WorkerRuntimeSpec("torch", str(tmp_path), "cpu"),
        "transformers",
    )
    another_manager = manager_factory()
    another_manager.register_worker_module("torch", "test.torch_worker")

    with pytest.raises(
        InferenceProtocolError,
        match="No inference worker registered for backend 'torch'",
    ):
        select_model(manager, target)
    assert manager.state == "idle"
    assert not manager.worker_running

    select_model(manager, session)
    wait_until(lambda: manager.state == "ready")
    process_id = manager.process_id
    with pytest.raises(
        InferenceProtocolError,
        match="No inference worker registered for backend 'torch'",
    ):
        select_model(manager, target)
    assert manager.state == "ready"
    assert manager.loaded_model_spec == ResolvedModelSpec(*session)
    assert manager.process_id == process_id


def test_switch_restarts_worker_when_runtime_changes(
    manager_factory, session, tmp_path
) -> None:
    manager = manager_factory()
    manager._worker_commands["torch"] = manager._worker_commands["onnx"]
    ready = []
    manager.sessionReady.connect(
        lambda model_id, variant_id: ready.append((model_id, variant_id))
    )
    select_model(manager, session)
    wait_until(lambda: manager.state == "ready")
    process_id = manager.process_id
    model_id, variant_id, architecture_id, artifacts, _runtime, _adapter_id = session
    target = (
        model_id,
        variant_id,
        architecture_id,
        artifacts,
        WorkerRuntimeSpec(backend="torch", runtime_path=str(tmp_path), device="cpu"),
        "transformers",
    )

    select_model(manager, target)
    wait_until(lambda: ready == [(model_id, variant_id), (model_id, variant_id)])
    assert manager.process_id != process_id
    assert manager._inference_token is not None


def test_unload_failure_restarts_worker_before_loading_target(
    manager_factory, session
) -> None:
    script = echo_script().replace(
        "response = UnloadModelResponse(request.id, request.process_token, request.inference_token)",
        "response = ErrorResponse(error='unload failed', id=request.id, process_token=request.process_token, inference_token=request.inference_token)",
    )
    manager = manager_factory(script)
    ready, failed = [], []
    manager.sessionReady.connect(
        lambda model_id, variant_id: ready.append((model_id, variant_id))
    )
    manager.sessionFailed.connect(failed.append)
    select_model(manager, session)
    wait_until(lambda: manager.state == "ready")
    old_process_id = manager.process_id

    target = alternate_model(session, "replacement")
    select_model(manager, target)
    wait_until(lambda: ready == [(session[0], session[1]), ("replacement", session[1])])

    assert manager.process_id != old_process_id
    assert failed == []


def test_crash_reclaims_active_buffer(manager_factory, session, media) -> None:
    manager = manager_factory(echo_script("os._exit(7)"))
    failed = []
    leases = []
    manager.stateChanged.connect(
        lambda state: (
            leases.append(manager._active.output_directory)
            if state == "busy" and isinstance(manager._active, InferRequest)
            else None
        )
    )
    manager.sessionFailed.connect(failed.append)
    select_model(manager, session)
    wait_until(lambda: manager.state == "ready")
    manager.predict(media, {})
    wait_until(lambda: not manager.worker_running)
    assert failed
    assert manager._active is None
    assert len(leases) == 1
    assert not Path(leases[0]).exists()


def test_startup_timeout(manager_factory, session, caplog) -> None:
    manager = manager_factory("import sys; sys.stdin.read()", startup_timeout_ms=50)
    failed = []
    manager.sessionFailed.connect(failed.append)
    select_model(manager, session)
    wait_until(lambda: bool(failed) and not manager.worker_running)
    assert "timed out" in failed[0]
    event = next(
        record
        for record in caplog.records
        if record.message.startswith("Inference worker session failed:")
    )
    assert event.fields["state"] == "starting"
    assert event.fields["worker_pid"] > 0


def test_model_load_uses_five_minute_deadline(manager_factory, session) -> None:
    manager = manager_factory(echo_script(load_action="sys.stdin.read()"))
    select_model(manager, session)
    wait_until(lambda: manager.state == "loading")
    assert manager._deadline.isActive()
    assert manager._deadline.interval() == 300000


def test_hard_stop_waits_for_exit_before_buffer_cleanup(
    manager_factory, session, media
) -> None:
    manager = manager_factory(echo_script("sys.stdin.read()"))
    select_model(manager, session)
    wait_until(lambda: manager.state == "ready")
    manager.predict(media, {})
    wait_until(lambda: manager.state == "busy")
    output_directory = Path(manager._active.output_directory)
    manager.stop()
    wait_until(lambda: not manager.worker_running)
    assert not output_directory.exists()


def test_stopped_worker_retries_temporarily_locked_output_directory(
    manager_factory, session, media, monkeypatch: pytest.MonkeyPatch
) -> None:
    manager = manager_factory(echo_script("sys.stdin.read()"))
    select_model(manager, session)
    wait_until(lambda: manager.state == "ready")
    manager.predict(media, {})
    wait_until(lambda: manager.state == "busy")
    directory = manager._session_directory
    assert directory is not None
    cleanup = directory.cleanup
    attempts = 0

    def temporarily_locked() -> None:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            assert manager.worker_running
            assert not manager.can_select_model()
            manager.stop()
            assert not manager._stop_timer.isActive()
            raise PermissionError("output file is still in use")
        cleanup()

    monkeypatch.setattr(directory, "cleanup", temporarily_locked)
    manager.stop()
    wait_until(lambda: not manager.worker_running)

    assert attempts == 2
    assert manager.state == "idle"
    assert not Path(directory.name).exists()


def test_stopped_worker_reports_persistent_output_cleanup_failure(
    manager_factory, session, media, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(inference_process_manager, "_CLEANUP_MAX_ATTEMPTS", 2)
    manager = manager_factory(echo_script("sys.stdin.read()"))
    failures: list[str] = []
    manager.sessionFailed.connect(failures.append)
    select_model(manager, session)
    wait_until(lambda: manager.state == "ready")
    manager.predict(media, {})
    wait_until(lambda: manager.state == "busy")
    directory = manager._session_directory
    assert directory is not None
    cleanup = directory.cleanup
    attempts = 0

    def locked() -> None:
        nonlocal attempts
        attempts += 1
        raise PermissionError("output file remains in use")

    monkeypatch.setattr(directory, "cleanup", locked)
    manager.stop()
    wait_until(lambda: not manager.worker_running)

    assert attempts == 2
    assert manager.state == "failed"
    assert len(failures) == 1
    assert directory.name in failures[0]
    assert Path(directory.name).exists()
    cleanup()


def test_running_cancellation_discards_result_without_restarting(
    manager_factory, session, media
) -> None:
    manager = manager_factory(echo_script("sys.stdin.readline()"))
    results, failed = [], []
    manager.resultReady.connect(lambda *args: results.append(args))
    manager.requestFailed.connect(lambda *args: failed.append(args))
    select_model(manager, session)
    wait_until(lambda: manager.state == "ready")
    pid = manager.process_id
    request_id = manager.predict(media, {})
    wait_until(lambda: manager.state == "busy")
    manager.cancel(request_id)
    manager._process.write(b"continue\n")
    wait_until(lambda: manager.state == "ready")
    assert results == []
    assert len(failed) == 1 and failed[0][0] == request_id
    assert manager.process_id == pid
    assert not list(
        Path(manager._session_directory.name).glob(f"output-{request_id}-*.bin")
    )


def test_invalid_worker_result_fails_session(manager_factory, session, media) -> None:
    script = echo_script().replace(
        "outputs, request.inference_token)",
        "outputs, request.inference_token + '-wrong')",
    )
    manager = manager_factory(script)
    failed = []
    manager.sessionFailed.connect(failed.append)
    select_model(manager, session)
    wait_until(lambda: manager.state == "ready")
    manager.predict(media, {})
    wait_until(lambda: bool(failed) and not manager.worker_running)
    assert "inference response" in failed[0]


def test_worker_output_outside_session_directory_fails_session(
    manager_factory, session, media, tmp_path
) -> None:
    outside_directory = tmp_path / "outside"
    outside_directory.mkdir()
    script = echo_script().replace(
        "directory=request.output_directory",
        f"directory={str(outside_directory)!r}",
    )
    manager = manager_factory(script)
    failed = []
    manager.sessionFailed.connect(failed.append)
    select_model(manager, session)
    wait_until(lambda: manager.state == "ready")
    manager.predict(media, {})
    wait_until(lambda: bool(failed) and not manager.worker_running)
    assert "outside the active request" in failed[0]
    for output_path in outside_directory.glob("output-*.bin"):
        output_path.unlink()


def test_changed_local_artifact_does_not_replace_same_named_session(
    manager_factory, tmp_path
) -> None:
    artifact = tmp_path / "encoder"
    artifact.write_bytes(b"first")
    selection = artifact_selection(
        "same-name", "default", "sam2", {"encoder": str(artifact)}
    )
    manager = manager_factory()
    ready = []
    manager.sessionReady.connect(
        lambda model_id, variant_id: ready.append((model_id, variant_id))
    )
    select_model(manager, selection)
    wait_until(lambda: manager.state == "ready")
    process_id = manager.process_id
    artifact.write_bytes(b"updated model")
    select_model(manager, selection)
    assert len(ready) == 1
    assert manager.process_id == process_id


def test_missing_worker_executable_fails_cleanly(session) -> None:
    app = QApplication.instance() or QApplication([])
    manager = InferenceProcessManager()
    manager._worker_commands["onnx"] = ("/missing/visverity-python", ())
    failed = []
    manager.sessionFailed.connect(failed.append)
    select_model(manager, session)
    wait_until(lambda: bool(failed) and not manager.worker_running)
    manager.shutdown()
    app.processEvents()


def test_failure_ignores_buffered_load_success(manager_factory, session) -> None:
    script = echo_script(
        load_action=(
            "print(json.dumps(ErrorResponse(error='load failed', id=request.id, "
            "process_token=request.process_token, inference_token=request.inference_token).to_dict()),flush=True)"
        )
    )
    manager = manager_factory(script)
    ready, failed = [], []
    manager.sessionReady.connect(
        lambda model_id, variant_id: ready.append((model_id, variant_id))
    )
    manager.sessionFailed.connect(failed.append)
    select_model(manager, session)
    wait_until(lambda: bool(failed) and not manager.worker_running)
    assert ready == []
    assert len(failed) == 1
    assert manager.state == "failed"
    assert manager._inference_token is None


def test_reselecting_model_during_load_does_not_restart_load(
    manager_factory, session, tmp_path
) -> None:
    release = tmp_path / "release-load"
    script = echo_script(
        load_action=(
            f"if request.model_spec.model_id == {session[0]!r}:\n"
            f"            while not os.path.exists({str(release)!r}):\n"
            "                __import__('time').sleep(0.005)"
        )
    )
    manager = manager_factory(script)
    ready = []
    manager.sessionReady.connect(
        lambda model_id, variant_id: ready.append((model_id, variant_id))
    )
    select_model(manager, session)
    wait_until(lambda: manager.state == "loading")
    active_request_id = manager._active.id
    assert manager.can_select_model() is False
    select_model(manager, session)
    assert manager._active.id == active_request_id
    with pytest.raises(RuntimeError, match="loading"):
        select_model(manager, alternate_model(session, "second"))
    release.write_text("continue", encoding="ascii")
    wait_until(lambda: ready == [(session[0], session[1])])
    assert manager.state == "ready"


def test_replacement_load_failure_does_not_restore_old_model(
    manager_factory, session
) -> None:
    script = echo_script(
        load_action=(
            "if request.model_spec.model_id == 'broken': "
            "print(json.dumps(ErrorResponse(error='replacement failed', id=request.id, "
            "process_token=request.process_token, inference_token=request.inference_token).to_dict()),flush=True); continue"
        )
    )
    manager = manager_factory(script)
    ready, failed = [], []
    manager.sessionReady.connect(
        lambda model_id, variant_id: ready.append((model_id, variant_id))
    )
    manager.sessionFailed.connect(failed.append)
    select_model(manager, session)
    wait_until(lambda: manager.state == "ready")
    select_model(manager, alternate_model(session, "broken"))
    wait_until(lambda: bool(failed) and not manager.worker_running)
    assert ready == [(session[0], session[1])]
    assert failed == ["replacement failed"]
    assert manager._worker_model_spec is None and manager._desired_model_spec is None
    assert manager._inference_token is None
    assert manager.state == "failed"


def test_shutdown_blocks_reentrant_restart(manager_factory, session) -> None:
    manager = manager_factory()
    select_model(manager, session)
    wait_until(lambda: manager.state == "ready")
    attempts = []

    def try_restart():
        with pytest.raises(RuntimeError, match="shut down"):
            select_model(manager, session)
        attempts.append(True)

    manager.sessionStopped.connect(try_restart)
    manager.shutdown()
    assert attempts == [True]
    assert not manager.worker_running
    manager.shutdown()


@pytest.mark.parametrize("phase", ["starting", "loading", "busy"])
def test_shutdown_finishes_during_each_worker_phase(
    manager_factory, session, media, phase
) -> None:
    if phase == "starting":
        script = "import threading; threading.Event().wait()"
    elif phase == "loading":
        script = echo_script(load_action="__import__('threading').Event().wait()")
    else:
        script = echo_script("__import__('threading').Event().wait()")
    manager = manager_factory(script)
    ready, results = [], []
    manager.sessionReady.connect(
        lambda model_id, variant_id: ready.append((model_id, variant_id))
    )
    manager.resultReady.connect(lambda *args: results.append(args))
    select_model(manager, session)
    if phase == "busy":
        wait_until(lambda: manager.state == "ready")
        manager.predict(media, {})
    wait_until(lambda: manager.state == phase)
    output_directory = (
        Path(manager._active.output_directory) if phase == "busy" else None
    )
    manager.shutdown()
    assert not manager.worker_running
    assert manager._active is None
    assert results == []
    if output_directory is not None:
        assert not output_directory.exists()
    if phase != "busy":
        assert ready == []


def test_crash_requires_explicit_restart_without_replay(
    manager_factory, session, media
) -> None:
    manager = manager_factory(echo_script("os._exit(7) if request.id == 2 else None"))
    results, failed = [], []
    manager.resultReady.connect(lambda *args: results.append(args))
    manager.requestFailed.connect(lambda *args: failed.append(args))
    select_model(manager, session)
    wait_until(lambda: manager.state == "ready")
    first = manager.predict(media, {})
    wait_until(lambda: not manager.worker_running)
    assert [item[0] for item in failed] == [first]
    assert results == []
    assert manager.state == "failed"
    select_model(manager, session)
    wait_until(lambda: manager.state == "ready")
    second = manager.predict(media, {})
    wait_until(lambda: bool(results))
    assert [item[0] for item in results] == [second]


@pytest.mark.skipif(
    sys.platform != "linux",
    reason="Linux parent-kill and process-state integration check",
)
@pytest.mark.parametrize("phase", ["loading", "busy"])
def test_parent_kill_retires_worker_and_session_files(tmp_path, qtbot, phase) -> None:
    marker = tmp_path / "worker-started"
    info_path = tmp_path / "session.json"
    child_script = "\n".join(
        [
            "import sys, threading",
            "from pathlib import Path",
            "from visverity.inference import inference_process_worker as worker",
            "class Adapter:",
            f"    def initialize(self):\n        if {phase == 'loading'!r}:\n            Path(sys.argv[1]).write_text('loading')\n            threading.Event().wait()",
            "    def predict(self, media, prompts):\n        Path(sys.argv[1]).write_text('busy')\n        threading.Event().wait()",
            "    def teardown(self): pass",
            "worker.build_adapter = lambda model_spec: Adapter()",
            "raise SystemExit(worker.main())",
        ]
    )
    parent_script = "\n".join(
        [
            "import sys, json",
            "from pathlib import Path",
            "from PySide6.QtCore import QCoreApplication",
            "from visverity.inference.inference_process_manager import InferenceProcessManager",
            "from visverity.inference.protocol import FileInput, WorkerRuntimeSpec",
            "from visverity.inference.inference_model_spec import ResolvedArtifact, ResolvedArtifactBundle, ResolvedModelSpec",
            "app=QCoreApplication([])",
            "manager=InferenceProcessManager()",
            "manager._worker_commands['onnx']=(sys.executable, ('-u','-c',sys.argv[1],sys.argv[2]))",
            "def state_changed(state):",
            "    if state in ('loading','busy'):",
            "        Path(sys.argv[3]).write_text(json.dumps({'pid':manager.process_id,'directory':manager._session_directory.name}))",
            "manager.stateChanged.connect(state_changed)",
            "image=Path(sys.argv[4]); image.write_bytes(b'image')",
            "manager.sessionReady.connect(lambda *_: manager.predict(FileInput.from_path(image), {}))",
            "manager.select_model(ResolvedModelSpec('test','default','sam2',ResolvedArtifactBundle('test',(ResolvedArtifact('encoder','encoder',str(image)),)),WorkerRuntimeSpec(),'onnxruntime'))",
            "raise SystemExit(app.exec())",
        ]
    )
    parent = subprocess.Popen(
        [
            sys.executable,
            "-u",
            "-c",
            parent_script,
            child_script,
            str(marker),
            str(info_path),
            str(tmp_path / "image.png"),
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    worker_pid = None
    try:
        qtbot.waitUntil(lambda: marker.exists() and info_path.exists(), timeout=10000)
        info = json.loads(info_path.read_text())
        worker_pid = info["pid"]
        directory = Path(info["directory"])
        assert directory.exists()
        if phase == "busy":
            assert not list(directory.glob("output-*.bin"))
        parent.kill()
        parent.wait(timeout=10)
        qtbot.waitUntil(lambda: not directory.exists(), timeout=10000)

        def worker_exited():
            try:
                return (
                    Path(f"/proc/{worker_pid}/stat")
                    .read_text()
                    .split(") ", 1)[1]
                    .startswith("Z")
                )
            except FileNotFoundError:
                return True

        qtbot.waitUntil(worker_exited, timeout=10000)
    finally:
        if parent.poll() is None:
            parent.kill()
        parent.wait(timeout=10)
        if worker_pid is not None:
            try:
                os.kill(worker_pid, signal.SIGKILL)
            except ProcessLookupError:
                pass


@pytest.mark.skipif(
    os.environ.get("VISVERITY_TEST_CACHED_ONNX") != "1",
    reason="Opt-in cached model smoke test",
)
def test_cached_sam2_worker_smoke(tmp_path, monkeypatch) -> None:
    from PySide6.QtCore import QCoreApplication
    from PySide6.QtGui import QColor, QImage, QPainter

    from visverity.app_support.paths import (
        get_runtime_profile_dir,
        model_checkpoints_dir,
    )
    from visverity.app_support.runtime.onnx_runtime import onnx_runtime_profile
    from visverity.sam.model_registry import MODEL_REGISTRY
    from visverity.sam.sam2_controller import SAM2Controller

    application = QApplication.instance() or QApplication([])
    QCoreApplication.setOrganizationName("DabblingBadgerLLC")
    QCoreApplication.setApplicationName("VisVerity")
    candidates = []
    for spec in MODEL_REGISTRY:
        if spec.architecture_id != "sam2":
            continue
        for variant in spec.variants:
            artifacts = {
                artifact.artifact_id: str(
                    model_checkpoints_dir("sam2") / str(artifact.filename)
                )
                for artifact in variant.artifact_bundle.files
            }
            if all(Path(path).is_file() for path in artifacts.values()):
                candidates.append(
                    (
                        sum(Path(path).stat().st_size for path in artifacts.values()),
                        spec,
                        variant,
                        artifacts,
                    )
                )
    if not candidates:
        pytest.skip("No complete cached SAM2 ONNX artifacts")
    _, spec, variant, artifacts = min(candidates, key=lambda item: item[0])
    monkeypatch.setattr(
        SAM2Controller,
        "init_model",
        lambda self: pytest.fail("GUI process initialized ONNX"),
    )
    image = QImage(64, 64, QImage.Format.Format_RGB888)
    image.fill(QColor("white"))
    painter = QPainter(image)
    painter.fillRect(16, 16, 32, 32, QColor("red"))
    painter.end()
    path = tmp_path / "smoke.png"
    assert image.save(str(path))
    manager = InferenceProcessManager()
    ready, results, errors = [], [], []
    manager.sessionReady.connect(
        lambda model_id, variant_id: ready.append((model_id, variant_id))
    )
    manager.resultReady.connect(lambda *args: results.append(args))
    manager.sessionFailed.connect(errors.append)
    manager.requestFailed.connect(lambda request_id, message: errors.append(message))
    try:
        manager.select_model(
            ResolvedModelSpec(
                model_id=spec.model_id,
                variant_id=variant.variant_id,
                architecture_id=spec.architecture_id,
                adapter_id=variant.adapter_id,
                resolved_artifacts=ResolvedArtifactBundle(
                    "cached",
                    tuple(
                        ResolvedArtifact(artifact_id, artifact_id, path)
                        for artifact_id, path in artifacts.items()
                    ),
                ),
                runtime=WorkerRuntimeSpec(
                    backend="onnx",
                    runtime_path=str(
                        get_runtime_profile_dir(
                            "onnx", profile=onnx_runtime_profile().profile_id
                        )
                    ),
                ),
            )
        )
        wait_until(lambda: bool(ready or errors), timeout=180000)
        assert not errors, errors
        manager.predict(FileInput.from_path(path), {"points": [[32, 32, "pos"]]})
        wait_until(lambda: bool(results or errors), timeout=180000)
        assert not errors, errors
        masks = results[0][1]["masks"]
        assert masks.dtype == np.uint8
        assert masks.shape[0] > 0 and masks.shape[1:] == (64, 64)
        assert manager._active is None
    finally:
        manager.shutdown()
        application.processEvents()
    assert not manager.worker_running
