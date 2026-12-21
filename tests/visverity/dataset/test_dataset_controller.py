from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from visverity.dataset.dataset_controller import DatasetController
from visverity.state.app_state import AppState


@pytest.fixture
def accept_index_recovery(monkeypatch):
    from visverity.dataset import dataset_controller as module

    prompts = []

    def confirm(_parent, title, text, *args):
        assert title == "Restore Dataset Index"
        prompts.append(text)
        return module.QMessageBox.StandardButton.Yes

    monkeypatch.setattr(module.QMessageBox, "question", confirm)
    return prompts


class _FakeSignal:
    def __init__(self) -> None:
        self._callbacks: list[Any] = []

    def connect(self, callback: Any) -> None:
        self._callbacks.append(callback)

    def emit(self, *args: Any, **kwargs: Any) -> None:
        for callback in list(self._callbacks):
            callback(*args, **kwargs)


class _FakeCheckoutProbe:
    def __init__(self) -> None:
        self.workerStopped = _FakeSignal()
        self.worker_running = False
        self.open_callbacks = {}
        self.detached_callbacks = {}

    def open(self, path, **callbacks):
        self.worker_running = True
        self.path = path
        self.open_callbacks = callbacks

    def is_detached(self, **callbacks):
        self.detached_callbacks = callbacks

    def stop_worker(self):
        self.worker_running = False
        self.workerStopped.emit()

    def deleteLater(self):
        pass


@pytest.mark.parametrize("historical", [False, True])
def test_open_notifies_about_recovered_classes(tmp_path, monkeypatch, historical):
    from visverity.dataset import dataset_controller as module
    from visverity.dataset.dataset import Dataset, DatasetAccessMode

    services, window, *_ = _build_services()
    controller = DatasetController(services)
    dataset = Dataset.create(tmp_path / "demo")
    dataset.recovered_missing_classes = [(7, "Missing class (ID 7)")]
    if historical:
        dataset.set_access_mode(DatasetAccessMode.HISTORICAL_READ_ONLY)
    notices = []
    monkeypatch.setattr(
        module.QMessageBox,
        "warning",
        lambda parent, title, text: notices.append((parent, title, text)),
    )
    monkeypatch.setattr(controller, "set_active_dataset", lambda _dataset: True)
    if historical:
        monkeypatch.setattr(
            module,
            "run_tracked_worker_with_progress",
            lambda **kwargs: kwargs["on_finished"]({"dataset": dataset}),
        )
    else:
        monkeypatch.setattr(Dataset, "open", lambda _path: dataset)

    controller._prepare_dataset_open(dataset, 4, historical=historical)

    assert len(notices) == 1
    assert notices[0][:2] == (window, "Recovered Classes")
    assert "Missing class (ID 7)" in notices[0][2]
    assert "original class names are unavailable" in notices[0][2]


class _ImmediateCheckoutProbe(_FakeCheckoutProbe):
    def open(self, path, **callbacks):
        super().open(path, **callbacks)
        callbacks["on_finished"]({})

    def is_detached(self, **callbacks):
        super().is_detached(**callbacks)
        callbacks["on_finished"]({"value": False})


class _FakeAction:
    def __init__(self) -> None:
        self.triggered = _FakeSignal()
        self.enabled = True
        self.tooltip = ""

    def setEnabled(self, enabled: bool) -> None:
        self.enabled = bool(enabled)

    def setToolTip(self, tooltip: str) -> None:
        self.tooltip = str(tooltip)


class _FakeMenu:
    def __init__(self) -> None:
        self.actions: list[Any] = []

    def clear(self) -> None:
        self.actions.clear()

    def addAction(self, _label: str) -> _FakeAction:
        action = _FakeAction()
        self.actions.append(action)
        return action

    def addSeparator(self) -> None:
        self.actions.append("separator")


class _FakeStatusBar:
    def __init__(self) -> None:
        self.messages: list[tuple[str, int]] = []

    def showMessage(self, message: str, timeout_ms: int) -> None:
        self.messages.append((str(message), int(timeout_ms)))


class _FakeWindow:
    def __init__(self) -> None:
        self._status_bar = _FakeStatusBar()
        self.title = ""
        self.children: dict[str, Any] = {}

    def setWindowTitle(self, title: str) -> None:
        self.title = str(title)

    def statusBar(self) -> _FakeStatusBar:
        return self._status_bar

    def findChild(self, _child_type: Any, object_name: str) -> Any:
        return self.children.get(object_name)


class _FakeIndex:
    def __init__(self) -> None:
        self.closed = False

    def counts_by_status(self) -> dict[str, int]:
        return {"unstarted": 3, "done": 2}

    def summary_stats(self) -> Any:
        return SimpleNamespace(total_active_media=5)

    def query_media(self, query: Any, *, limit: int = 0, offset: int = 0) -> list[Any]:
        del query, limit, offset
        return []

    def close(self) -> None:
        self.closed = True


class _FakeDataset:
    def __init__(self, path: Path, *, name: str = "Demo") -> None:
        self.path = path
        self.name = name
        self.classes = [{"id": 1, "name": "A"}]
        self._index = _FakeIndex()

    def get_index(self) -> _FakeIndex:
        return self._index


class _FakeWorkspaceDatasetView:
    def __init__(self) -> None:
        self.provider_swap_calls = 0
        self.writer_swap_calls = 0

    def set_provider(self, provider: object) -> None:
        del provider
        self.provider_swap_calls += 1

    def set_writer(self, writer: object) -> None:
        del writer
        self.writer_swap_calls += 1


def _build_services() -> tuple[Any, _FakeWindow, AppState, Any, Any, Any]:
    window = _FakeWindow()
    app_state = AppState()

    media_controller = SimpleNamespace(
        set_dataset_calls=[],
        clear_calls=0,
    )

    def _set_dataset(dataset: Any) -> None:
        media_controller.set_dataset_calls.append(dataset)

    def _clear_media() -> None:
        media_controller.clear_calls += 1

    media_controller.set_dataset = _set_dataset
    media_controller.clear = _clear_media

    annotations_controller = SimpleNamespace(clear_calls=0)

    def _clear_annotations() -> None:
        annotations_controller.clear_calls += 1

    annotations_controller.clear = _clear_annotations

    trace = SimpleNamespace(
        cache_clears=0,
        classes_sets=[],
        hotkeys_refreshes=0,
        undo_clears=0,
        provider_swaps=0,
        writer_swaps=0,
    )
    workspace_dataset_view = _FakeWorkspaceDatasetView()

    app_state.workspace_dataset_view = workspace_dataset_view  # type: ignore[assignment]
    oxen_manager = SimpleNamespace(
        oxen_configured=lambda: True,
        repository_ready=False,
        active_repo_path=None,
        init_calls=[],
        add_calls=[],
        commit_calls=[],
        open_calls=[],
        close_calls=[],
        init=lambda path: oxen_manager.init_calls.append(path),
        add=lambda path: oxen_manager.add_calls.append(path),
        commit=lambda message: oxen_manager.commit_calls.append(message),
        open=lambda path: oxen_manager.open_calls.append(path),
        close=lambda: oxen_manager.close_calls.append(True),
    )

    def request(action, data=None, **callbacks):
        data = data or {}
        value = Path(data["path"]) if "path" in data else data.get("message", True)
        getattr(oxen_manager, f"{action}_calls").append(value)
        if action in ("init", "open"):
            oxen_manager.repository_ready = True
        elif action == "close":
            oxen_manager.repository_ready = False
        callbacks["on_finished"]({})
        return 1

    oxen_manager.request = request
    oxen_manager.open = lambda path, **callbacks: request(
        "open", {"path": str(path)}, **callbacks
    )
    oxen_manager.close = lambda **callbacks: request("close", **callbacks)

    def submit_worker_with_progress(**kwargs: Any) -> None:
        try:
            kwargs["worker"].run()
        except Exception as exc:
            kwargs["on_failed"](str(exc))
        else:
            kwargs["on_finished"]({})

    def submit_worker(**kwargs: Any) -> None:
        worker = kwargs["worker"]
        worker.finished.connect(kwargs["on_finished"])
        worker.failed.connect(kwargs["on_failed"])
        worker.run()

    services = SimpleNamespace(
        window=window,
        app_state=app_state,
        recent_datasets=SimpleNamespace(
            add_dataset_calls=[],
            add_dataset=lambda path: services.recent_datasets.add_dataset_calls.append(
                path
            ),
        ),
        annotation_sync=SimpleNamespace(
            clear_annotation_render_cache=lambda: setattr(
                trace, "cache_clears", trace.cache_clears + 1
            )
        ),
        class_controller=SimpleNamespace(
            set_classes_in_state=lambda classes: trace.classes_sets.append(classes)
        ),
        annotations_tableview_controller=lambda: annotations_controller,
        media_listview_controller=lambda: media_controller,
        refresh_class_hotkeys=lambda: setattr(
            trace, "hotkeys_refreshes", trace.hotkeys_refreshes + 1
        ),
        undo_manager=SimpleNamespace(
            clear=lambda: setattr(trace, "undo_clears", trace.undo_clears + 1)
        ),
        workspace_dataset_view=workspace_dataset_view,
        runtime_jobs=SimpleNamespace(
            active_jobs=lambda: [],
            submit_worker=submit_worker,
            submit_worker_with_progress=submit_worker_with_progress,
        ),
        oxen_manager=oxen_manager,
    )
    return services, window, app_state, media_controller, annotations_controller, trace


