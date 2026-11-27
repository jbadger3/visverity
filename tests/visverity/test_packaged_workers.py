"""Opt-in real worker requests against an externally built Briefcase bundle."""

from importlib.metadata import distributions
import os
from pathlib import Path
import sys

import numpy as np
import orjson
import pytest
from PySide6.QtCore import QEventLoop, QTimer

from visverity.app_support import worker_launch as launch
from visverity.inference.inference_model_spec import ResolvedModelSpec
from visverity.inference.inference_process_manager import InferenceProcessManager
from visverity.inference.protocol import FileInput
from visverity.oxen.oxen_manager import OxenManager


def wait_until(predicate, timeout=30000):
    if predicate():
        return
    loop = QEventLoop()
    poll = QTimer()
    poll.setInterval(10)
    poll.timeout.connect(lambda: loop.quit() if predicate() else None)
    deadline = QTimer()
    deadline.setSingleShot(True)
    deadline.timeout.connect(loop.quit)
    poll.start()
    deadline.start(timeout)
    loop.exec()
    assert predicate(), "Packaged worker did not complete before the deadline"


@pytest.fixture
def packaged_workers(monkeypatch, qapp):
    location = os.environ.get("VISVERITY_PACKAGED_APP_DIR")
    if not location:
        pytest.skip("Set VISVERITY_PACKAGED_APP_DIR to a built Briefcase app directory")
    app = Path(location).resolve(strict=True)
    worker_file = app / "visverity/app_support/worker_launch.py"
    assert worker_file.is_file(), (
        "Rebuild the package with the current worker launch code"
    )
    metadata = next(
        dist
        for dist in distributions(path=[str(app)])
        if dist.metadata["Name"].lower() == "visverity"
    )
    assert metadata.read_text("INSTALLER").strip() == "briefcase"
    executable = None
    if sys.platform == "linux":
        executable = Path(os.environ["VISVERITY_PACKAGED_EXECUTABLE"]).resolve(
            strict=True
        )
    resolve = Path.resolve

    def resolve_executable(path, *args, **kwargs):
        if executable is not None and path == Path("/proc/self/exe"):
            return executable
        return resolve(path, *args, **kwargs)

    def packaged_launch(module):
        # Model the bundle's runtime identity; execute its real worker, not a test double.
        with monkeypatch.context() as context:
            context.setattr(launch, "__file__", str(worker_file))
            context.setattr(launch, "distribution", lambda name: metadata)
            context.setattr(Path, "resolve", resolve_executable)
            return launch.build_worker_launch_config(module)

    from visverity.inference import inference_process_manager
    from visverity.oxen import oxen_manager

    monkeypatch.setattr(
        inference_process_manager, "build_worker_launch_config", packaged_launch
    )
    monkeypatch.setattr(oxen_manager, "build_worker_launch_config", packaged_launch)


def test_packaged_oxen_create_open_commit_and_shutdown(packaged_workers, tmp_path):
    manager = OxenManager()
    finished, failures = [], []
    manager.requestFinished.connect(lambda *args: finished.append(args))
    manager.requestFailed.connect(lambda *args: failures.append(args))
    target = tmp_path / "file.txt"
    target.write_text("packaged worker smoke\n")

    def request(action, data=None):
        count = len(finished)
        manager.submit_request(action, data)
        wait_until(lambda: len(finished) > count or bool(failures))
        assert not failures
        assert finished[-1][1] == action

    try:
        request("init", {"path": str(tmp_path)})
        request("add", {"path": str(target)})
        request("commit", {"message": "Packaged worker smoke"})
        request("close")
        wait_until(lambda: not manager.worker_running)
        request("open", {"path": str(tmp_path)})
        request("refresh", {"include_history": True})
        assert finished[-1][2]["history"].commits[0].message == "Packaged worker smoke"
        request("close")
        wait_until(lambda: not manager.worker_running)
    finally:
        manager.stop_worker()
        if manager._process is not None and not manager._process.waitForFinished(3000):
            manager._process.kill()
            manager._process.waitForFinished(3000)


def test_packaged_sam_real_inference_and_shutdown(packaged_workers):
    spec_path = os.environ.get("VISVERITY_PACKAGED_MODEL_SPEC")
    if not spec_path:
        pytest.skip("Set VISVERITY_PACKAGED_MODEL_SPEC for real SAM inference")
    spec = ResolvedModelSpec.from_dict(orjson.loads(Path(spec_path).read_bytes()))
    assert spec.architecture_id in ("sam2", "sam3")
    image = Path(os.environ["VISVERITY_PACKAGED_IMAGE"]).resolve(strict=True)
    manager = InferenceProcessManager()
    failures, results = [], []
    manager.sessionFailed.connect(failures.append)
    manager.requestFailed.connect(lambda *args: failures.append(args))
    manager.resultReady.connect(lambda *args: results.append(args))
    try:
        manager.select_model(spec)
        wait_until(lambda: manager.state == "ready" or bool(failures), 180000)
        assert not failures
        request_id = manager.predict(
            FileInput(str(image)),
            {"points": [[1.0, 1.0, "pos"]], "text": "object"},
        )
        wait_until(lambda: bool(results or failures), 180000)
        assert not failures
        assert results[0][0] == request_id
        outputs = results[0][1]
        assert {"masks", "scores"} <= outputs.keys()
        assert outputs["masks"].ndim == 3
        assert outputs["masks"].size > 0
        assert outputs["scores"].size > 0
        assert np.isfinite(outputs["scores"]).all()
        manager.stop()
        wait_until(lambda: not manager.worker_running)
        assert manager.state == "idle"
    finally:
        manager.shutdown()
