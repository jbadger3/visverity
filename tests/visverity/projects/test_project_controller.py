from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from visverity.projects.project_controller import ProjectController
from visverity.state.app_state import AppState


@pytest.fixture
def accept_index_recovery(monkeypatch):
    from visverity.projects import project_controller as module

    prompts = []

    def confirm(_parent, title, text, *args):
        assert title == "Restore Project Index"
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
    from visverity.projects import project_controller as module
    from visverity.projects.project import Project, ProjectAccessMode

    services, window, *_ = _build_services()
    controller = ProjectController(services)
    project = Project.create(tmp_path / "demo")
    project.recovered_missing_classes = [(7, "Missing class (ID 7)")]
    if historical:
        project.set_access_mode(ProjectAccessMode.HISTORICAL_READ_ONLY)
    notices = []
    monkeypatch.setattr(
        module.QMessageBox,
        "warning",
        lambda parent, title, text: notices.append((parent, title, text)),
    )
    monkeypatch.setattr(controller, "set_active_project", lambda _project: True)
    if historical:
        monkeypatch.setattr(
            module,
            "run_tracked_worker_with_progress",
            lambda **kwargs: kwargs["on_finished"]({"project": project}),
        )
    else:
        monkeypatch.setattr(Project, "open", lambda _path: project)

    controller._prepare_project_open(project, 3, historical=historical)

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