def test_dataset_lifecycle_respects_shared_operation_state() -> None:
    services, _window, state, *_rest = _build_services()
    state.dataset.operation_active = True
    controller = DatasetController(services)

    with pytest.raises(RuntimeError, match="current repository operation"):
        controller.close_active_dataset()

    assert state.dataset.operation_active


def test_set_active_dataset_updates_state_and_ui() -> None:
    services, window, app_state, media_controller, annotations_controller, trace = (
        _build_services()
    )
    controller = DatasetController(services)
    dataset = _FakeDataset(Path("/tmp/demo.slproj"), name="Demo")

    app_state.selection.selected_image_path = Path("/tmp/old.png")
    app_state.selection.selected_annotation_keys = ["id:1"]
    app_state.dataset.selected_image_annotations = [{"id": 9}]
    app_state.dataset.annotation_visibility = {"id:1": True}
    app_state.dataset.is_dirty = True

    controller.set_active_dataset(dataset)

    assert app_state.dataset.current_dataset is dataset
    assert app_state.selection.selected_image_path is None
    assert app_state.selection.selected_annotation_keys == []
    assert app_state.dataset.selected_image_annotations == []
    assert app_state.dataset.annotation_visibility == {}
    assert app_state.dataset.is_dirty is False
    assert trace.cache_clears == 1
    assert services.workspace_dataset_view.provider_swap_calls == 1
    assert services.workspace_dataset_view.writer_swap_calls == 1
    assert window.title == "Demo - VisVerity"
    assert "Opened dataset" in window.statusBar().messages[0][0]
    assert services.oxen_manager.open_calls == []


def test_close_active_dataset_clears_state_and_controllers() -> None:
    services, window, app_state, media_controller, annotations_controller, trace = (
        _build_services()
    )
    controller = DatasetController(services)
    app_state.dataset.current_dataset = SimpleNamespace(path=Path("/tmp/demo.slproj"))
    app_state.dataset.is_dirty = True
    controller.datasetSaveRequested.connect(
        lambda request: setattr(request, "approved", True)
    )

    controller.close_active_dataset()

    assert app_state.dataset.current_dataset is None
    assert app_state.selection.selected_image_path is None
    assert app_state.dataset.is_dirty is False
    assert trace.undo_clears == 1
    assert services.workspace_dataset_view.provider_swap_calls == 1
    assert services.workspace_dataset_view.writer_swap_calls == 1
    assert window.title == "VisVerity"
    assert "Closed dataset" in window.statusBar().messages[0][0]


def test_open_dataset_path_rejects_non_dataset_folder(monkeypatch) -> None:
    from visverity.dataset import dataset_controller as dataset_controller_module

    (
        services,
        _window,
        _app_state,
        _media_controller,
        _annotations_controller,
        _trace,
    ) = _build_services()
    controller = DatasetController(services)
    warnings: list[tuple[str, str]] = []

    monkeypatch.setattr(
        dataset_controller_module.QMessageBox,
        "warning",
        lambda _window, title, text: warnings.append((title, text)),
    )

    controller.open_dataset_path(Path("/tmp/not-a-dataset"))

    assert len(warnings) == 1
    assert warnings[0][0] == "Open Dataset"


@pytest.mark.parametrize(
    "outcome",
    ["malformed", "missing_state", "probe_failed", "state_failed"],
)
def test_tracked_open_preflight_fails_before_dataset_preparation(
    tmp_path, monkeypatch, outcome
):
    from visverity.dataset import dataset_controller as module
    from visverity.dataset.dataset import Dataset

    services, _window, app_state, *_rest = _build_services()
    controller = DatasetController(services)
    dataset = Dataset.create(tmp_path / "demo")
    (dataset.path / ".oxen").mkdir()
    dataset.index_path.unlink()
    before = {
        path.relative_to(dataset.path): path.read_bytes()
        for path in dataset.path.rglob("*")
        if path.is_file()
    }
    current = app_state.dataset.current_dataset
    probe = _FakeCheckoutProbe()
    monkeypatch.setattr(module, "OxenManager", lambda: probe, raising=False)
    messages = []
    monkeypatch.setattr(
        module.QMessageBox,
        "warning",
        lambda _parent, _title, text: messages.append(text),
    )
    monkeypatch.setattr(
        module.QMessageBox,
        "question",
        lambda *args: pytest.fail("Preflight must run before upgrade or recovery"),
    )
    controller.set_active_dataset = lambda _dataset: pytest.fail("Must not activate")

    controller.open_dataset_path(dataset.path)
    assert controller._lifecycle_active
    assert probe.path == dataset.path
    if outcome == "probe_failed":
        probe.open_callbacks["on_failed"]("Unable to read repository")
    else:
        probe.open_callbacks["on_finished"]({})
        if outcome == "state_failed":
            probe.detached_callbacks["on_failed"]("Unable to read checkout")
        else:
            payload = {
                "malformed": {"value": "false"},
                "missing_state": {},
            }[outcome]
            probe.detached_callbacks["on_finished"](payload)

    assert not controller._lifecycle_active
    assert len(messages) == 1
    assert "checkout" in messages[0].lower()
    assert app_state.dataset.current_dataset is current
    assert not probe.worker_running
    assert before == {
        path.relative_to(dataset.path): path.read_bytes()
        for path in dataset.path.rglob("*")
        if path.is_file()
    }


