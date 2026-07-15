"""Focused contract tests for AppServices.

These tests cover the current public responsibilities of AppServices:
- core dependency construction
- annotation IO exposure
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from visverity.services import app_services as app_services_module
from visverity.annotation.annotation_io_controller import AnnotationIOController
from visverity.dataset import (
    EmptyWorkspaceDataProvider,
    EmptyWorkspaceDataWriter,
    WorkspaceDataView,
)
from visverity.services.app_services import AppServices
from visverity.state.app_state import AppState, app_state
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


@pytest.fixture(autouse=True)
def _reset_appservices_singleton() -> None:
    AppServices._instance = None
    AppServices._initialized = False
    yield
    AppServices._instance = None
    AppServices._initialized = False


def _new_services(window: Any | None = None, state: AppState | None = None) -> AppServices:
    resolved_window = window or _FakeWindow()
    resolved_app_state = state or app_state
    return AppServices(
        resolved_window,
        resolved_app_state,
        recent_projects=SimpleNamespace(),
        undo_manager=_FakeUndoManager(main_window=resolved_window),
        sam_manager=_FakeSAMManager(resolved_app_state, parent=resolved_window),
    )


def test_constructor_stores_core_services_and_annotation_io(monkeypatch) -> None:
    window = _FakeWindow()
    monkeypatch.setattr(app_services_module, "UndoManager", _FakeUndoManager)
    monkeypatch.setattr(app_services_module, "SAMManager", _FakeSAMManager)

    services = _new_services(window=window)

    assert isinstance(services.undo_manager, _FakeUndoManager)
    assert services.undo_manager.main_window is window
    assert isinstance(services.sam_manager, _FakeSAMManager)
    assert services.sam_manager.parent is window
    assert isinstance(services.settings_controller, SettingsController)
    assert isinstance(services.annotation_io, AnnotationIOController)


def test_constructor_initializes_workspace_data_view_seam(monkeypatch) -> None:
    monkeypatch.setattr(app_services_module, "UndoManager", _FakeUndoManager)
    monkeypatch.setattr(app_services_module, "SAMManager", _FakeSAMManager)

    services = _new_services()

    assert isinstance(services.workspace_data_view, WorkspaceDataView)
    assert isinstance(services.workspace_data_view._provider, EmptyWorkspaceDataProvider)
    assert services.workspace_data_view.count_media() == 0
    assert isinstance(services.workspace_data_writer, EmptyWorkspaceDataWriter)
