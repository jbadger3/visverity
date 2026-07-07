from __future__ import annotations

from types import SimpleNamespace

import pytest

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