@pytest.mark.parametrize("index_state", ["stale", "missing", "corrupt"])
def test_detached_open_rebuilds_read_only_without_writing_sources(
    tmp_path, monkeypatch, index_state
):
    from visverity.dataset import dataset_controller as module
    from visverity.dataset.dataset import Dataset, DatasetAccessMode

    services, _window, state, *_rest = _build_services()
    controller = DatasetController(services)
    dataset = Dataset.create(tmp_path / "demo")
    (dataset.path / ".oxen").mkdir()
    dataset.save_classes([{"id": 1, "name": "Committed"}])
    dataset.archive_dataset_index()
    dataset.save_classes([{"id": 1, "name": "Stale local index"}])
    if index_state == "missing":
        dataset.index_path.unlink()
    elif index_state == "corrupt":
        dataset.index_path.write_bytes(b"corrupt")
    before = {
        path.relative_to(dataset.path): path.read_bytes()
        for path in dataset.path.rglob("*")
        if path.is_file() and not path.name.startswith("dataset_index.sqlite")
    }
    probe = _FakeCheckoutProbe()
    monkeypatch.setattr(module, "OxenManager", lambda: probe)
    monkeypatch.setattr(
        module.QMessageBox,
        "question",
        lambda *_args: pytest.fail(
            "Historical opens must not prompt for upgrades or recovery"
        ),
    )
    controller.require_oxen_user_configured = lambda *_args: pytest.fail(
        "Read-only browsing must not require Oxen identity"
    )
    submissions, activated = [], []
    controller.activeDatasetChanged.connect(activated.append)
    monkeypatch.setattr(
        module,
        "run_tracked_worker_with_progress",
        lambda **kwargs: submissions.append(kwargs),
    )

    controller.open_dataset_path(dataset.path)
    probe.open_callbacks["on_finished"]({})
    probe.detached_callbacks["on_finished"]({"value": True})

    assert controller._lifecycle_active
    submission = submissions[0]
    worker = submission["worker"]
    assert worker.cancelable
    worker.finished.connect(submission["on_finished"])
    worker.run()

    opened = state.dataset.current_dataset
    assert opened.access_mode is DatasetAccessMode.HISTORICAL_READ_ONLY
    assert opened.load_classes()[0]["name"] == "Committed"
    assert activated == [opened]
    assert not controller._lifecycle_active
    assert services.oxen_manager.open_calls == [dataset.path]
    assert before == {
        path.relative_to(dataset.path): path.read_bytes()
        for path in dataset.path.rglob("*")
        if path.is_file() and not path.name.startswith("dataset_index.sqlite")
    }


@pytest.mark.parametrize("failure", ["corrupt_archive", "cancelled"])
def test_detached_open_failure_keeps_current_dataset_and_index(
    tmp_path, monkeypatch, failure
):
    from visverity.dataset import dataset_controller as module
    from visverity.dataset.dataset import Dataset

    services, _window, state, *_rest = _build_services()
    controller = DatasetController(services)
    current = _FakeDataset(tmp_path / "current")
    state.dataset.current_dataset = current
    controller.datasetSaveRequested.connect(
        lambda request: setattr(request, "approved", True)
    )
    dataset = Dataset.create(tmp_path / "historical")
    (dataset.path / ".oxen").mkdir()
    dataset.save_classes([{"id": 1, "name": "Committed"}])
    dataset.archive_dataset_index()
    if failure == "corrupt_archive":
        csv = dataset.metadata_dir / "classes.csv"
        csv.write_bytes(csv.read_bytes().replace(b"Committed", b"Corrupted"))
    before = {
        path.relative_to(dataset.path): path.read_bytes()
        for path in dataset.path.rglob("*")
        if path.is_file()
    }
    probe = _FakeCheckoutProbe()
    monkeypatch.setattr(module, "OxenManager", lambda: probe)
    submissions, errors = [], []
    monkeypatch.setattr(
        module,
        "run_tracked_worker_with_progress",
        lambda **kwargs: submissions.append(kwargs),
    )
    monkeypatch.setattr(
        module.QMessageBox,
        "critical",
        lambda _parent, _title, text: errors.append(text),
    )
    controller.open_dataset_path(dataset.path)
    probe.open_callbacks["on_finished"]({})
    probe.detached_callbacks["on_finished"]({"value": True})
    submission = submissions[0]
    worker = submission["worker"]
    if failure == "cancelled":
        worker.progress.connect(lambda *_args: worker.request_cancel())
    with pytest.raises((ValueError, InterruptedError)) as caught:
        worker.run()
    submission["on_failed"](str(caught.value))

    assert bool(errors) == (failure == "corrupt_archive")
    assert state.dataset.current_dataset is current
    assert not controller._lifecycle_active
    assert not state.dataset.operation_active
    assert services.oxen_manager.close_calls == []
    assert before == {
        path.relative_to(dataset.path): path.read_bytes()
        for path in dataset.path.rglob("*")
        if path.is_file()
    }


def test_tracked_open_uses_active_repository_for_checkout_probe(tmp_path, monkeypatch):
    from visverity.dataset import dataset_controller as module
    from visverity.dataset.dataset import Dataset

    services, *_rest = _build_services()
    controller = DatasetController(services)
    dataset = Dataset.create(tmp_path / "demo")
    (dataset.path / ".oxen").mkdir()
    services.oxen_manager.repository_ready = True
    services.oxen_manager.active_repo_path = dataset.path.resolve()
    callbacks = {}
    services.oxen_manager.is_detached = lambda **kwargs: callbacks.update(kwargs)
    monkeypatch.setattr(
        module,
        "OxenManager",
        lambda: pytest.fail("Do not reopen the active repo"),
        raising=False,
    )
    monkeypatch.setattr(module.QMessageBox, "warning", lambda *_args: None)
    controller.set_active_dataset = lambda _dataset: pytest.fail("Must not activate")
    prepared = []
    controller._prepare_dataset_open = lambda candidate, _version, **kwargs: (
        prepared.append((candidate.path, kwargs))
    )

    controller.open_dataset_path(dataset.path)
    assert controller._lifecycle_active
    callbacks["on_finished"]({"value": True})

    assert not controller._lifecycle_active
    assert prepared == [(dataset.path, {"historical": True})]


def test_tracked_open_rejects_unavailable_active_repository(tmp_path, monkeypatch):
    from visverity.dataset import dataset_controller as module
    from visverity.dataset.dataset import Dataset

    services, *_rest = _build_services()
    controller = DatasetController(services)
    dataset = Dataset.create(tmp_path / "demo")
    (dataset.path / ".oxen").mkdir()
    services.oxen_manager.repository_ready = False
    services.oxen_manager.active_repo_path = dataset.path.resolve()
    monkeypatch.setattr(
        module, "OxenManager", lambda: pytest.fail("Do not reopen the active repo")
    )
    warnings = []
    monkeypatch.setattr(
        module.QMessageBox,
        "warning",
        lambda _parent, _title, text: warnings.append(text),
    )

    controller.open_dataset_path(dataset.path)

    assert warnings and "unavailable" in warnings[0].lower()
    assert not controller._lifecycle_active


def test_tracked_open_waits_for_probe_exit_before_continuing(tmp_path, monkeypatch):
    from visverity.dataset import dataset_controller as module
    from visverity.dataset.dataset import Dataset

    services, *_rest = _build_services()
    controller = DatasetController(services)
    dataset = Dataset.create(tmp_path / "demo")
    (dataset.path / ".oxen").mkdir()
    probe = _FakeCheckoutProbe()
    stops, warnings = [], []
    prepared = []
    controller._prepare_dataset_open = lambda candidate, _version, **kwargs: (
        prepared.append((candidate.path, kwargs))
    )
    probe.stop_worker = lambda: stops.append(True)
    monkeypatch.setattr(module, "OxenManager", lambda: probe)
    monkeypatch.setattr(
        module.QMessageBox,
        "warning",
        lambda _parent, _title, text: warnings.append(text),
    )
    controller.open_dataset_path(dataset.path)
    probe.open_callbacks["on_finished"]({})
    probe.detached_callbacks["on_finished"]({"value": True})

    assert stops == [True]
    assert controller._lifecycle_active
    assert warnings == []
    assert prepared == []
    probe.worker_running = False
    probe.workerStopped.emit()
    assert not controller._lifecycle_active
    assert warnings == []
    assert prepared == [(dataset.path, {"historical": True})]


