from __future__ import annotations

from dataclasses import dataclass, field

from visverity.extensions.extension_protocols import ExtensionContext, VisVerityExtension


@dataclass(slots=True)
class ExtensionHost:
    """Registers and initializes optional extensions in a deterministic order."""

    _extensions: list[VisVerityExtension] = field(default_factory=list, init=False, repr=False)
    _initialized: bool = field(default=False, init=False, repr=False)

    def register(self, extension: VisVerityExtension) -> None:
        if self._initialized:
            raise RuntimeError("Extensions cannot be registered after initialization")

        extension_id = str(getattr(extension, "extension_id", "")).strip()
        display_name = str(getattr(extension, "display_name", "")).strip()
        if not extension_id:
            raise ValueError("Extension must define a non-empty extension_id")
        if not display_name:
            raise ValueError("Extension must define a non-empty display_name")
        if any(existing.extension_id == extension_id for existing in self._extensions):
            raise ValueError(f"Duplicate extension_id: {extension_id}")

        self._extensions.append(extension)

    def initialize_all(self, context: ExtensionContext) -> None:
        if self._initialized:
            raise RuntimeError("ExtensionHost has already been initialized")

        self._initialized = True
        for extension in self._extensions:
            extension.initialize(context)

    @property
    def extensions(self) -> tuple[VisVerityExtension, ...]:
        return tuple(self._extensions)