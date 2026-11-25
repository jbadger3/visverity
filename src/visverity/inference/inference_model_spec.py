from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from visverity.inference.backend_ids import BackendId, SUPPORTED_BACKEND_IDS

if TYPE_CHECKING:
    from visverity.inference.protocol import WorkerRuntimeSpec


@dataclass(frozen=True, slots=True)
class LicenseInfo:
    license_id: str | None = None
    name: str | None = None
    url: str | None = None


@dataclass(frozen=True, slots=True)
class ArtifactSourceSpec:
    source_type: str
    location: str
    revision: str | None = None
    allow_patterns: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not self.source_type.strip():
            raise ValueError("source_type must not be empty")
        if not self.location.strip():
            raise ValueError("location must not be empty")


@dataclass(frozen=True, slots=True)
class ArtifactFileSpec:
    artifact_id: str
    role: str
    filename: str | None = None
    required: bool = True
    companion_for: str | None = None
    checksum: str | None = None
    size_bytes: int | None = None

    def __post_init__(self) -> None:
        if not self.artifact_id.strip():
            raise ValueError("artifact_id must not be empty")
        if not self.role.strip():
            raise ValueError("role must not be empty")
        if self.size_bytes is not None and self.size_bytes < 0:
            raise ValueError("size_bytes must not be negative")


@dataclass(frozen=True, slots=True)
class ArtifactBundleSpec:
    bundle_id: str
    source: ArtifactSourceSpec
    files: tuple[ArtifactFileSpec, ...]

    def __post_init__(self) -> None:
        if not self.bundle_id.strip():
            raise ValueError("bundle_id must not be empty")

        artifact_ids = {artifact.artifact_id for artifact in self.files}
        if len(artifact_ids) != len(self.files):
            raise ValueError("artifact IDs must be unique within a bundle")
        for artifact in self.files:
            if (
                artifact.companion_for is not None
                and artifact.companion_for not in artifact_ids
            ):
                raise ValueError(
                    f"artifact {artifact.artifact_id!r} references an unknown companion"
                )


@dataclass(frozen=True, slots=True)
class ResolvedArtifact:
    artifact_id: str
    role: str
    local_path: str
    checksum: str | None = None

    def __post_init__(self) -> None:
        if not self.artifact_id.strip():
            raise ValueError("artifact_id must not be empty")
        if not self.role.strip():
            raise ValueError("role must not be empty")
        if not self.local_path.strip():
            raise ValueError("local_path must not be empty")
        if not Path(self.local_path).is_absolute():
            raise ValueError("local_path must be absolute")

    def to_dict(self) -> dict[str, str | None]:
        return {
            "artifact_id": self.artifact_id,
            "role": self.role,
            "local_path": self.local_path,
            "checksum": self.checksum,
        }


@dataclass(frozen=True, slots=True)
class ResolvedArtifactBundle:
    bundle_id: str
    artifacts: tuple[ResolvedArtifact, ...]

    def __post_init__(self) -> None:
        if not self.bundle_id.strip():
            raise ValueError("bundle_id must not be empty")
        artifact_ids = [artifact.artifact_id for artifact in self.artifacts]
        if not artifact_ids or len(set(artifact_ids)) != len(artifact_ids):
            raise ValueError("resolved artifact IDs must be nonempty and unique")
        object.__setattr__(
            self,
            "artifacts",
            tuple(sorted(self.artifacts, key=lambda artifact: artifact.artifact_id)),
        )

    def to_dict(self) -> dict[str, object]:
        return {
            "bundle_id": self.bundle_id,
            "artifacts": [artifact.to_dict() for artifact in self.artifacts],
        }

    @classmethod
    def from_dict(cls, data: object) -> ResolvedArtifactBundle:
        if not isinstance(data, dict):
            raise ValueError("resolved artifact bundle must be an object")
        raw_artifacts = data.get("artifacts")
        if not isinstance(raw_artifacts, list):
            raise ValueError("resolved artifacts must be a list")
        artifacts: list[ResolvedArtifact] = []
        for raw_artifact in raw_artifacts:
            if not isinstance(raw_artifact, dict):
                raise ValueError("resolved artifact must be an object")
            artifacts.append(
                ResolvedArtifact(
                    artifact_id=raw_artifact["artifact_id"],
                    role=raw_artifact["role"],
                    local_path=raw_artifact["local_path"],
                    checksum=raw_artifact.get("checksum"),
                )
            )
        return cls(data["bundle_id"], tuple(artifacts))