def test_malformed_oxen_marker_cannot_bypass_preflight(tmp_path, monkeypatch):
    from visverity.dataset import dataset_controller as module
    from visverity.dataset.dataset import Dataset

    services, *_rest = _build_services()
    controller = DatasetController(services)
    dataset = Dataset.create(tmp_path / "demo")
    (dataset.path / ".oxen").write_text("not a repository")
    probe = _FakeCheckoutProbe()
    monkeypatch.setattr(module, "OxenManager", lambda: probe)
    warnings = []
    monkeypatch.setattr(
        module.QMessageBox,
        "warning",
        lambda _parent, _title, text: warnings.append(text),
    )
    controller.set_active_dataset = lambda _dataset: pytest.fail("Must not activate")

    controller.open_dataset_path(dataset.path)
    probe.open_callbacks["on_failed"]("Not an Oxen repository")

    assert warnings and "checkout" in warnings[0].lower()
    assert not controller._lifecycle_active


def test_tracked_open_reports_descriptor_changes_during_preflight(
    tmp_path, monkeypatch
):
    from visverity.dataset import dataset_controller as module
    from visverity.dataset.dataset import Dataset

    services, *_rest = _build_services()
    controller = DatasetController(services)
    dataset = Dataset.create(tmp_path / "demo")
    (dataset.path / ".oxen").mkdir()
    probe = _FakeCheckoutProbe()
    warnings = []
    monkeypatch.setattr(module, "OxenManager", lambda: probe)
    monkeypatch.setattr(
        module.QMessageBox,
        "warning",
        lambda _parent, _title, text: warnings.append(text),
    )
    controller.set_active_dataset = lambda _dataset: pytest.fail("Must not activate")

    controller.open_dataset_path(dataset.path)
    dataset.dataset_descriptor_path.write_text('{"version":999}\n')
    probe.open_callbacks["on_finished"]({})
    probe.detached_callbacks["on_finished"]({"value": False})

    assert warnings and "version 999" in warnings[0]
    assert not controller._lifecycle_active


def test_open_dataset_reports_future_dataset_version(
    tmp_path: Path, monkeypatch
) -> None:
    from visverity.dataset import dataset_controller as module
    from visverity.dataset.dataset import Dataset

    services, _window, _app_state, *_rest = _build_services()
    dataset = Dataset.create(tmp_path / "demo")
    dataset.dataset_descriptor_path.write_text('{"version":999}', encoding="utf-8")
    warnings: list[str] = []
    monkeypatch.setattr(
        module.QMessageBox,
        "warning",
        lambda _window, _title, text: warnings.append(text),
    )

    DatasetController(services).open_dataset_path(dataset.path)

    assert len(warnings) == 1
    assert "version 999" in warnings[0]
    assert "update VisVerity" in warnings[0]


def test_open_dataset_reports_future_index_without_recovery(
    tmp_path: Path, monkeypatch
) -> None:
    import sqlite3

    from visverity.dataset import dataset_controller as module
    from visverity.dataset.dataset import Dataset

    services, _window, _app_state, *_rest = _build_services()
    dataset = Dataset.create(tmp_path / "demo")
    with sqlite3.connect(dataset.index_path) as connection:
        connection.execute("PRAGMA user_version = 999")
    before = dataset.index_path.read_bytes()
    errors: list[str] = []
    monkeypatch.setattr(
        module.QMessageBox,
        "critical",
        lambda _window, _title, text: errors.append(text),
    )
    monkeypatch.setattr(
        module,
        "run_tracked_worker_with_progress",
        lambda **_kwargs: pytest.fail("Unsupported index must not be recovered"),
    )

    DatasetController(services).open_dataset_path(dataset.path)

    assert len(errors) == 1
    assert "index version 999" in errors[0]
    assert dataset.index_path.read_bytes() == before


def test_recent_datasets_preserves_unsupported_version(
    tmp_path: Path, monkeypatch
) -> None:
    from visverity.dataset import recent_datasets_controller as module
    from visverity.dataset.dataset import Dataset

    dataset = Dataset.create(tmp_path / "demo")
    dataset.dataset_descriptor_path.write_text('{"version":999}', encoding="utf-8")
    values = {"recentDatasets": [str(dataset.path)]}
    settings = SimpleNamespace(
        value=lambda key, default: values.get(key, default),
        setValue=lambda key, value: values.update({key: value}),
    )
    monkeypatch.setattr(module, "QSettings", lambda *_args: settings)

    assert module.RecentDatasetsController().get_recent_datasets() == [dataset.path]
    assert values["recentDatasets"] == [str(dataset.path)]


def test_recent_datasets_uses_new_settings_key_without_modifying_old_key(
    tmp_path: Path, monkeypatch
) -> None:
    from visverity.dataset import recent_datasets_controller as module
    from visverity.dataset.dataset import Dataset

    dataset = Dataset.create(tmp_path / "demo")
    values = {"recentProjects": [str(dataset.path)]}
    settings = SimpleNamespace(
        value=lambda key, default: values.get(key, default),
        setValue=lambda key, value: values.update({key: value}),
    )
    monkeypatch.setattr(module, "QSettings", lambda *_args: settings)

    recent = module.RecentDatasetsController()
    assert recent.get_recent_datasets() == []
    recent.add_dataset(dataset.path)

    assert values["recentDatasets"] == [str(dataset.path)]
    assert values["recentProjects"] == [str(dataset.path)]


def test_open_dataset_uses_worker_only_for_unavailable_index(
    tmp_path: Path, monkeypatch, accept_index_recovery
) -> None:
    from visverity.dataset import dataset_controller as module
    from visverity.dataset.dataset import Dataset

    services, _window, _app_state, *_rest = _build_services()
    controller = DatasetController(services)
    dataset = Dataset.create(tmp_path / "demo")
    monkeypatch.setattr(
        module, "OxenManager", lambda: pytest.fail("Untracked datasets skip Oxen")
    )
    activated = []
    controller.set_active_dataset = activated.append
    submissions = []
    monkeypatch.setattr(
        module,
        "run_tracked_worker_with_progress",
        lambda **kwargs: submissions.append(kwargs),
    )

    controller.open_dataset_path(dataset.path)
    assert len(activated) == 1
    assert submissions == []

    dataset.index_path.unlink()
    controller.open_dataset_path(dataset.path)
    assert len(activated) == 1
    assert controller._lifecycle_active
    submission = submissions[0]
    assert submission["title"] == "Loading dataset .."
    worker = submission["worker"]
    assert worker.cancelable
    worker.finished.connect(submission["on_finished"])
    worker.run()
    assert not controller._lifecycle_active
    assert len(activated) == 2
    assert activated[-1].dataset_index_valid()


def test_open_dataset_worker_cancellation_preserves_current_dataset(
    tmp_path: Path, monkeypatch, accept_index_recovery
) -> None:
    import pytest

    from visverity.dataset import dataset_controller as module
    from visverity.dataset.dataset import Dataset

    services, _window, app_state, *_rest = _build_services()
    controller = DatasetController(services)
    dataset = Dataset.create(tmp_path / "demo")
    dataset.index_path.unlink()
    current = app_state.dataset.current_dataset
    submissions = []
    monkeypatch.setattr(
        module,
        "run_tracked_worker_with_progress",
        lambda **kwargs: submissions.append(kwargs),
    )
    controller.open_dataset_path(dataset.path)
    submission = submissions[0]
    worker = submission["worker"]
    worker.progress.connect(
        lambda _value, _total, message: (
            worker.request_cancel()
            if message.startswith("Rehydrating classes table")
            else None
        )
    )
    with pytest.raises(InterruptedError, match="Job canceled"):
        worker.run()
    submission["on_failed"]("Job canceled by user.")

    assert app_state.dataset.current_dataset is current
    assert not dataset.index_path.exists()
    assert not list(dataset.path.glob(".dataset_index.sqlite-*"))
    assert not controller._lifecycle_active


