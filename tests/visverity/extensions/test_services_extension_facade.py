from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from visverity.extensions.api import services as services_module
from visverity.extensions.api.services import ServicesExtensionFacade
from visverity.extensions.extension_protocols import ExtensionServicesAPI


def test_services_extension_facade_explicitly_inherits_protocol() -> None:
    assert ExtensionServicesAPI in ServicesExtensionFacade.__mro__


def test_log_message_forwards_formatted_message_to_debug_trace() -> None:
    calls: list[str] = []
    app_services = SimpleNamespace(debug_trace=lambda message: calls.append(message))
    facade = ServicesExtensionFacade(app_services)

    facade.log_message("Loaded extension", level="INFO")

    assert calls == ["[INFO] Loaded extension"]


def test_log_message_uses_default_level() -> None:
    calls: list[str] = []
    app_services = SimpleNamespace(debug_trace=lambda message: calls.append(message))
    facade = ServicesExtensionFacade(app_services)

    facade.log_message("Default level")

    assert calls == ["[INFO] Default level"]


def test_run_analysis_is_not_exposed_yet() -> None:
    app_services = SimpleNamespace(debug_trace=lambda _message: None)
    facade = ServicesExtensionFacade(app_services)

    with pytest.raises(NotImplementedError, match="not exposed yet"):
        facade.run_analysis("/tmp/input")


def test_run_worker_with_progress_delegates_to_runtime_jobs(monkeypatch) -> None:
    calls: list[dict[str, Any]] = []

    def _fake_submit(**kwargs: Any) -> str:
        calls.append(kwargs)
        return "job-123"

    monkeypatch.setattr(services_module, "run_tracked_worker_with_progress", _fake_submit)
    app_services = SimpleNamespace(window=object(), runtime_jobs=object())
    facade = ServicesExtensionFacade(app_services)
    worker = object()

    finished_payloads: list[dict[str, Any]] = []
    failed_messages: list[str] = []

    job_id = facade.run_worker_with_progress(
        worker=worker,  # type: ignore[arg-type]
        category="clean_masks_batch",
        on_finished=lambda payload: finished_payloads.append(payload),
        on_failed=lambda message: failed_messages.append(message),
        title="Title",
        preparing_message="Preparing",
        canceling_message="Canceling",
    )

    assert job_id == "job-123"
    assert len(calls) == 1
    assert calls[0]["window"] is app_services.window
    assert calls[0]["runtime_jobs"] is app_services.runtime_jobs
    assert calls[0]["worker"] is worker
    assert calls[0]["category"] == "clean_masks_batch"
    assert callable(calls[0]["on_finished"])
    assert callable(calls[0]["on_failed"])
    assert calls[0]["title"] == "Title"
    assert calls[0]["preparing_message"] == "Preparing"
    assert calls[0]["canceling_message"] == "Canceling"
