"""Diagnostics facade exposed to extensions as ``services.diagnostics``.

Provides identity-bound logging and local-only diagnostics hooks backed by the
application logging runtime.
"""

from __future__ import annotations

from dataclasses import dataclass
import logging
from pathlib import Path
from typing import Any, Callable, Mapping, MutableMapping

from visverity.app_support.logging_runtime import get_logging_runtime
from visverity.extensions.extension_protocols import ExtensionDiagnosticsAPI


class ExtensionLogger(logging.LoggerAdapter):
    """Logger adapter that tags every record with the owning extension's ID."""

    def process(self, msg: Any, kwargs: MutableMapping[str, Any]) -> tuple[Any, MutableMapping[str, Any]]:
        """Attaches ``extension_id`` and optional ``fields`` to the record's ``extra``.

        Args:
            msg: Log message, passed through unchanged.
            kwargs: Logging keyword arguments. ``extra["fields"]`` is preserved and
                all other ``extra`` keys are dropped.

        Returns:
            The unchanged message and the updated keyword arguments.
        """
        extra = kwargs.get("extra", {})
        kwargs["extra"] = {"extension_id": self.extra["extension_id"], "fields": extra.get("fields", {})}
        return msg, kwargs


@dataclass(frozen=True, slots=True)
class DiagnosticsExtensionFacade(ExtensionDiagnosticsAPI):
    """Diagnostics facade bound to a single extension identity.

    Attributes:
        extension_id: Identifier of the extension that owns this facade.
    """

    extension_id: str

    @property
    def logger(self) -> logging.LoggerAdapter:
        """Logger named ``visverity.extensions.<extension_id>``, tagged with the ID."""
        return ExtensionLogger(
            logging.getLogger(f"visverity.extensions.{self.extension_id}"),
            {"extension_id": self.extension_id},
        )

    @property
    def log_directory(self) -> Path:
        """Directory where the application writes its log files."""
        return get_logging_runtime().config.log_dir

    def set_level(self, level: str, *, component: str | None = None) -> None:
        """Sets a logging level.

        Args:
            level: Level name (e.g. ``"DEBUG"``).
            component: Logger name within the ``visverity.`` namespace to change.
                If ``None``, the root application logger is changed.

        Raises:
            RuntimeError: If the logging runtime is closed.
            ValueError: If ``component`` is outside the ``visverity.`` namespace.
        """
        get_logging_runtime().set_level(level, component=component)

    def register_sink(self, sink: Callable[[Mapping[str, Any]], None]) -> Callable[[], None]:
        """Registers a callback that receives sanitized log events.

        The sink runs on the logging thread, so it must return promptly and must
        not update Qt widgets directly.

        Args:
            sink: Callback invoked with each event.

        Returns:
            A function that unregisters the sink.

        Raises:
            RuntimeError: If the logging runtime is closed.
        """
        return get_logging_runtime().register_sink(sink)

    def register_provider(self, name: str, provider: Callable[[], dict[str, Any]]) -> Callable[[], None]:
        """Registers a diagnostic contribution included in exported bundles.

        Args:
            name: Provider name, 1 to 128 characters, unique for this extension.
            provider: Callable returning a dictionary of scalar diagnostic fields.

        Returns:
            A function that unregisters the provider.

        Raises:
            RuntimeError: If the logging runtime is closed.
            ValueError: If the name is invalid, already registered, or 32 providers
                are already registered.
        """
        return get_logging_runtime().register_provider(self.extension_id, name, provider)

    def export_bundle(self, destination: Path, *, include_crashes: bool = False) -> Path:
        """Exports a sanitized local diagnostics bundle.

        This never uploads anything; call it only after explicit user approval.

        Args:
            destination: Output path, which must not be in the internal logs directory.
            include_crashes: Whether to include crash reports.

        Returns:
            The path of the exported bundle.

        Raises:
            ValueError: If ``destination`` is in the internal logs directory.
        """
        from visverity.app_support.diagnostics_export import export_diagnostics
        return export_diagnostics(get_logging_runtime(), destination, include_crashes=include_crashes)