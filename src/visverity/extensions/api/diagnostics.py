from __future__ import annotations

from dataclasses import dataclass
import logging
from pathlib import Path
from typing import Any, Callable, Mapping, MutableMapping

from visverity.app_support.logging_runtime import get_logging_runtime
from visverity.extensions.extension_protocols import ExtensionDiagnosticsAPI


class ExtensionLogger(logging.LoggerAdapter):
    def process(
        self, msg: Any, kwargs: MutableMapping[str, Any]
    ) -> tuple[Any, MutableMapping[str, Any]]:
        extra = kwargs.get("extra", {})
        assert self.extra is not None
        kwargs["extra"] = {
            "extension_id": self.extra["extension_id"],
            "fields": extra.get("fields", {}),
        }
        return msg, kwargs


@dataclass(frozen=True, slots=True)
class DiagnosticsExtensionFacade(ExtensionDiagnosticsAPI):
    extension_id: str

    @property
    def logger(self) -> logging.LoggerAdapter:
        return ExtensionLogger(
            logging.getLogger(f"visverity.extensions.{self.extension_id}"),
            {"extension_id": self.extension_id},
        )

    @property
    def log_directory(self) -> Path:
        return get_logging_runtime().config.log_dir

    def set_level(self, level: str, *, component: str | None = None) -> None:
        get_logging_runtime().set_level(level, component=component)

    def register_sink(
        self, sink: Callable[[Mapping[str, Any]], None]
    ) -> Callable[[], None]:
        return get_logging_runtime().register_sink(sink)

    def register_provider(
        self, name: str, provider: Callable[[], dict[str, Any]]
    ) -> Callable[[], None]:
        return get_logging_runtime().register_provider(
            self.extension_id, name, provider
        )

    def export_bundle(
        self, destination: Path, *, include_crashes: bool = False
    ) -> Path:
        from visverity.app_support.diagnostics_export import export_diagnostics

        return export_diagnostics(
            get_logging_runtime(), destination, include_crashes=include_crashes
        )