def test_open_dataset_recovery_runs_through_runtime_queue(
    tmp_path: Path, qtbot, accept_index_recovery
) -> None:
    from PySide6.QtWidgets import QMainWindow

    from visverity.dataset.dataset import Dataset
    from visverity.services.runtime_jobs import RuntimeJobsService

    services, _window, _app_state, *_rest = _build_services()
    services.window = QMainWindow()
    qtbot.addWidget(services.window)
    services.runtime_jobs = RuntimeJobsService()
    controller = DatasetController(services)
    dataset = Dataset.create(tmp_path / "demo")
    dataset.index_path.unlink()
    activated = []

    def activate(dataset):
        activated.append(dataset)
        return True

    controller.set_active_dataset = activate

    controller.open_dataset_path(dataset.path)
    assert controller._lifecycle_active
    qtbot.waitUntil(lambda: len(activated) == 1, timeout=10000)

    assert activated[0].dataset_index_valid()
    assert not controller._lifecycle_active


def test_declining_index_recovery_does_not_submit_work(tmp_path, monkeypatch):
    from visverity.dataset import dataset_controller as module
    from visverity.dataset.dataset import Dataset

    services, *_rest = _build_services()
    controller = DatasetController(services)
    dataset = Dataset.create(tmp_path / "demo")
    dataset.index_path.unlink()
    original_descriptor = dataset.dataset_descriptor_path.read_bytes()
    prompts = []

    def decline(_parent, title, _text, *args):
        prompts.append(title)
        return module.QMessageBox.StandardButton.No

    monkeypatch.setattr(module.QMessageBox, "question", decline)
    monkeypatch.setattr(
        module,
        "run_tracked_worker_with_progress",
        lambda **kwargs: pytest.fail("Declined operation must not submit a worker"),
    )
    controller.set_active_dataset = lambda _dataset: pytest.fail("Must not activate")

    controller.open_dataset_path(dataset.path)

    assert prompts == ["Restore Dataset Index"]
    assert dataset.dataset_descriptor_path.read_bytes() == original_descriptor
    assert not dataset.index_path.exists()
    assert not controller._lifecycle_active


@pytest.mark.parametrize("index_present", [True, False])
def test_declining_upgrade_opens_read_only_and_banner_upgrade_reopens_editable(
    tmp_path, monkeypatch, index_present, advance_dataset_format
):
    from visverity.dataset import dataset_controller as module
    from visverity.dataset.dataset import Dataset, DatasetAccessMode

    services, _window, app_state, *_rest = _build_services()
    controller = DatasetController(services)
    dataset = Dataset.create(tmp_path / "demo")
    dataset.save_classes([{"id": 3, "name": "cat", "color": "#123456"}])
    dataset.archive_dataset_index()
    advance_dataset_format()
    if not index_present:
        dataset.index_path.unlink()
    tracked = {
        path: path.read_bytes()
        for path in dataset.path.rglob("*")
        if path.is_file() and path != dataset.index_path
    }
    answers = [module.QMessageBox.StandardButton.No]
    prompts = []

    def answer(_parent, title, text, *args):
        prompts.append(text)
        return answers.pop(0)

    activated, submissions = [], []
    monkeypatch.setattr(module.QMessageBox, "question", answer)
    monkeypatch.setattr(
        module,
        "run_tracked_worker_with_progress",
        lambda **kwargs: submissions.append(kwargs),
    )

    def activate(opened):
        activated.append(opened)
        app_state.dataset.current_dataset = opened

    controller.set_active_dataset = activate
    controller.require_oxen_user_configured = lambda _dataset=None: True

    controller.open_dataset_path(dataset.path)
    submission = submissions.pop()
    submission["worker"].finished.connect(submission["on_finished"])
    submission["worker"].run()

    viewed = activated[-1]
    assert "Choose No to open the dataset read-only." in prompts[-1]
    assert viewed.access_mode is DatasetAccessMode.UPGRADE_REQUIRED
    assert viewed.load_classes() == [
        {
            "id": 3,
            "name": "cat",
            "color": "#123456",
            "sort_order": 0,
            "is_archived": False,
        }
    ]
    assert {path: path.read_bytes() for path in tracked} == tracked

    answers.append(module.QMessageBox.StandardButton.No)
    controller.upgrade_active_dataset()
    assert "Choose No" not in prompts[-1]
    assert not submissions and len(activated) == 1

    answers.append(module.QMessageBox.StandardButton.Yes)
    controller.upgrade_active_dataset()
    submission = submissions.pop()
    submission["worker"].finished.connect(submission["on_finished"])
    submission["worker"].run()

    upgraded = activated[-1]
    assert upgraded.was_upgraded
    assert upgraded.access_mode is DatasetAccessMode.EDITABLE
    assert upgraded.load_classes() == [
        {
            "id": 3,
            "name": "cat",
            "color": "#123456",
            "sort_order": 0,
            "is_archived": False,
        }
    ]


@pytest.mark.parametrize("tracked", [False, True])
def test_dataset_upgrade_uses_worker_and_requests_a_followup_oxen_commit(
    tmp_path, monkeypatch, tracked, advance_dataset_format
):
    from visverity.dataset import dataset_controller as module
    from visverity.dataset.dataset import Dataset

    services, *_rest = _build_services()
    controller = DatasetController(services)
    controller.require_oxen_user_configured = lambda _dataset=None: True
    dataset = Dataset.create(tmp_path / "demo")
    advance_dataset_format()
    if tracked:
        (dataset.path / ".oxen").mkdir()
        monkeypatch.setattr(module, "OxenManager", _ImmediateCheckoutProbe)
    activated, submissions, notices = [], [], []

    def activate(dataset):
        activated.append(dataset)
        return True

    controller.set_active_dataset = activate
    monkeypatch.setattr(
        module.QMessageBox,
        "question",
        lambda *args: module.QMessageBox.StandardButton.Yes,
    )
    monkeypatch.setattr(
        module.QMessageBox,
        "information",
        lambda _parent, _title, text: notices.append(text),
    )
    monkeypatch.setattr(
        module,
        "run_tracked_worker_with_progress",
        lambda **kwargs: submissions.append(kwargs),
    )

    controller.open_dataset_path(dataset.path)

    assert len(submissions) == 1
    submission = submissions[0]
    worker = submission["worker"]
    assert not worker.cancelable
    worker.finished.connect(submission["on_finished"])
    worker.run()
    assert len(activated) == 1
    assert activated[0].was_upgraded
    assert bool(notices) == tracked
    if tracked:
        assert "Commit" in notices[0]
    assert services.oxen_manager.commit_calls == []


