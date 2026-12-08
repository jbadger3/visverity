from __future__ import annotations

from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from visverity.projects.project_controller import ProjectController
from visverity.state.app_state import AppState, app_state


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

    def total_media(self) -> int:
        return 5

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

    def annotation_mutation(self) -> Any:
        return nullcontext()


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
            submit_worker_with_progress=submit_worker_with_progress,
        ),
        oxen_manager=oxen_manager,
    )
    return services, window, app_state, media_controller, annotations_controller, trace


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


@pytest.mark.parametrize("failure_phase", ["lock", "index", "provider"])
def test_failed_activation_preserves_previous_workspace(
    monkeypatch, failure_phase: str
) -> None:
    from contextlib import contextmanager

    from visverity.projects import project_controller as module
    from visverity.projects.external_mutation import ExternalMutationInProgress

    services, window, state, _, _, trace = _build_services()
    previous_project = SimpleNamespace(path=Path("/project/old"))
    state.project.current_project = previous_project
    state.selection.selected_image_path = Path("/project/old/media/a.png")
    state.project.selected_image_annotations = [{"id": 7}]
    state.project.is_dirty = True
    target = _FakeProject(Path("/project/new"))
    errors: list[str] = []
    monkeypatch.setattr(
        module.QMessageBox,
        "critical",
        lambda _window, _title, text: errors.append(text),
    )

    def fail() -> None:
        raise ExternalMutationInProgress("/project/new is being modified")

    @contextmanager
    def failed_lock():
        fail()
        yield

    if failure_phase == "lock":
        target.annotation_mutation = failed_lock
    elif failure_phase == "index":
        target.get_index = fail
    else:
        services.workspace_dataset_view.set_provider = lambda _provider: fail()

    controller = ProjectController(services)
    controller.set_active_project(target)

    assert errors and "/project/new" in errors[0]
    assert state.project.current_project is previous_project
    assert state.selection.selected_image_path == Path("/project/old/media/a.png")
    assert state.project.selected_image_annotations == [{"id": 7}]
    assert state.project.is_dirty
    assert trace.cache_clears == 0
    assert services.workspace_dataset_view.writer_swap_calls == 0
    assert not controller._lifecycle_active
    assert window.title == ""


def test_activation_preflights_provider_and_index_under_project_lock() -> None:
    from contextlib import contextmanager

    services, _, state, *_ = _build_services()
    target = _FakeProject(Path("/project/new"))
    events: list[str] = []
    locked = False

    @contextmanager
    def lock():
        nonlocal locked
        locked = True
        events.append("enter")
        try:
            yield
        finally:
            events.append("exit")
            locked = False

    original_get_index = target.get_index

    def get_index():
        assert locked
        events.append("index")
        return original_get_index()

    original_set_provider = services.workspace_dataset_view.set_provider

    def set_provider(provider):
        assert locked
        events.append("provider")
        original_set_provider(provider)

    target.annotation_mutation = lock
    target.get_index = get_index
    services.workspace_dataset_view.set_provider = set_provider
    ProjectController(services).set_active_project(target)
    assert events == ["enter", "index", "provider", "exit"]
    assert state.project.current_project is target


def test_activation_failure_closes_new_repository_without_discarding_workspace(
    monkeypatch,
) -> None:
    from visverity.projects import project_controller as module
    from visverity.projects.external_mutation import ExternalMutationInProgress

    services, _, state, *_ = _build_services()
    original = SimpleNamespace(path=Path("/project/old"))
    state.project.current_project = original
    state.project.is_dirty = True
    services.oxen_manager.repository_ready = True
    target = _FakeProject(Path("/project/new"))

    def failed_index():
        raise ExternalMutationInProgress("project busy")

    target.get_index = failed_index
    errors: list[str] = []
    monkeypatch.setattr(
        module.QMessageBox,
        "critical",
        lambda _window, _title, text: errors.append(text),
    )
    controller = ProjectController(services)
    controller._activate_project(target)
    assert services.oxen_manager.close_calls
    assert not services.oxen_manager.repository_ready
    assert state.project.current_project is original
    assert state.project.is_dirty
    assert errors and "previous workspace was retained" in errors[0]


def test_close_active_project_clears_state_and_controllers() -> None:
    services, window, app_state, media_controller, annotations_controller, trace = (
        _build_services()
    )
    controller = ProjectController(services)
    app_state.project.current_project = SimpleNamespace(path=Path("/tmp/demo.slproj"))
    app_state.project.is_dirty = True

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


def test_open_project_reports_external_mutation(tmp_path: Path, monkeypatch) -> None:
    from visverity.projects import project_controller as module
    from visverity.projects.external_mutation import ExternalMutationLease
    from visverity.projects.project import Project

    services, _window, app_state, *_rest = _build_services()
    previous_project = app_state.project.current_project
    project = Project.create(tmp_path / "demo")
    errors: list[str] = []
    monkeypatch.setattr(
        module.QMessageBox,
        "critical",
        lambda _window, _title, text: errors.append(text),
    )
    lease = ExternalMutationLease(project.path)
    lease.begin()
    try:
        ProjectController(services).open_project_path(project.path)
    finally:
        lease.end()
    assert len(errors) == 1
    assert str(project.path) in errors[0]
    assert "external operation" in errors[0]
    assert app_state.project.current_project is previous_project