@dataclass(frozen=True, slots=True)
class ModelInputSpec:
    pass


@dataclass(frozen=True, slots=True)
class ResolvedModelSpec:
    model_id: str
    variant_id: str
    architecture_id: str
    resolved_artifacts: ResolvedArtifactBundle
    runtime: WorkerRuntimeSpec
    adapter_id: str

    def __post_init__(self) -> None:
        for field_name in ("model_id", "variant_id", "architecture_id", "adapter_id"):
            value = getattr(self, field_name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{field_name} must not be empty")

    def to_dict(self) -> dict[str, object]:
        return {
            "model_id": self.model_id,
            "variant_id": self.variant_id,
            "architecture_id": self.architecture_id,
            "adapter_id": self.adapter_id,
            "resolved_artifacts": self.resolved_artifacts.to_dict(),
            "runtime": self.runtime.to_dict(),
        }

    @classmethod
    def from_dict(cls, data: object) -> ResolvedModelSpec:
        if not isinstance(data, dict):
            raise ValueError("resolved model specification must be an object")
        from visverity.inference.protocol import WorkerRuntimeSpec

        return cls(
            model_id=data["model_id"],
            variant_id=data["variant_id"],
            architecture_id=data["architecture_id"],
            adapter_id=data["adapter_id"],
            resolved_artifacts=ResolvedArtifactBundle.from_dict(
                data["resolved_artifacts"]
            ),
            runtime=WorkerRuntimeSpec.from_dict(data["runtime"]),
        )


@dataclass(frozen=True, slots=True)
class ModelVariantSpec:
    variant_id: str
    artifact_bundle: ArtifactBundleSpec
    backend_id: BackendId
    adapter_id: str
    display_name: str | None = None
    runtime_profile_id: str | None = None
    estimated_download_bytes: int | None = None

    def __post_init__(self) -> None:
        if not self.variant_id.strip():
            raise ValueError("variant_id must not be empty")
        if self.backend_id not in SUPPORTED_BACKEND_IDS:
            raise ValueError(f"Unsupported backend_id: {self.backend_id}")
        if not isinstance(self.adapter_id, str) or not self.adapter_id.strip():
            raise ValueError("adapter_id must not be empty")
        if self.display_name is not None and not self.display_name.strip():
            raise ValueError("display_name must not be empty when provided")
        if (
            self.estimated_download_bytes is not None
            and self.estimated_download_bytes < 0
        ):
            raise ValueError("estimated_download_bytes must not be negative")


@dataclass(frozen=True, slots=True)
class ModelCatalogEntry:
    model_id: str
    display_name: str
    architecture_id: str
    task_ids: tuple[str, ...]
    variants: tuple[ModelVariantSpec, ...]
    description: str | None = None
    license_info: LicenseInfo | None = None

    def __post_init__(self) -> None:
        if not self.model_id.strip():
            raise ValueError("model_id must not be empty")
        if not self.display_name.strip():
            raise ValueError("display_name must not be empty")
        if not self.architecture_id.strip():
            raise ValueError("architecture_id must not be empty")
        if len(set(self.task_ids)) != len(self.task_ids):
            raise ValueError("task IDs must be unique within a model")

        implementation_ids = [
            (variant.variant_id, variant.backend_id) for variant in self.variants
        ]
        if len(set(implementation_ids)) != len(implementation_ids):
            raise ValueError("variant and backend IDs must be unique within a model")
