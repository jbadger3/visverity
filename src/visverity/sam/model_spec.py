from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal


SAMFamily = Literal["sam2", "sam3"]
ArtifactRole = Literal["encoder", "decoder", "config", "data"]


@dataclass(frozen=True, slots=True)
class ArtifactSpec:
    """Single artifact required by a SAM model."""

    artifact_id: str
    role: ArtifactRole
    url: str
    # Optional artifact_id that this file is paired with (for *.onnx.data companions).
    companion_for: str | None = None


@dataclass(frozen=True, slots=True)
class LicenseSpec:
    """License metadata for a SAM model family or model."""

    settings_key: str
    license_path: Path


@dataclass(frozen=True, slots=True)
class ModelSpec:
    """Normalized lightweight model specification."""

    model_id: str
    display_name: str
    family: SAMFamily
    artifacts: tuple[ArtifactSpec, ...]
    license: LicenseSpec