@pytest.mark.parametrize(
    ("choice", "should_activate"),
    [
        ("No", True),
        ("Cancel", False),
    ],
)
def test_open_project_offers_recovery_for_interrupted_media_discard(
    tmp_path: Path, monkeypatch, choice: str, should_activate: bool
) -> None:
    from visverity.annotation.types import BBoxAnnotation
    from visverity.projects import project_controller as module
    from visverity.projects.project import Project
    from visverity.projects.project_index import (
        DISCARD_DELETED_MEDIA,
        ProjectIndex,
    )

    services, *_rest = _build_services()
    controller = ProjectController(services)
    project = Project.create(tmp_path / "demo")
    project.save_classes([{"id": 1, "name": "item", "color": None}])
    image = project.media_dir / "image.png"
    image.parent.mkdir(parents=True, exist_ok=True)
    image.write_bytes(b"media")
    index = project.get_index()
    try:
        media_id = index.upsert_media(rel_path="media/image.png")
    finally:
        index.close()
    assert project.save_media_annotations(
        media_id,
        [BBoxAnnotation(id=1, class_id=1, bbox=(0.0, 0.0, 1.0, 1.0))],
    ).ok
    index = project.get_index()
    try:
        index.delete_media(media_id)
        index.mark_annotation_pending(
            media_id, restore_sha256=DISCARD_DELETED_MEDIA
        )
    finally:
        index.close()

    prompts: list[str] = []
    errors: list[str] = []
    activated: list[Project] = []
    monkeypatch.setattr(
        module.QMessageBox,
        "question",
        lambda _window, title, text, *_args: (
            prompts.append(f"{title}: {text}"),
            getattr(module.QMessageBox.StandardButton, choice),
        )[1],
    )
    monkeypatch.setattr(
        module.QMessageBox,
        "critical",
        lambda _window, _title, text: errors.append(text),
    )
    controller.set_active_project = activated.append

    controller.open_project_path(project.path)

    assert len(prompts) == 1
    assert "image.png" in prompts[0]
    assert bool(activated) is should_activate
    assert errors == []
    index = (
        project.get_index()
        if should_activate
        else ProjectIndex(project.index_path)
    )
    try:
        if should_activate:
            assert index.pending_annotation_media() == []
        else:
            assert index.pending_annotation_media() == [media_id]
    finally:
        index.close()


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
    monkeypatch.setattr(
        Project,
        "pending_media_discard_recoveries",
        lambda _project: pytest.fail("Cancellation must not probe discard recovery"),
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
    controller.set_active_project = activated.append

    controller.open_project_path(project.path)
    assert controller._lifecycle_active
    qtbot.waitUntil(lambda: len(activated) == 1, timeout=10000)

    assert activated[0].project_index_valid()
    assert not controller._lifecycle_active


@pytest.mark.parametrize("upgrade", [False, True])
def test_declining_project_confirmation_does_not_submit_work(
    tmp_path, monkeypatch, upgrade
):
    from visverity.projects import project_controller as module
    from visverity.projects.project import Project

    services, *_rest = _build_services()
    controller = ProjectController(services)
    project = Project.create(tmp_path / "demo")
    if upgrade:
        project.project_descriptor_path.write_text('{"version":1}\n')
    else:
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

    assert prompts == ["Upgrade Project" if upgrade else "Restore Project Index"]
    assert project.project_descriptor_path.read_bytes() == original_descriptor
    assert project.index_path.exists() == upgrade
    assert not controller._lifecycle_active


@pytest.mark.parametrize("tracked", [False, True])
def test_project_upgrade_uses_worker_and_requests_a_followup_oxen_commit(
    tmp_path, monkeypatch, tracked
):
    from visverity.projects import project_controller as module
    from visverity.projects.project import Project

    services, *_rest = _build_services()
    controller = ProjectController(services)
    controller.require_oxen_user_configured = lambda _project=None: True
    project = Project.create(tmp_path / "demo")
    project.project_descriptor_path.write_bytes(b'{"version":1}\n')
    (project.metadata_dir / "manifest.jsonl").unlink()
    if tracked:
        (project.path / ".oxen").mkdir()
    activated, submissions, notices = [], [], []
    controller.set_active_project = activated.append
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
        ".visverity-recovery/\n.visverity-annotation.lock\n*.jsonl.tmp-*\n"
    )
    assert len(worker_options) == 1
    assert worker_options[0]["category"] == "project_index_archive"
    assert worker_options[0]["title"] == "Enable Oxen Tracking"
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