def test_open_dataset_recovery_failure_preserves_existing_index(
    tmp_path: Path, monkeypatch, accept_index_recovery
) -> None:
    from visverity.dataset import dataset_controller as module
    from visverity.dataset.dataset import Dataset

    services, _window, app_state, *_rest = _build_services()
    controller = DatasetController(services)
    dataset = Dataset.create(tmp_path / "demo")
    dataset.index_path.write_bytes(b"corrupt")
    (dataset.metadata_dir / "classes.csv").write_text("id|name\ninvalid|class\n")
    errors = []
    submissions = []
    monkeypatch.setattr(
        module.QMessageBox,
        "critical",
        lambda _window, _title, text: errors.append(text),
    )
    monkeypatch.setattr(
        module,
        "run_tracked_worker_with_progress",
        lambda **kwargs: submissions.append(kwargs),
    )
    current = app_state.dataset.current_dataset
    controller.open_dataset_path(dataset.path)
    submission = submissions[0]
    try:
        submission["worker"].run()
    except Exception as exc:
        submission["on_failed"](str(exc))
    else:
        raise AssertionError("Invalid metadata should fail recovery")

    assert errors
    assert app_state.dataset.current_dataset is current
    assert dataset.index_path.read_bytes() == b"corrupt"
    assert not controller._lifecycle_active


def test_create_initial_oxen_commit_stages_dataset_paths() -> None:
    (
        services,
        _window,
        _app_state,
        _media_controller,
        _annotations_controller,
        _trace,
    ) = _build_services()
    controller = DatasetController(services)
    controller._activate_dataset = lambda dataset: None
    dataset_path = Path("/tmp/demo.slproj")
    dataset = SimpleNamespace(
        path=dataset_path,
        dataset_descriptor_path=dataset_path / ".visverity",
        oxenignore_path=dataset_path / ".oxenignore",
        metadata_dir=dataset_path / "metadata",
        annotations_dir=dataset_path / "annotations",
        media_dir=dataset_path / "media",
    )

    controller._create_initial_oxen_commit(dataset)

    oxen_manager = services.oxen_manager
    assert oxen_manager.init_calls == [dataset_path]
    assert oxen_manager.add_calls == [
        dataset.dataset_descriptor_path,
        dataset.oxenignore_path,
        dataset.metadata_dir,
        dataset.annotations_dir,
        dataset.media_dir,
    ]
    assert oxen_manager.commit_calls == ["Initial dataset commit."]


def test_switch_from_tracked_to_untracked_releases_repository(tmp_path: Path) -> None:
    services, _window, app_state, *_rest = _build_services()
    controller = DatasetController(services)
    services.oxen_manager.repository_ready = True
    dataset = _FakeDataset(tmp_path / "untracked")

    controller.set_active_dataset(dataset)

    assert services.oxen_manager.close_calls == [True]
    assert services.oxen_manager.open_calls == []
    assert app_state.dataset.current_dataset is dataset


def test_open_tracked_dataset_opens_repository(tmp_path: Path) -> None:
    services, _window, app_state, *_rest = _build_services()
    controller = DatasetController(services)
    dataset_path = tmp_path / "tracked"
    (dataset_path / ".oxen").mkdir(parents=True)
    dataset = _FakeDataset(dataset_path)

    controller.set_active_dataset(dataset)

    assert services.oxen_manager.open_calls == [dataset_path]
    assert app_state.dataset.current_dataset is dataset


def test_enable_oxen_commits_existing_dataset_without_resetting_workspace(
    tmp_path: Path, monkeypatch
) -> None:
    from visverity.dataset import dataset_controller as module
    from visverity.dataset.index_archive_worker import DatasetIndexArchiveWorker
    from visverity.dataset.dataset import Dataset

    services, _window, app_state, *_rest = _build_services()
    dataset = Dataset.create(tmp_path / "untracked")
    (dataset.media_dir / "image.png").write_bytes(b"image")
    dataset.oxenignore_path.write_text("media/private/\n*.sqlite\n")
    app_state.dataset.current_dataset = dataset
    controller = DatasetController(services)

    def save_pending_edits(request):
        assert not app_state.dataset.operation_active
        dataset.save_classes([{"id": 1, "name": "pending", "color": None}])
        request.approved = True

    controller.datasetSaveRequested.connect(save_pending_edits)
    controller.require_oxen_user_configured = lambda _dataset=None: True
    enabled: list[object] = []
    controller.oxenTrackingChanged.connect(enabled.append)
    worker_options: list[dict[str, Any]] = []

    def run_worker(**kwargs: Any) -> None:
        worker_options.append(kwargs)
        assert controller._lifecycle_active
        assert services.oxen_manager.init_calls == []
        assert isinstance(kwargs["worker"], DatasetIndexArchiveWorker)
        kwargs["worker"].run()
        kwargs["on_finished"]({})

    monkeypatch.setattr(module, "run_tracked_worker_with_progress", run_worker)
    controller.start_oxen_tracking()

    assert dataset.oxenignore_path.read_text() == (
        "media/private/\n*.sqlite\n"
        "dataset_index.sqlite\ndataset_index.sqlite-*\n*.sqlite-*\n"
        ".visverity-recovery/\n"
    )
    assert len(worker_options) == 1
    assert worker_options[0]["category"] == "dataset_index_archive"
    assert worker_options[0]["title"] == "Enable Oxen Tracking"
    assert "pending" in (dataset.metadata_dir / "classes.csv").read_text()
    assert services.oxen_manager.init_calls == [dataset.path]
    assert services.oxen_manager.add_calls == [
        dataset.dataset_descriptor_path,
        dataset.oxenignore_path,
        dataset.metadata_dir,
        dataset.annotations_dir,
        dataset.media_dir,
    ]
    assert services.oxen_manager.commit_calls == ["Initial dataset commit."]
    assert app_state.dataset.current_dataset is dataset
    assert services.workspace_dataset_view.provider_swap_calls == 0
    assert enabled == [dataset]


def test_enable_oxen_archive_failure_does_not_initialize_repository(
    tmp_path: Path, monkeypatch
) -> None:
    from visverity.dataset import dataset_controller as module
    from visverity.dataset.dataset import Dataset

    services, _window, app_state, *_rest = _build_services()
    dataset = Dataset.create(tmp_path / "untracked")
    app_state.dataset.current_dataset = dataset
    controller = DatasetController(services)
    controller.datasetSaveRequested.connect(
        lambda request: setattr(request, "approved", True)
    )
    controller.require_oxen_user_configured = lambda _dataset=None: True
    warnings: list[str] = []
    monkeypatch.setattr(
        module.QMessageBox,
        "warning",
        lambda _window, _title, text: warnings.append(text),
    )

    def fail_archive(**kwargs: Any) -> None:
        assert controller._lifecycle_active
        kwargs["on_failed"]("archive failed")

    monkeypatch.setattr(module, "run_tracked_worker_with_progress", fail_archive)
    controller.start_oxen_tracking()

    assert services.oxen_manager.init_calls == []
    assert len(warnings) == 1
    assert "archive failed" in warnings[0]
    assert not controller._lifecycle_active


def test_enable_oxen_cancelled_configuration_does_not_initialize(
    tmp_path: Path,
) -> None:
    services, _window, app_state, *_rest = _build_services()
    app_state.dataset.current_dataset = _FakeDataset(tmp_path / "untracked")
    controller = DatasetController(services)
    controller.require_oxen_user_configured = lambda _dataset=None: False

    controller.start_oxen_tracking()

    assert services.oxen_manager.init_calls == []


def test_create_untracked_dataset_uses_preference_without_requiring_oxen(
    tmp_path: Path, monkeypatch
) -> None:
    from PySide6.QtWidgets import QDialog
    from visverity.dataset import dataset_controller as module

    services, _window, app_state, *_rest = _build_services()
    services.settings_controller = SimpleNamespace(
        get_version_new_datasets_using_oxen=lambda: True
    )
    seen_defaults: list[bool] = []

    class Dialog:
        def __init__(self, _parent, *, version_using_oxen):
            seen_defaults.append(version_using_oxen)
            self.version_using_oxen = False
            self.dataset_name = "new"
            self.dataset_location = tmp_path

        def exec(self):
            return QDialog.DialogCode.Accepted

    monkeypatch.setattr(module, "NewDatasetDialog", Dialog)
    controller = DatasetController(services)

    def reject_configuration(_dataset=None):
        raise AssertionError("Oxen configuration was requested")

    controller.require_oxen_user_configured = reject_configuration
    controller.create_new_dataset()

    assert seen_defaults == [True]
    assert app_state.dataset.current_dataset.path == tmp_path / "new"
    assert services.oxen_manager.init_calls == []
    assert services.oxen_manager.open_calls == []


