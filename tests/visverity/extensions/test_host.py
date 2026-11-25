from __future__ import annotations

from types import SimpleNamespace

import pytest

from visverity.extensions.extension_protocols import ExtensionContext
from visverity.extensions.host import ExtensionHost
from visverity.extensions.api.services import ServicesExtensionFacade


class _FakeExtension:
    def __init__(self, extension_id: str, display_name: str) -> None:
        self.extension_id = extension_id
        self.display_name = display_name
        self.initialize_calls: list[ExtensionContext] = []

    def initialize(self, context: ExtensionContext) -> None:
        self.initialize_calls.append(context)


def test_register_preserves_order_and_initializes_in_order() -> None:
    host = ExtensionHost()
    first = _FakeExtension("ext.alpha", "Alpha")
    second = _FakeExtension("ext.beta", "Beta")
    context = ExtensionContext(
        ui=SimpleNamespace(),
        state=SimpleNamespace(),
        services=ServicesExtensionFacade(SimpleNamespace()),
    )

    host.register(first)
    host.register(second)
    host.initialize_all(context)

    assert host.extensions == (first, second)
    assert first.initialize_calls[0].ui is context.ui
    assert second.initialize_calls[0].state is context.state
    assert first.initialize_calls[0].services.diagnostics.extension_id == "ext.alpha"
    assert second.initialize_calls[0].services.diagnostics.extension_id == "ext.beta"


def test_register_rejects_duplicate_extension_ids() -> None:
    host = ExtensionHost()

    host.register(_FakeExtension("ext.alpha", "Alpha"))

    with pytest.raises(ValueError, match="Duplicate extension_id: ext.alpha"):
        host.register(_FakeExtension("ext.alpha", "Another Alpha"))


def test_initialize_all_rejects_late_registration() -> None:
    host = ExtensionHost()
    host.register(_FakeExtension("ext.alpha", "Alpha"))
    host.initialize_all(
        ExtensionContext(
            ui=SimpleNamespace(),
            state=SimpleNamespace(),
            services=ServicesExtensionFacade(SimpleNamespace()),
        )
    )

    with pytest.raises(RuntimeError, match="cannot be registered after initialization"):
        host.register(_FakeExtension("ext.beta", "Beta"))