class _FakeProject:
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
        set_project_calls=[],
        clear_calls=0,
    )

    def _set_project(project: Any) -> None:
        media_controller.set_project_calls.append(project)

    def _clear_media() -> None:
        media_controller.clear_calls += 1

    media_controller.set_project = _set_project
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
        recent_projects=SimpleNamespace(
            add_project_calls=[],
            add_project=lambda path: services.recent_projects.add_project_calls.append(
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


def test_project_lifecycle_respects_shared_operation_state() -> None:
    services, _window, state, *_rest = _build_services()
    state.project.operation_active = True
    controller = ProjectController(services)

    with pytest.raises(RuntimeError, match="current repository operation"):
        controller.close_active_project()

    assert state.project.operation_active


def test_set_active_project_updates_state_and_ui() -> None:
    services, window, app_state, media_controller, annotations_controller, trace = (
        _build_services()
    )
    controller = ProjectController(services)
    project = _FakeProject(Path("/tmp/demo.slproj"), name="Demo")

    app_state.selection.selected_image_path = Path("/tmp/old.png")
    app_state.selection.selected_annotation_keys = ["id:1"]
    app_state.project.selected_image_annotations = [{"id": 9}]
    app_state.project.annotation_visibility = {"id:1": True}
    app_state.project.is_dirty = True

    controller.set_active_project(project)

    assert app_state.project.current_project is project
    assert app_state.selection.selected_image_path is None
    assert app_state.selection.selected_annotation_keys == []
    assert app_state.project.selected_image_annotations == []
    assert app_state.project.annotation_visibility == {}
    assert app_state.project.is_dirty is False
    assert trace.cache_clears == 1
    assert services.workspace_dataset_view.provider_swap_calls == 1
    assert services.workspace_dataset_view.writer_swap_calls == 1
    assert window.title == "Demo - VisVerity"
    assert "Opened project" in window.statusBar().messages[0][0]
    assert services.oxen_manager.open_calls == []


def test_close_active_project_clears_state_and_controllers() -> None:
    services, window, app_state, media_controller, annotations_controller, trace = (
        _build_services()
    )
    controller = ProjectController(services)
    app_state.project.current_project = SimpleNamespace(path=Path("/tmp/demo.slproj"))
    app_state.project.is_dirty = True
    controller.projectSaveRequested.connect(
        lambda request: setattr(request, "approved", True)
    )

    controller.close_active_project()

    assert app_state.project.current_project is None
    assert app_state.selection.selected_image_path is None
    assert app_state.project.is_dirty is False
    assert trace.undo_clears == 1
    assert services.workspace_dataset_view.provider_swap_calls == 1
    assert services.workspace_dataset_view.writer_swap_calls == 1
    assert window.title == "VisVerity"
    assert "Closed project" in window.statusBar().messages[0][0]


def test_open_project_path_rejects_non_project_folder(monkeypatch) -> None:
    from visverity.projects import project_controller as project_controller_module

    (
        services,
        _window,
        _app_state,
        _media_controller,
        _annotations_controller,
        _trace,
    ) = _build_services()
    controller = ProjectController(services)
    warnings: list[tuple[str, str]] = []

    monkeypatch.setattr(
        project_controller_module.QMessageBox,
        "warning",
        lambda _window, title, text: warnings.append((title, text)),
    )

    controller.open_project_path(Path("/tmp/not-a-project"))

    assert len(warnings) == 1
    assert warnings[0][0] == "Open Project"


@pytest.mark.parametrize(
    "outcome",
    ["malformed", "missing_state", "probe_failed", "state_failed"],
)
def test_tracked_open_preflight_fails_before_project_preparation(
    tmp_path, monkeypatch, outcome
):
    from visverity.projects import project_controller as module
    from visverity.projects.project import Project

    services, _window, app_state, *_rest = _build_services()
    controller = ProjectController(services)
    project = Project.create(tmp_path / "demo")
    (project.path / ".oxen").mkdir()
    project.project_descriptor_path.write_text('{"version":1}\n')
    project.index_path.unlink()
    before = {
        path.relative_to(project.path): path.read_bytes()
        for path in project.path.rglob("*")
        if path.is_file()
    }
    current = app_state.project.current_project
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
    controller.set_active_project = lambda _project: pytest.fail("Must not activate")

    controller.open_project_path(project.path)
    assert controller._lifecycle_active
    assert probe.path == project.path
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
    assert app_state.project.current_project is current
    assert not probe.worker_running
    assert before == {
        path.relative_to(project.path): path.read_bytes()
        for path in project.path.rglob("*")
        if path.is_file()
    }


@pytest.mark.parametrize("version", [1, 2])
@pytest.mark.parametrize("index_state", ["stale", "missing", "corrupt"])
def test_detached_open_rebuilds_read_only_without_writing_sources(
    tmp_path, monkeypatch, version, index_state, legacy_archive
):
    from visverity.projects import project_controller as module
    from visverity.projects.project import Project, ProjectAccessMode

    services, _window, state, *_rest = _build_services()
    controller = ProjectController(services)
    project = Project.create(tmp_path / "demo")
    (project.path / ".oxen").mkdir()
    project.save_classes([{"id": 1, "name": "Committed"}])
    project.archive_project_index()
    legacy_archive(project.metadata_dir, version)
    project.save_classes([{"id": 1, "name": "Stale local index"}])
    project.project_descriptor_path.write_text(f'{{"version":{version}}}\n')
    if index_state == "missing":
        project.index_path.unlink()
    elif index_state == "corrupt":
        project.index_path.write_bytes(b"corrupt")
    before = {
        path.relative_to(project.path): path.read_bytes()
        for path in project.path.rglob("*")
        if path.is_file() and not path.name.startswith("project_index.sqlite")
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
    controller.activeProjectChanged.connect(activated.append)
    monkeypatch.setattr(
        module,
        "run_tracked_worker_with_progress",
        lambda **kwargs: submissions.append(kwargs),
    )

    controller.open_project_path(project.path)
    probe.open_callbacks["on_finished"]({})
    probe.detached_callbacks["on_finished"]({"value": True})

    assert controller._lifecycle_active
    submission = submissions[0]
    worker = submission["worker"]
    assert worker.cancelable
    worker.finished.connect(submission["on_finished"])
    worker.run()

    opened = state.project.current_project
    assert opened.access_mode is ProjectAccessMode.HISTORICAL_READ_ONLY
    assert opened.load_classes()[0]["name"] == "Committed"
    assert activated == [opened]
    assert not controller._lifecycle_active
    assert services.oxen_manager.open_calls == [project.path]
    assert before == {
        path.relative_to(project.path): path.read_bytes()
        for path in project.path.rglob("*")
        if path.is_file() and not path.name.startswith("project_index.sqlite")
    }


@pytest.mark.parametrize("failure", ["corrupt_archive", "cancelled"])
def test_detached_open_failure_keeps_current_project_and_index(
    tmp_path, monkeypatch, failure
):
    from visverity.projects import project_controller as module
    from visverity.projects.project import Project

    services, _window, state, *_rest = _build_services()
    controller = ProjectController(services)
    current = _FakeProject(tmp_path / "current")
    state.project.current_project = current
    controller.projectSaveRequested.connect(
        lambda request: setattr(request, "approved", True)
    )
    project = Project.create(tmp_path / "historical")
    (project.path / ".oxen").mkdir()
    project.save_classes([{"id": 1, "name": "Committed"}])
    project.archive_project_index()
    if failure == "corrupt_archive":
        csv = project.metadata_dir / "classes.csv"
        csv.write_bytes(csv.read_bytes().replace(b"Committed", b"Corrupted"))
    before = {
        path.relative_to(project.path): path.read_bytes()
        for path in project.path.rglob("*")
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
    controller.open_project_path(project.path)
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
    assert state.project.current_project is current
    assert not controller._lifecycle_active
    assert not state.project.operation_active
    assert services.oxen_manager.close_calls == []
    assert before == {
        path.relative_to(project.path): path.read_bytes()
        for path in project.path.rglob("*")
        if path.is_file()
    }


def test_tracked_open_uses_active_repository_for_checkout_probe(tmp_path, monkeypatch):
    from visverity.projects import project_controller as module
    from visverity.projects.project import Project

    services, *_rest = _build_services()
    controller = ProjectController(services)
    project = Project.create(tmp_path / "demo")
    (project.path / ".oxen").mkdir()
    services.oxen_manager.repository_ready = True
    services.oxen_manager.active_repo_path = project.path.resolve()
    callbacks = {}
    services.oxen_manager.is_detached = lambda **kwargs: callbacks.update(kwargs)
    monkeypatch.setattr(
        module,
        "OxenManager",
        lambda: pytest.fail("Do not reopen the active repo"),
        raising=False,
    )
    monkeypatch.setattr(module.QMessageBox, "warning", lambda *_args: None)
    controller.set_active_project = lambda _project: pytest.fail("Must not activate")
    prepared = []
    controller._prepare_project_open = lambda candidate, _version, **kwargs: (
        prepared.append((candidate.path, kwargs))
    )

    controller.open_project_path(project.path)
    assert controller._lifecycle_active
    callbacks["on_finished"]({"value": True})

    assert not controller._lifecycle_active
    assert prepared == [(project.path, {"historical": True})]


def test_tracked_open_rejects_unavailable_active_repository(tmp_path, monkeypatch):
    from visverity.projects import project_controller as module
    from visverity.projects.project import Project

    services, *_rest = _build_services()
    controller = ProjectController(services)
    project = Project.create(tmp_path / "demo")
    (project.path / ".oxen").mkdir()
    services.oxen_manager.repository_ready = False
    services.oxen_manager.active_repo_path = project.path.resolve()
    monkeypatch.setattr(
        module, "OxenManager", lambda: pytest.fail("Do not reopen the active repo")
    )
    warnings = []
    monkeypatch.setattr(
        module.QMessageBox,
        "warning",
        lambda _parent, _title, text: warnings.append(text),
    )

    controller.open_project_path(project.path)

    assert warnings and "unavailable" in warnings[0].lower()
    assert not controller._lifecycle_active


def test_tracked_open_waits_for_probe_exit_before_continuing(tmp_path, monkeypatch):
    from visverity.projects import project_controller as module
    from visverity.projects.project import Project

    services, *_rest = _build_services()
    controller = ProjectController(services)
    project = Project.create(tmp_path / "demo")
    (project.path / ".oxen").mkdir()
    probe = _FakeCheckoutProbe()
    stops, warnings = [], []
    prepared = []
    controller._prepare_project_open = lambda candidate, _version, **kwargs: (
        prepared.append((candidate.path, kwargs))
    )
    probe.stop_worker = lambda: stops.append(True)
    monkeypatch.setattr(module, "OxenManager", lambda: probe)
    monkeypatch.setattr(
        module.QMessageBox,
        "warning",
        lambda _parent, _title, text: warnings.append(text),
    )
    controller.open_project_path(project.path)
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
    assert prepared == [(project.path, {"historical": True})]


def test_malformed_oxen_marker_cannot_bypass_preflight(tmp_path, monkeypatch):
    from visverity.projects import project_controller as module
    from visverity.projects.project import Project

    services, *_rest = _build_services()
    controller = ProjectController(services)
    project = Project.create(tmp_path / "demo")
    (project.path / ".oxen").write_text("not a repository")
    probe = _FakeCheckoutProbe()
    monkeypatch.setattr(module, "OxenManager", lambda: probe)
    warnings = []
    monkeypatch.setattr(
        module.QMessageBox,
        "warning",
        lambda _parent, _title, text: warnings.append(text),
    )
    controller.set_active_project = lambda _project: pytest.fail("Must not activate")

    controller.open_project_path(project.path)
    probe.open_callbacks["on_failed"]("Not an Oxen repository")

    assert warnings and "checkout" in warnings[0].lower()
    assert not controller._lifecycle_active


def test_tracked_open_reports_descriptor_changes_during_preflight(
    tmp_path, monkeypatch
):
    from visverity.projects import project_controller as module
    from visverity.projects.project import Project

    services, *_rest = _build_services()
    controller = ProjectController(services)
    project = Project.create(tmp_path / "demo")
    (project.path / ".oxen").mkdir()
    probe = _FakeCheckoutProbe()
    warnings = []
    monkeypatch.setattr(module, "OxenManager", lambda: probe)
    monkeypatch.setattr(
        module.QMessageBox,
        "warning",
        lambda _parent, _title, text: warnings.append(text),
    )
    controller.set_active_project = lambda _project: pytest.fail("Must not activate")

    controller.open_project_path(project.path)
    project.project_descriptor_path.write_text('{"version":999}\n')
    probe.open_callbacks["on_finished"]({})
    probe.detached_callbacks["on_finished"]({"value": False})

    assert warnings and "version 999" in warnings[0]
    assert not controller._lifecycle_active


def test_open_project_reports_future_project_version(
    tmp_path: Path, monkeypatch
) -> None:
    from visverity.projects import project_controller as module
    from visverity.projects.project import Project

    services, _window, _app_state, *_rest = _build_services()
    project = Project.create(tmp_path / "demo")
    project.project_descriptor_path.write_text('{"version":999}', encoding="utf-8")
    warnings: list[str] = []
    monkeypatch.setattr(
        module.QMessageBox,
        "warning",
        lambda _window, _title, text: warnings.append(text),
    )

    ProjectController(services).open_project_path(project.path)

    assert len(warnings) == 1
    assert "version 999" in warnings[0]
    assert "update VisVerity" in warnings[0]


def test_open_project_reports_future_index_without_recovery(
    tmp_path: Path, monkeypatch
) -> None:
    import sqlite3

    from visverity.projects import project_controller as module
    from visverity.projects.project import Project

    services, _window, _app_state, *_rest = _build_services()
    project = Project.create(tmp_path / "demo")
    with sqlite3.connect(project.index_path) as connection:
        connection.execute("PRAGMA user_version = 999")
    before = project.index_path.read_bytes()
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

    ProjectController(services).open_project_path(project.path)

    assert len(errors) == 1
    assert "index version 999" in errors[0]
    assert project.index_path.read_bytes() == before


def test_recent_projects_preserves_unsupported_version(
    tmp_path: Path, monkeypatch
) -> None:
    from visverity.projects import recent_projects_controller as module
    from visverity.projects.project import Project

    project = Project.create(tmp_path / "demo")
    project.project_descriptor_path.write_text('{"version":999}', encoding="utf-8")
    values = {"recentProjects": [str(project.path)]}
    settings = SimpleNamespace(
        value=lambda key, default: values.get(key, default),
        setValue=lambda key, value: values.update({key: value}),
    )
    monkeypatch.setattr(module, "QSettings", lambda *_args: settings)

    assert module.RecentProjectsController().get_recent_projects() == [project.path]
    assert values["recentProjects"] == [str(project.path)]


def test_open_project_uses_worker_only_for_unavailable_index(
    tmp_path: Path, monkeypatch, accept_index_recovery
) -> None:
    from visverity.projects import project_controller as module
    from visverity.projects.project import Project

    services, _window, _app_state, *_rest = _build_services()
    controller = ProjectController(services)
    project = Project.create(tmp_path / "demo")
    monkeypatch.setattr(
        module, "OxenManager", lambda: pytest.fail("Untracked projects skip Oxen")
    )
    activated = []
    controller.set_active_project = activated.append
    submissions = []
    monkeypatch.setattr(
        module,
        "run_tracked_worker_with_progress",
        lambda **kwargs: submissions.append(kwargs),
    )

    controller.open_project_path(project.path)
    assert len(activated) == 1
    assert submissions == []

    project.index_path.unlink()
    controller.open_project_path(project.path)
    assert len(activated) == 1
    assert controller._lifecycle_active
    submission = submissions[0]
    assert submission["title"] == "Loading project .."
    worker = submission["worker"]
    assert worker.cancelable
    worker.finished.connect(submission["on_finished"])
    worker.run()
    assert not controller._lifecycle_active
    assert len(activated) == 2
    assert activated[-1].project_index_valid()


def test_open_project_worker_cancellation_preserves_current_project(
    tmp_path: Path, monkeypatch, accept_index_recovery
) -> None:
    import pytest

    from visverity.projects import project_controller as module
    from visverity.projects.project import Project

    services, _window, app_state, *_rest = _build_services()
    controller = ProjectController(services)
    project = Project.create(tmp_path / "demo")
    project.index_path.unlink()
    current = app_state.project.current_project
    submissions = []
    monkeypatch.setattr(
        module,
        "run_tracked_worker_with_progress",
        lambda **kwargs: submissions.append(kwargs),
    )
    controller.open_project_path(project.path)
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

    assert app_state.project.current_project is current
    assert not project.index_path.exists()
    assert not list(project.path.glob(".project_index.sqlite-*"))
    assert not controller._lifecycle_active


def test_open_project_recovery_runs_through_runtime_queue(
    tmp_path: Path, qtbot, accept_index_recovery
) -> None:
    from PySide6.QtWidgets import QMainWindow

    from visverity.projects.project import Project
    from visverity.services.runtime_jobs import RuntimeJobsService

    services, _window, _app_state, *_rest = _build_services()
    services.window = QMainWindow()
    qtbot.addWidget(services.window)
    services.runtime_jobs = RuntimeJobsService()
    controller = ProjectController(services)
    project = Project.create(tmp_path / "demo")
    project.index_path.unlink()
    activated = []

    def activate(project):
        activated.append(project)
        return True

    controller.set_active_project = activate

    controller.open_project_path(project.path)
    assert controller._lifecycle_active
    qtbot.waitUntil(lambda: len(activated) == 1, timeout=10000)

    assert activated[0].project_index_valid()
    assert not controller._lifecycle_active


def test_declining_index_recovery_does_not_submit_work(tmp_path, monkeypatch):
    from visverity.projects import project_controller as module
    from visverity.projects.project import Project

    services, *_rest = _build_services()
    controller = ProjectController(services)
    project = Project.create(tmp_path / "demo")
    project.index_path.unlink()
    original_descriptor = project.project_descriptor_path.read_bytes()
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
    controller.set_active_project = lambda _project: pytest.fail("Must not activate")

    controller.open_project_path(project.path)

    assert prompts == ["Restore Project Index"]
    assert project.project_descriptor_path.read_bytes() == original_descriptor
    assert not project.index_path.exists()
    assert not controller._lifecycle_active


@pytest.mark.parametrize("index_present", [True, False])
def test_declining_upgrade_opens_read_only_and_banner_upgrade_reopens_editable(
    tmp_path, monkeypatch, index_present, legacy_archive
):
    from visverity.projects import project_controller as module
    from visverity.projects.project import Project, ProjectAccessMode

    services, _window, app_state, *_rest = _build_services()
    controller = ProjectController(services)
    project = Project.create(tmp_path / "demo")
    project.save_classes([{"id": 3, "name": "cat", "color": "#123456"}])
    project.archive_project_index()
    legacy_archive(project.metadata_dir, 1)
    project.project_descriptor_path.write_bytes(b'{"version":1}\n')
    if not index_present:
        project.index_path.unlink()
    tracked = {
        path: path.read_bytes()
        for path in project.path.rglob("*")
        if path.is_file() and path != project.index_path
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
        app_state.project.current_project = opened

    controller.set_active_project = activate
    controller.require_oxen_user_configured = lambda _project=None: True

    controller.open_project_path(project.path)
    submission = submissions.pop()
    submission["worker"].finished.connect(submission["on_finished"])
    submission["worker"].run()

    viewed = activated[-1]
    assert "Choose No to open the project read-only." in prompts[-1]
    assert viewed.access_mode is ProjectAccessMode.UPGRADE_REQUIRED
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
    controller.upgrade_active_project()
    assert "Choose No" not in prompts[-1]
    assert not submissions and len(activated) == 1

    answers.append(module.QMessageBox.StandardButton.Yes)
    controller.upgrade_active_project()
    submission = submissions.pop()
    submission["worker"].finished.connect(submission["on_finished"])
    submission["worker"].run()

    upgraded = activated[-1]
    assert upgraded.was_upgraded
    assert upgraded.access_mode is ProjectAccessMode.EDITABLE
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
def test_project_upgrade_uses_worker_and_requests_a_followup_oxen_commit(
    tmp_path, monkeypatch, tracked, legacy_archive
):
    from visverity.projects import project_controller as module
    from visverity.projects.project import Project

    services, *_rest = _build_services()
    controller = ProjectController(services)
    controller.require_oxen_user_configured = lambda _project=None: True
    project = Project.create(tmp_path / "demo")
    legacy_archive(project.metadata_dir, 1)
    project.project_descriptor_path.write_bytes(b'{"version":1}\n')
    if tracked:
        (project.path / ".oxen").mkdir()
        monkeypatch.setattr(module, "OxenManager", _ImmediateCheckoutProbe)
    activated, submissions, notices = [], [], []

    def activate(project):
        activated.append(project)
        return True

    controller.set_active_project = activate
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

    controller.open_project_path(project.path)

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


def test_open_project_recovery_failure_preserves_existing_index(
    tmp_path: Path, monkeypatch, accept_index_recovery
) -> None:
    from visverity.projects import project_controller as module
    from visverity.projects.project import Project

    services, _window, app_state, *_rest = _build_services()
    controller = ProjectController(services)
    project = Project.create(tmp_path / "demo")
    project.index_path.write_bytes(b"corrupt")
    (project.metadata_dir / "classes.csv").write_text("id|name\ninvalid|class\n")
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
    current = app_state.project.current_project
    controller.open_project_path(project.path)
    submission = submissions[0]
    try:
        submission["worker"].run()
    except Exception as exc:
        submission["on_failed"](str(exc))
    else:
        raise AssertionError("Invalid metadata should fail recovery")

    assert errors
    assert app_state.project.current_project is current
    assert project.index_path.read_bytes() == b"corrupt"
    assert not controller._lifecycle_active


def test_create_initial_oxen_commit_stages_project_paths() -> None:
    (
        services,
        _window,
        _app_state,
        _media_controller,
        _annotations_controller,
        _trace,
    ) = _build_services()
    controller = ProjectController(services)
    controller._activate_project = lambda project: None
    project_path = Path("/tmp/demo.slproj")
    project = SimpleNamespace(
        path=project_path,
        project_descriptor_path=project_path / ".visverity",
        oxenignore_path=project_path / ".oxenignore",
        metadata_dir=project_path / "metadata",
        annotations_dir=project_path / "annotations",
        media_dir=project_path / "media",
    )

    controller._create_initial_oxen_commit(project)

    oxen_manager = services.oxen_manager
    assert oxen_manager.init_calls == [project_path]
    assert oxen_manager.add_calls == [
        project.project_descriptor_path,
        project.oxenignore_path,
        project.metadata_dir,
        project.annotations_dir,
        project.media_dir,
    ]
    assert oxen_manager.commit_calls == ["Initial project commit."]


def test_switch_from_tracked_to_untracked_releases_repository(tmp_path: Path) -> None:
    services, _window, app_state, *_rest = _build_services()
    controller = ProjectController(services)
    services.oxen_manager.repository_ready = True
    project = _FakeProject(tmp_path / "untracked")

    controller.set_active_project(project)

    assert services.oxen_manager.close_calls == [True]
    assert services.oxen_manager.open_calls == []
    assert app_state.project.current_project is project


def test_open_tracked_project_opens_repository(tmp_path: Path) -> None:
    services, _window, app_state, *_rest = _build_services()
    controller = ProjectController(services)
    project_path = tmp_path / "tracked"
    (project_path / ".oxen").mkdir(parents=True)
    project = _FakeProject(project_path)

    controller.set_active_project(project)

    assert services.oxen_manager.open_calls == [project_path]
    assert app_state.project.current_project is project


def test_enable_oxen_commits_existing_project_without_resetting_workspace(
    tmp_path: Path, monkeypatch
) -> None:
    from visverity.projects import project_controller as module
    from visverity.projects.index_archive_worker import ProjectIndexArchiveWorker
    from visverity.projects.project import Project

    services, _window, app_state, *_rest = _build_services()
    project = Project.create(tmp_path / "untracked")
    (project.media_dir / "image.png").write_bytes(b"image")
    project.oxenignore_path.write_text("media/private/\n*.sqlite\n")
    app_state.project.current_project = project
    controller = ProjectController(services)

    def save_pending_edits(request):
        assert not app_state.project.operation_active
        project.save_classes([{"id": 1, "name": "pending", "color": None}])
        request.approved = True

    controller.projectSaveRequested.connect(save_pending_edits)
    controller.require_oxen_user_configured = lambda _project=None: True
    enabled: list[object] = []
    controller.oxenTrackingChanged.connect(enabled.append)
    worker_options: list[dict[str, Any]] = []

    def run_worker(**kwargs: Any) -> None:
        worker_options.append(kwargs)
        assert controller._lifecycle_active
        assert services.oxen_manager.init_calls == []
        assert isinstance(kwargs["worker"], ProjectIndexArchiveWorker)
        kwargs["worker"].run()
        kwargs["on_finished"]({})

    monkeypatch.setattr(module, "run_tracked_worker_with_progress", run_worker)
    controller.start_oxen_tracking()

    assert project.oxenignore_path.read_text() == (
        "media/private/\n*.sqlite\n"
        "project_index.sqlite\nproject_index.sqlite-*\n*.sqlite-*\n"
        ".visverity-recovery/\n"
    )
    assert len(worker_options) == 1
    assert worker_options[0]["category"] == "project_index_archive"
    assert worker_options[0]["title"] == "Enable Oxen Tracking"
    assert "pending" in (project.metadata_dir / "classes.csv").read_text()
    assert services.oxen_manager.init_calls == [project.path]
    assert services.oxen_manager.add_calls == [
        project.project_descriptor_path,
        project.oxenignore_path,
        project.metadata_dir,
        project.annotations_dir,
        project.media_dir,
    ]
    assert services.oxen_manager.commit_calls == ["Initial project commit."]
    assert app_state.project.current_project is project
    assert services.workspace_dataset_view.provider_swap_calls == 0
    assert enabled == [project]


def test_enable_oxen_archive_failure_does_not_initialize_repository(
    tmp_path: Path, monkeypatch
) -> None:
    from visverity.projects import project_controller as module
    from visverity.projects.project import Project

    services, _window, app_state, *_rest = _build_services()
    project = Project.create(tmp_path / "untracked")
    app_state.project.current_project = project
    controller = ProjectController(services)
    controller.projectSaveRequested.connect(
        lambda request: setattr(request, "approved", True)
    )
    controller.require_oxen_user_configured = lambda _project=None: True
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
    app_state.project.current_project = _FakeProject(tmp_path / "untracked")
    controller = ProjectController(services)
    controller.require_oxen_user_configured = lambda _project=None: False

    controller.start_oxen_tracking()

    assert services.oxen_manager.init_calls == []


def test_create_untracked_project_uses_preference_without_requiring_oxen(
    tmp_path: Path, monkeypatch
) -> None:
    from PySide6.QtWidgets import QDialog
    from visverity.projects import project_controller as module

    services, _window, app_state, *_rest = _build_services()
    services.settings_controller = SimpleNamespace(
        get_version_new_datasets_using_oxen=lambda: True
    )
    seen_defaults: list[bool] = []

    class Dialog:
        def __init__(self, _parent, *, version_using_oxen):
            seen_defaults.append(version_using_oxen)
            self.version_using_oxen = False
            self.project_name = "new"
            self.project_location = tmp_path

        def exec(self):
            return QDialog.DialogCode.Accepted

    monkeypatch.setattr(module, "NewProjectDialog", Dialog)
    controller = ProjectController(services)

    def reject_configuration(_project=None):
        raise AssertionError("Oxen configuration was requested")

    controller.require_oxen_user_configured = reject_configuration
    controller.create_new_project()

    assert seen_defaults == [True]
    assert app_state.project.current_project.path == tmp_path / "new"
    assert services.oxen_manager.init_calls == []
    assert services.oxen_manager.open_calls == []


def test_enable_oxen_failure_keeps_project_open(tmp_path: Path, monkeypatch) -> None:
    from visverity.projects import project_controller as module
    from visverity.projects.project import Project

    services, _window, app_state, *_rest = _build_services()
    project = Project.create(tmp_path / "untracked")
    app_state.project.current_project = project
    controller = ProjectController(services)
    controller.projectSaveRequested.connect(
        lambda request: setattr(request, "approved", True)
    )
    controller.require_oxen_user_configured = lambda _project=None: True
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
    assert app_state.project.current_project is project
    assert not controller._lifecycle_active


def test_enable_oxen_staging_failure_keeps_initialized_repository_open(
    tmp_path: Path, monkeypatch
) -> None:
    from visverity.projects import project_controller as module
    from visverity.projects.project import Project

    services, _window, app_state, *_rest = _build_services()
    project = Project.create(tmp_path / "untracked")
    app_state.project.current_project = project
    controller = ProjectController(services)
    controller.projectSaveRequested.connect(
        lambda request: setattr(request, "approved", True)
    )
    controller.require_oxen_user_configured = lambda _project=None: True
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
    assert app_state.project.current_project is project
    assert not controller._lifecycle_active


def _project_with_real_index(tmp_path: Path) -> Any:
    from visverity.projects.project_index import ProjectIndex

    def _get_index() -> ProjectIndex:
        index = ProjectIndex(tmp_path / "index.db")
        index.initialize()
        return index

    return SimpleNamespace(get_index=_get_index)


def test_require_oxen_user_configured_registers_system_user_in_project(
    tmp_path: Path,
) -> None:
    services, *_rest = _build_services()
    services.oxen_manager.get_current_user = lambda: SimpleNamespace(
        user_id="jonathan", name="Jon", email="jon@example.com"
    )
    controller = ProjectController(services)
    project = _project_with_real_index(tmp_path)

    assert controller.require_oxen_user_configured(project) is True

    index = project.get_index()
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
    from visverity.projects import project_controller as project_controller_module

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
            return project_controller_module.QDialog.DialogCode.Accepted

        def get_data(self) -> tuple[str, str]:
            return "Jon", "jon@example.com"

    monkeypatch.setattr(project_controller_module, "OxenUserConfigInputDialog", _Dialog)
    controller = ProjectController(services)

    assert controller.require_oxen_user_configured() is True
    assert configured == [("Jon", "jon@example.com")]


def test_require_oxen_user_configured_returns_false_when_dialog_rejected(
    monkeypatch,
) -> None:
    from visverity.oxen.oxen_exceptions import OxenNoUserConfiguredError
    from visverity.projects import project_controller as project_controller_module

    services, *_rest = _build_services()

    def _raise() -> Any:
        raise OxenNoUserConfiguredError()

    services.oxen_manager.get_current_user = _raise

    class _Dialog:
        def __init__(self, *, parent: Any = None) -> None:
            del parent

        def exec(self) -> Any:
            return project_controller_module.QDialog.DialogCode.Rejected

    monkeypatch.setattr(project_controller_module, "OxenUserConfigInputDialog", _Dialog)

    assert ProjectController(services).require_oxen_user_configured() is False


@pytest.mark.parametrize("action", ["close", "switch"])
def test_release_saves_before_lock_without_export(
    tmp_path, monkeypatch, action
) -> None:
    from visverity.projects.project import Project

    services, _window, state, *_rest = _build_services()
    project = Project.create(tmp_path / "old")
    state.project.current_project = project
    controller = ProjectController(services)
    calls = []

    def prepare(request) -> None:
        assert not state.project.operation_active
        assert state.project.current_project is project
        index = project.get_index()
        try:
            index.upsert_class(class_id=1, name="saved edit", color=None)
        finally:
            index.close()
        calls.append("saved")
        request.approved = True

    controller.projectSaveRequested.connect(prepare)
    monkeypatch.setattr(
        project,
        "archive_project_index",
        lambda **kwargs: pytest.fail("Must not export"),
    )
    services.oxen_manager.repository_ready = True
    original_close = services.oxen_manager.close

    def close_repository(**callbacks):
        assert calls == ["saved"]
        original_close(**callbacks)

    services.oxen_manager.close = close_repository
    if action == "close":
        controller.close_active_project()
        assert state.project.current_project is None
    else:
        replacement = _FakeProject(tmp_path / "new")
        assert controller.set_active_project(replacement)
        assert state.project.current_project is replacement

    index = project.get_index()
    try:
        assert index.list_classes()[0].name == "saved edit"
        assert index.archive_needs_refresh()
    finally:
        index.close()


@pytest.mark.parametrize("action", ["close", "switch"])
def test_release_is_canceled_when_save_preparation_fails(tmp_path, action) -> None:
    from visverity.projects.project import Project

    services, _window, state, *_rest = _build_services()
    project = Project.create(tmp_path / "old")
    state.project.current_project = project
    controller = ProjectController(services)
    controller.projectSaveRequested.connect(
        lambda request: setattr(request, "approved", False)
    )
    services.oxen_manager.repository_ready = True

    if action == "close":
        controller.close_active_project()
    else:
        assert not controller.set_active_project(_FakeProject(tmp_path / "new"))

    assert state.project.current_project is project
    assert not state.project.operation_active
    assert services.oxen_manager.close_calls == []


def test_release_requires_connected_save_preparation(tmp_path) -> None:
    services, _window, state, *_rest = _build_services()
    state.project.current_project = _FakeProject(tmp_path / "old")

    with pytest.raises(RuntimeError, match="preparation is not connected"):
        ProjectController(services).close_active_project()


@pytest.mark.parametrize("action", ["close", "switch"])
def test_release_flushes_active_brush_before_suspending_project(
    tmp_path, qtbot, action
) -> None:
    import numpy as np

    from visverity.projects.project import Project
    from visverity.ui.main_window.main_window_controller import MainWindowController

    services, _window, state, *_rest = _build_services()
    project = Project.create(tmp_path / "old")
    state.project.current_project = project
    window = MainWindowController(state)
    qtbot.addWidget(window)
    window._annotation_workflow_controller = SimpleNamespace()
    controller = ProjectController(services)
    controller.projectSaveRequested.connect(window._prepare_project_save)
    brush = window.annotation_view_controller._mode_handlers["brush"]
    brush._session_key = "id:1"
    brush._session_before_mask = np.zeros((2, 2), dtype=np.uint8)
    brush._session_mask = np.ones((2, 2), dtype=np.uint8)
    brush._session_dirty = True
    saved = []

    def save_brush(key, before, after):
        assert not state.project.operation_active
        assert state.project.current_project is project
        saved.append((key, before.copy(), after.copy()))
        return key

    window.annotation_view_controller.set_mask_edit_handlers(
        on_request_apply_mask_brush=save_brush
    )
    if action == "close":
        controller.close_active_project()
        assert state.project.current_project is None
    else:
        replacement = _FakeProject(tmp_path / "new")
        assert controller.set_active_project(replacement)
        assert state.project.current_project is replacement

    assert len(saved) == 1
    assert saved[0][0] == "id:1"
    assert np.array_equal(saved[0][1], np.zeros((2, 2)))
    assert np.array_equal(saved[0][2], np.ones((2, 2)))


@pytest.mark.parametrize("action", ["close", "switch"])
def test_release_stops_when_brush_flush_fails(tmp_path, monkeypatch, qtbot, action):
    from visverity.projects.project import Project
    from visverity.ui.main_window import main_window_controller as module

    services, _window, state, *_rest = _build_services()
    project = Project.create(tmp_path / "old")
    state.project.current_project = project
    window = module.MainWindowController(state)
    qtbot.addWidget(window)
    window._annotation_workflow_controller = SimpleNamespace()
    controller = ProjectController(services)
    controller.projectSaveRequested.connect(window._prepare_project_save)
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
        controller.close_active_project()
    else:
        assert not controller.set_active_project(_FakeProject(tmp_path / "new"))

    assert state.project.current_project is project
    assert not state.project.operation_active
    assert "disk full" in errors[0]


def test_enabling_tracking_stops_when_saving_active_edits_fails(tmp_path) -> None:
    from visverity.projects.project import Project

    services, _window, state, *_rest = _build_services()
    project = Project.create(tmp_path / "old")
    state.project.current_project = project
    controller = ProjectController(services)
    controller.require_oxen_user_configured = lambda _project=None: True
    controller.projectSaveRequested.connect(
        lambda request: setattr(request, "approved", False)
    )

    controller.start_oxen_tracking()

    assert state.project.current_project is project
    assert services.oxen_manager.init_calls == []
    assert not state.project.operation_active


def test_switch_waits_for_explicit_close_after_brush_save_failure(tmp_path, qtbot):
    import numpy as np

    from visverity.projects.project import Project
    from visverity.ui.main_window.main_window_controller import MainWindowController

    services, _window, state, *_rest = _build_services()
    project = Project.create(tmp_path / "old")
    state.project.current_project = project
    window = MainWindowController(state)
    qtbot.addWidget(window)
    window._services = services
    window._annotation_workflow_controller = SimpleNamespace()
    controller = ProjectController(services)
    services.project_controller = controller
    controller.projectSaveRequested.connect(window._prepare_project_save)
    brush = window.annotation_view_controller._mode_handlers["brush"]
    brush._session_key = "id:1"
    brush._session_before_mask = np.zeros((2, 2), dtype=np.uint8)
    brush._session_mask = np.ones((2, 2), dtype=np.uint8)
    brush._session_dirty = True

    def failed_save(key, before, after):
        window._annotation_save_failure_started(project)
        window._annotation_save_close_requested(project)
        return None

    window.annotation_view_controller.set_mask_edit_handlers(
        on_request_apply_mask_brush=failed_save
    )
    assert not controller.set_active_project(_FakeProject(tmp_path / "new"))
    assert state.project.current_project is project
    qtbot.waitUntil(lambda: state.project.current_project is None)


@pytest.mark.parametrize("tracked", [False, True])
def test_new_project_is_not_created_when_active_edits_cannot_be_saved(
    tmp_path, monkeypatch, tracked
) -> None:
    from PySide6.QtWidgets import QDialog

    from visverity.projects import project_controller as module
    from visverity.projects.project import Project

    services, _window, state, *_rest = _build_services()
    project = Project.create(tmp_path / "old")
    state.project.current_project = project
    services.settings_controller = SimpleNamespace(
        get_version_new_datasets_using_oxen=lambda: tracked
    )

    class Dialog:
        def __init__(self, _parent, *, version_using_oxen):
            self.version_using_oxen = version_using_oxen
            self.project_name = "new"
            self.project_location = tmp_path

        def exec(self):
            return QDialog.DialogCode.Accepted

    monkeypatch.setattr(module, "NewProjectDialog", Dialog)
    controller = ProjectController(services)
    controller.require_oxen_user_configured = lambda _project=None: True
    controller.projectSaveRequested.connect(
        lambda request: setattr(request, "approved", False)
    )

    controller.create_new_project()

    assert state.project.current_project is project
    assert not (tmp_path / "new").exists()
    assert services.oxen_manager.close_calls == []


def test_open_does_not_prepare_candidate_if_active_save_fails(tmp_path) -> None:
    from visverity.projects.project import Project

    services, _window, state, *_rest = _build_services()
    current = Project.create(tmp_path / "old")
    candidate = Project.create(tmp_path / "new")
    state.project.current_project = current
    controller = ProjectController(services)
    controller.projectSaveRequested.connect(
        lambda request: setattr(request, "approved", False)
    )
    (candidate.path / ".oxen").mkdir()

    controller.open_project_path(candidate.path)

    assert state.project.current_project is current
    assert not state.project.operation_active
    assert services.oxen_manager.open_calls == []