def test_enable_oxen_failure_keeps_dataset_open(tmp_path: Path, monkeypatch) -> None:
    from visverity.dataset import dataset_controller as module
    from visverity.dataset.dataset import Dataset

    services, _window, app_state, *_rest = _build_services()
    dataset = Dataset.create(tmp_path / "untracked")
    app_state.dataset.current_dataset = dataset
    controller = DatasetController(services)
    controller.datasetSaveRequested.connect(
        lambda request: setattr(request, "approved", True)
    )
    controller.require_oxen_user_configured = lambda _dataset=None: True
    warnings: list[str] = []
    monkeypatch.setattr(
        module.QMessageBox,
        "warning",
        lambda _window, _title, text: warnings.append(text),
    )
    services.oxen_manager.request = lambda _action, _data, **callbacks: callbacks[
        "on_failed"
    ]("init failed")

    controller.start_oxen_tracking()

    assert len(warnings) == 1
    assert "init failed" in warnings[0]
    assert app_state.dataset.current_dataset is dataset
    assert not controller._lifecycle_active


def test_enable_oxen_staging_failure_keeps_initialized_repository_open(
    tmp_path: Path, monkeypatch
) -> None:
    from visverity.dataset import dataset_controller as module
    from visverity.dataset.dataset import Dataset

    services, _window, app_state, *_rest = _build_services()
    dataset = Dataset.create(tmp_path / "untracked")
    app_state.dataset.current_dataset = dataset
    controller = DatasetController(services)
    controller.datasetSaveRequested.connect(
        lambda request: setattr(request, "approved", True)
    )
    controller.require_oxen_user_configured = lambda _dataset=None: True
    monkeypatch.setattr(module.QMessageBox, "warning", lambda *_args: None)

    def request(action, _data, **callbacks):
        if action == "init":
            services.oxen_manager.repository_ready = True
            callbacks["on_finished"]({})
        else:
            callbacks["on_failed"]("staging failed")

    services.oxen_manager.request = request
    controller.start_oxen_tracking()

    assert services.oxen_manager.repository_ready
    assert services.oxen_manager.close_calls == []
    assert app_state.dataset.current_dataset is dataset
    assert not controller._lifecycle_active


def _dataset_with_real_index(tmp_path: Path) -> Any:
    from visverity.dataset.dataset_index import DatasetIndex

    def _get_index() -> DatasetIndex:
        index = DatasetIndex(tmp_path / "index.db")
        index.initialize()
        return index

    return SimpleNamespace(get_index=_get_index)


def test_require_oxen_user_configured_registers_system_user_in_dataset(
    tmp_path: Path,
) -> None:
    services, *_rest = _build_services()
    services.oxen_manager.get_current_user = lambda: SimpleNamespace(
        user_id="jonathan", name="Jon", email="jon@example.com"
    )
    controller = DatasetController(services)
    dataset = _dataset_with_real_index(tmp_path)

    assert controller.require_oxen_user_configured(dataset) is True

    index = dataset.get_index()
    try:
        assert (
            index.find_user_by_identity(
                user_id="jonathan", name="Jon", email="jon@example.com"
            )
            is not None
        )
    finally:
        index.close()


def test_require_oxen_user_configured_prompts_for_name_and_email_when_unconfigured(
    monkeypatch,
) -> None:
    from visverity.oxen.oxen_exceptions import OxenNoUserConfiguredError
    from visverity.dataset import dataset_controller as dataset_controller_module

    services, *_rest = _build_services()
    configured: list[tuple[str, str]] = []
    state = {"configured": False}

    def _get_current_user() -> Any:
        if not state["configured"]:
            raise OxenNoUserConfiguredError()
        return SimpleNamespace(user_id="jonathan", name="Jon", email="jon@example.com")

    def _set_user_config(name: str, email: str) -> None:
        configured.append((name, email))
        state["configured"] = True

    services.oxen_manager.get_current_user = _get_current_user
    services.oxen_manager.set_user_config = _set_user_config

    class _Dialog:
        def __init__(self, *, parent: Any = None) -> None:
            del parent

        def exec(self) -> Any:
            return dataset_controller_module.QDialog.DialogCode.Accepted

        def get_data(self) -> tuple[str, str]:
            return "Jon", "jon@example.com"

    monkeypatch.setattr(dataset_controller_module, "OxenUserConfigInputDialog", _Dialog)
    controller = DatasetController(services)

    assert controller.require_oxen_user_configured() is True
    assert configured == [("Jon", "jon@example.com")]


def test_require_oxen_user_configured_returns_false_when_dialog_rejected(
    monkeypatch,
) -> None:
    from visverity.oxen.oxen_exceptions import OxenNoUserConfiguredError
    from visverity.dataset import dataset_controller as dataset_controller_module

    services, *_rest = _build_services()

    def _raise() -> Any:
        raise OxenNoUserConfiguredError()

    services.oxen_manager.get_current_user = _raise

    class _Dialog:
        def __init__(self, *, parent: Any = None) -> None:
            del parent

        def exec(self) -> Any:
            return dataset_controller_module.QDialog.DialogCode.Rejected

    monkeypatch.setattr(dataset_controller_module, "OxenUserConfigInputDialog", _Dialog)

    assert DatasetController(services).require_oxen_user_configured() is False


@pytest.mark.parametrize("action", ["close", "switch"])
def test_release_saves_before_lock_without_export(
    tmp_path, monkeypatch, action
) -> None:
    from visverity.dataset.dataset import Dataset

    services, _window, state, *_rest = _build_services()
    dataset = Dataset.create(tmp_path / "old")
    state.dataset.current_dataset = dataset
    controller = DatasetController(services)
    calls = []

    def prepare(request) -> None:
        assert not state.dataset.operation_active
        assert state.dataset.current_dataset is dataset
        index = dataset.get_index()
        try:
            index.upsert_class(class_id=1, name="saved edit", color=None)
        finally:
            index.close()
        calls.append("saved")
        request.approved = True

    controller.datasetSaveRequested.connect(prepare)
    monkeypatch.setattr(
        dataset,
        "archive_dataset_index",
        lambda **kwargs: pytest.fail("Must not export"),
    )
    services.oxen_manager.repository_ready = True
    original_close = services.oxen_manager.close

    def close_repository(**callbacks):
        assert calls == ["saved"]
        original_close(**callbacks)

    services.oxen_manager.close = close_repository
    if action == "close":
        controller.close_active_dataset()
        assert state.dataset.current_dataset is None
    else:
        replacement = _FakeDataset(tmp_path / "new")
        assert controller.set_active_dataset(replacement)
        assert state.dataset.current_dataset is replacement

    index = dataset.get_index()
    try:
        assert index.list_classes()[0].name == "saved edit"
        assert index.archive_needs_refresh()
    finally:
        index.close()


@pytest.mark.parametrize("action", ["close", "switch"])
def test_release_is_canceled_when_save_preparation_fails(tmp_path, action) -> None:
    from visverity.dataset.dataset import Dataset

    services, _window, state, *_rest = _build_services()
    dataset = Dataset.create(tmp_path / "old")
    state.dataset.current_dataset = dataset
    controller = DatasetController(services)
    controller.datasetSaveRequested.connect(
        lambda request: setattr(request, "approved", False)
    )
    services.oxen_manager.repository_ready = True

    if action == "close":
        controller.close_active_dataset()
    else:
        assert not controller.set_active_dataset(_FakeDataset(tmp_path / "new"))

    assert state.dataset.current_dataset is dataset
    assert not state.dataset.operation_active
    assert services.oxen_manager.close_calls == []


