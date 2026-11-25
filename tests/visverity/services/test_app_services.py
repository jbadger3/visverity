"""Focused contract tests for AppServices.

These tests cover the current public responsibilities of AppServices:
- core dependency construction
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, Iterator

import pytest

from visverity.services import app_services as app_services_module
from visverity.dataset import (
    EmptyWorkspaceDatasetProvider,
    EmptyWorkspaceDatasetWriter,
    WorkspaceDatasetView,
)
from visverity.services.app_services import AppServices
from visverity.state.app_state import AppState
from visverity.services.settings.settings_controller import SettingsController


class _FakeWindow:
    pass


class _FakeUndoManager:
    def __init__(self, main_window: Any, **_kwargs: Any) -> None:
        self.main_window = main_window


class _FakeSAMManager:
    def __init__(self, app_state: AppState, parent: Any = None, **_kwargs: Any) -> None:
        self.app_state = app_state
        self.parent = parent

    def set_backend(self, _backend: str) -> None:
        pass


@pytest.fixture(autouse=True)
def _reset_appservices_singleton() -> Iterator[None]:
    AppServices._instance = None
    AppServices._initialized = False
    yield
    AppServices._instance = None
    AppServices._initialized = False


def _new_services(
    window: Any | None = None, state: AppState | None = None
) -> AppServices:
    resolved_window = window or _FakeWindow()
    resolved_app_state = state or AppState()
    return AppServices(
        resolved_window,  # type: ignore
        resolved_app_state,
        recent_projects=SimpleNamespace(),  # type: ignore
        undo_manager=_FakeUndoManager(main_window=resolved_window),  # type: ignore
        sam_manager=_FakeSAMManager(resolved_app_state, parent=resolved_window),  # type: ignore
    )


def test_constructor_stores_core_services(monkeypatch) -> None:
    window = _FakeWindow()
    monkeypatch.setattr(app_services_module, "UndoManager", _FakeUndoManager)
    monkeypatch.setattr(app_services_module, "SAMManager", _FakeSAMManager)

    services = _new_services(window=window)

    assert isinstance(services.undo_manager, _FakeUndoManager)
    assert services.undo_manager.main_window is window
    assert isinstance(services.sam_manager, _FakeSAMManager)
    assert services.sam_manager.parent is window
    assert isinstance(services.settings_controller, SettingsController)


def test_constructor_initializes_workspace_dataset_view_seam(monkeypatch) -> None:
    monkeypatch.setattr(app_services_module, "UndoManager", _FakeUndoManager)
    monkeypatch.setattr(app_services_module, "SAMManager", _FakeSAMManager)

    services = _new_services()

    view = services.app_state.workspace_dataset_view
    assert isinstance(view, WorkspaceDatasetView)
    assert isinstance(view._provider, EmptyWorkspaceDatasetProvider)
    assert view.count_media() == 0
    assert isinstance(view._writer, EmptyWorkspaceDatasetWriter)