def test_release_requires_connected_save_preparation(tmp_path) -> None:
    services, _window, state, *_rest = _build_services()
    state.dataset.current_dataset = _FakeDataset(tmp_path / "old")

    with pytest.raises(RuntimeError, match="preparation is not connected"):
        DatasetController(services).close_active_dataset()


@pytest.mark.parametrize("action", ["close", "switch"])
def test_release_flushes_active_brush_before_suspending_dataset(
    tmp_path, qtbot, action
) -> None:
    import numpy as np

    from visverity.dataset.dataset import Dataset
    from visverity.ui.main_window.main_window_controller import MainWindowController

    services, _window, state, *_rest = _build_services()
    dataset = Dataset.create(tmp_path / "old")
    state.dataset.current_dataset = dataset
    window = MainWindowController(state)
    qtbot.addWidget(window)
    window._annotation_workflow_controller = SimpleNamespace()
    controller = DatasetController(services)
    controller.datasetSaveRequested.connect(window._prepare_dataset_save)
    brush = window.annotation_view_controller._mode_handlers["brush"]
    brush._session_key = "id:1"
    brush._session_before_mask = np.zeros((2, 2), dtype=np.uint8)
    brush._session_mask = np.ones((2, 2), dtype=np.uint8)
    brush._session_dirty = True
    saved = []

    def save_brush(key, before, after):
        assert not state.dataset.operation_active
        assert state.dataset.current_dataset is dataset
        saved.append((key, before.copy(), after.copy()))
        return key

    window.annotation_view_controller.set_mask_edit_handlers(
        on_request_apply_mask_brush=save_brush
    )
    if action == "close":
        controller.close_active_dataset()
        assert state.dataset.current_dataset is None
    else:
        replacement = _FakeDataset(tmp_path / "new")
        assert controller.set_active_dataset(replacement)
        assert state.dataset.current_dataset is replacement

    assert len(saved) == 1
    assert saved[0][0] == "id:1"
    assert np.array_equal(saved[0][1], np.zeros((2, 2)))
    assert np.array_equal(saved[0][2], np.ones((2, 2)))


@pytest.mark.parametrize("action", ["close", "switch"])
def test_release_stops_when_brush_flush_fails(tmp_path, monkeypatch, qtbot, action):
    from visverity.dataset.dataset import Dataset
    from visverity.ui.main_window import main_window_controller as module

    services, _window, state, *_rest = _build_services()
    dataset = Dataset.create(tmp_path / "old")
    state.dataset.current_dataset = dataset
    window = module.MainWindowController(state)
    qtbot.addWidget(window)
    window._annotation_workflow_controller = SimpleNamespace()
    controller = DatasetController(services)
    controller.datasetSaveRequested.connect(window._prepare_dataset_save)
    errors = []

    def fail_flush():
        raise OSError("disk full")

    monkeypatch.setattr(
        window.annotation_view_controller, "flush_brush_session", fail_flush
    )
    monkeypatch.setattr(
        module.QMessageBox, "critical", lambda *args: errors.append(args[2])
    )
    if action == "close":
        controller.close_active_dataset()
    else:
        assert not controller.set_active_dataset(_FakeDataset(tmp_path / "new"))

    assert state.dataset.current_dataset is dataset
    assert not state.dataset.operation_active
    assert "disk full" in errors[0]


def test_enabling_tracking_stops_when_saving_active_edits_fails(tmp_path) -> None:
    from visverity.dataset.dataset import Dataset

    services, _window, state, *_rest = _build_services()
    dataset = Dataset.create(tmp_path / "old")
    state.dataset.current_dataset = dataset
    controller = DatasetController(services)
    controller.require_oxen_user_configured = lambda _dataset=None: True
    controller.datasetSaveRequested.connect(
        lambda request: setattr(request, "approved", False)
    )

    controller.start_oxen_tracking()

    assert state.dataset.current_dataset is dataset
    assert services.oxen_manager.init_calls == []
    assert not state.dataset.operation_active


def test_switch_waits_for_explicit_close_after_brush_save_failure(tmp_path, qtbot):
    import numpy as np

    from visverity.dataset.dataset import Dataset
    from visverity.ui.main_window.main_window_controller import MainWindowController

    services, _window, state, *_rest = _build_services()
    dataset = Dataset.create(tmp_path / "old")
    state.dataset.current_dataset = dataset
    window = MainWindowController(state)
    qtbot.addWidget(window)
    window._services = services
    window._annotation_workflow_controller = SimpleNamespace()
    controller = DatasetController(services)
    services.dataset_controller = controller
    controller.datasetSaveRequested.connect(window._prepare_dataset_save)
    brush = window.annotation_view_controller._mode_handlers["brush"]
    brush._session_key = "id:1"
    brush._session_before_mask = np.zeros((2, 2), dtype=np.uint8)
    brush._session_mask = np.ones((2, 2), dtype=np.uint8)
    brush._session_dirty = True

    def failed_save(key, before, after):
        window._annotation_save_failure_started(dataset)
        window._annotation_save_close_requested(dataset)
        return None

    window.annotation_view_controller.set_mask_edit_handlers(
        on_request_apply_mask_brush=failed_save
    )
    assert not controller.set_active_dataset(_FakeDataset(tmp_path / "new"))
    assert state.dataset.current_dataset is dataset
    qtbot.waitUntil(lambda: state.dataset.current_dataset is None)


@pytest.mark.parametrize("tracked", [False, True])
def test_new_dataset_is_not_created_when_active_edits_cannot_be_saved(
    tmp_path, monkeypatch, tracked
) -> None:
    from PySide6.QtWidgets import QDialog

    from visverity.dataset import dataset_controller as module
    from visverity.dataset.dataset import Dataset

    services, _window, state, *_rest = _build_services()
    dataset = Dataset.create(tmp_path / "old")
    state.dataset.current_dataset = dataset
    services.settings_controller = SimpleNamespace(
        get_version_new_datasets_using_oxen=lambda: tracked
    )

    class Dialog:
        def __init__(self, _parent, *, version_using_oxen):
            self.version_using_oxen = version_using_oxen
            self.dataset_name = "new"
            self.dataset_location = tmp_path

        def exec(self):
            return QDialog.DialogCode.Accepted

    monkeypatch.setattr(module, "NewDatasetDialog", Dialog)
    controller = DatasetController(services)
    controller.require_oxen_user_configured = lambda _dataset=None: True
    controller.datasetSaveRequested.connect(
        lambda request: setattr(request, "approved", False)
    )

    controller.create_new_dataset()

    assert state.dataset.current_dataset is dataset
    assert not (tmp_path / "new").exists()
    assert services.oxen_manager.close_calls == []


def test_open_does_not_prepare_candidate_if_active_save_fails(tmp_path) -> None:
    from visverity.dataset.dataset import Dataset

    services, _window, state, *_rest = _build_services()
    current = Dataset.create(tmp_path / "old")
    candidate = Dataset.create(tmp_path / "new")
    state.dataset.current_dataset = current
    controller = DatasetController(services)
    controller.datasetSaveRequested.connect(
        lambda request: setattr(request, "approved", False)
    )
    (candidate.path / ".oxen").mkdir()

    controller.open_dataset_path(candidate.path)

    assert state.dataset.current_dataset is current
    assert not state.dataset.operation_active
    assert services.oxen_manager.open_calls == []
