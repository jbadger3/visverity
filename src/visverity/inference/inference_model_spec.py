from __future__ import annotations

from dataclasses import dataclass, replace
from math import isfinite
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from visverity.inference.backend_ids import BackendId, SUPPORTED_BACKEND_IDS

if TYPE_CHECKING:
    from visverity.inference.protocol import WorkerRuntimeSpec


@dataclass(frozen=True, slots=True)
class LicenseInfo:
    license_id: str | None = None
    name: str | None = None
    url: str | None = None

    def to_dict(self) -> dict[str, str | None]:
        return {"license_id": self.license_id, "name": self.name, "url": self.url}

    @classmethod
    def from_dict(cls, data: object) -> LicenseInfo:
        if not isinstance(data, dict):
            raise ValueError("license information must be an object")
        return cls(
            license_id=data.get("license_id"),
            name=data.get("name"),
            url=data.get("url"),
        )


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

    def to_dict(self) -> dict[str, object]:
        return {
            "source_type": self.source_type,
            "location": self.location,
            "revision": self.revision,
            "allow_patterns": list(self.allow_patterns),
        }

    @classmethod
    def from_dict(cls, data: object) -> ArtifactSourceSpec:
        if not isinstance(data, dict):
            raise ValueError("artifact source must be an object")
        patterns = data.get("allow_patterns", [])
        if not isinstance(patterns, list) or not all(
            isinstance(item, str) for item in patterns
        ):
            raise ValueError("allow_patterns must be an array of strings")
        return cls(
            source_type=data["source_type"],
            location=data["location"],
            revision=data.get("revision"),
            allow_patterns=tuple(patterns),
        )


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

    def to_dict(self) -> dict[str, object]:
        return {
            "artifact_id": self.artifact_id,
            "role": self.role,
            "filename": self.filename,
            "required": self.required,
            "companion_for": self.companion_for,
            "checksum": self.checksum,
            "size_bytes": self.size_bytes,
        }

    @classmethod
    def from_dict(cls, data: object) -> ArtifactFileSpec:
        if not isinstance(data, dict):
            raise ValueError("artifact file must be an object")
        required = data.get("required", True)
        if not isinstance(required, bool):
            raise ValueError("required must be a boolean")
        return cls(
            artifact_id=data["artifact_id"],
            role=data["role"],
            filename=data.get("filename"),
            required=required,
            companion_for=data.get("companion_for"),
            checksum=data.get("checksum"),
            size_bytes=data.get("size_bytes"),
        )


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

    def to_dict(self) -> dict[str, object]:
        return {
            "bundle_id": self.bundle_id,
            "source": self.source.to_dict(),
            "files": [artifact.to_dict() for artifact in self.files],
        }

    @classmethod
    def from_dict(cls, data: object) -> ArtifactBundleSpec:
        if not isinstance(data, dict):
            raise ValueError("artifact bundle must be an object")
        files = data.get("files")
        if not isinstance(files, list):
            raise ValueError("artifact files must be an array")
        return cls(
            bundle_id=data["bundle_id"],
            source=ArtifactSourceSpec.from_dict(data["source"]),
            files=tuple(ArtifactFileSpec.from_dict(item) for item in files),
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
    """Describe preprocessing for a single image tensor input.

    Convert color, then resize/crop or letterbox to the fixed target size.
    Float inputs are divided by 255 and optionally normalized as
    ``(value - mean) / std``; uint8 inputs retain their 0-255 values. Finally,
    arrange the configured layout and batch dimension.

    Letterbox padding occurs before normalization unless pad_after_normalize
    is set. Pad values are raw 0-255 values before normalization, unit-range
    values afterward without mean/std, or normalized values afterward with
    mean/std. Padding and statistics use the configured color order.
    Center crop resizes to cover the target divided by crop_pct first.
    Center padding puts odd extra pixels on the bottom or right; bottom_right
    pads only those sides. Defaults use ImageNet normalization.
    """

    height: int = 224
    width: int = 224
    batch_size: int = 1
    layout: Literal["nchw", "nhwc"] = "nchw"
    color_order: Literal["rgb", "bgr"] = "rgb"
    dtype: Literal["float32", "float16", "uint8"] = "float32"
    resize: Literal["stretch", "letterbox", "center_crop"] = "stretch"
    interpolation: Literal["nearest", "bilinear", "bicubic"] = "bilinear"
    pad_value: tuple[float, float, float] = (0, 0, 0)
    mean: tuple[float, float, float] | None = (0.485, 0.456, 0.406)
    std: tuple[float, float, float] | None = (0.229, 0.224, 0.225)
    crop_pct: float = 0.875
    pad_position: Literal["bottom_right", "center"] = "center"
    pad_after_normalize: bool = False

    def __post_init__(self) -> None:
        """Validate the preprocessing settings and their combinations."""
        for field_name in ("height", "width", "batch_size"):
            value = getattr(self, field_name)
            if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
                raise ValueError(f"{field_name} must be a positive integer")
        for field_name, allowed in (
            ("layout", ("nchw", "nhwc")),
            ("color_order", ("rgb", "bgr")),
            ("dtype", ("float32", "float16", "uint8")),
            ("resize", ("stretch", "letterbox", "center_crop")),
            ("interpolation", ("nearest", "bilinear", "bicubic")),
            ("pad_position", ("bottom_right", "center")),
        ):
            if getattr(self, field_name) not in allowed:
                raise ValueError(f"unsupported {field_name}")
        if (
            not isinstance(self.crop_pct, (int, float))
            or isinstance(self.crop_pct, bool)
            or not isfinite(self.crop_pct)
            or not 0 < self.crop_pct <= 1
        ):
            raise ValueError("crop_pct must be a finite number in (0, 1]")
        if len(self.pad_value) != 3 or any(
            not isinstance(value, (int, float))
            or isinstance(value, bool)
            or not isfinite(value)
            for value in self.pad_value
        ):
            raise ValueError("pad_value must contain three finite numbers")
        if not isinstance(self.pad_after_normalize, bool):
            raise ValueError("pad_after_normalize must be a boolean")
        if self.pad_after_normalize and self.resize != "letterbox":
            raise ValueError("pad_after_normalize requires letterbox resize")
        if self.pad_after_normalize and self.dtype == "uint8":
            raise ValueError("uint8 inputs cannot pad after normalization")
        if not self.pad_after_normalize and any(
            not 0 <= value <= 255 for value in self.pad_value
        ):
            raise ValueError("raw_255 pad_value must be between 0 and 255")
        if (
            self.pad_after_normalize
            and self.mean is None
            and any(not 0 <= value <= 1 for value in self.pad_value)
        ):
            raise ValueError("unit pad_value must be between 0 and 1")
        if (self.mean is None) != (self.std is None):
            raise ValueError("mean and std must both be provided or both be None")
        if self.mean is not None and self.std is not None:
            if len(self.mean) != 3 or len(self.std) != 3:
                raise ValueError("mean and std must contain three values")
            if not all(
                isinstance(value, (int, float))
                and not isinstance(value, bool)
                and isfinite(value)
                for value in self.mean
            ):
                raise ValueError("mean values must be finite")
            if not all(
                isinstance(value, (int, float))
                and not isinstance(value, bool)
                and isfinite(value)
                and value > 0
                for value in self.std
            ):
                raise ValueError("std values must be finite and positive")
        if self.dtype == "uint8" and self.mean is not None:
            raise ValueError("uint8 inputs do not support normalization")
        if self.dtype == "uint8" and any(
            not float(value).is_integer() for value in self.pad_value
        ):
            raise ValueError("uint8 pad_value must contain integers")

    def to_dict(self) -> dict[str, object]:
        """Return JSON-compatible preprocessing settings."""
        return {
            "height": self.height,
            "width": self.width,
            "batch_size": self.batch_size,
            "layout": self.layout,
            "color_order": self.color_order,
            "dtype": self.dtype,
            "resize": self.resize,
            "interpolation": self.interpolation,
            "pad_value": list(self.pad_value),
            "crop_pct": self.crop_pct,
            "pad_position": self.pad_position,
            "pad_after_normalize": self.pad_after_normalize,
            "mean": list(self.mean) if self.mean is not None else None,
            "std": list(self.std) if self.std is not None else None,
        }

    @classmethod
    def from_dict(cls, data: object) -> ModelInputSpec:
        """Restore and validate JSON-compatible preprocessing settings."""
        if not isinstance(data, dict):
            raise ValueError("model input specification must be an object")
        values = data.copy()
        for field_name in ("pad_value", "mean", "std"):
            if field_name not in values:
                continue
            value = values[field_name]
            if value is not None:
                if not isinstance(value, (list, tuple)):
                    raise ValueError(f"{field_name} must be an array")
                values[field_name] = tuple(value)
        return cls(**values)

    def with_imagenet_normalization(self) -> ModelInputSpec:
        """Return a spec using ImageNet mean and standard deviation."""
        return self._with_normalization((0.485, 0.456, 0.406), (0.229, 0.224, 0.225))

    def with_inception_normalization(self) -> ModelInputSpec:
        """Return a spec mapping 0-255 pixels to the [-1, 1] range."""
        return self._with_normalization((0.5, 0.5, 0.5), (0.5, 0.5, 0.5))

    def with_clip_normalization(self) -> ModelInputSpec:
        """Return a spec using OpenAI CLIP mean and standard deviation."""
        return self._with_normalization(
            (0.48145466, 0.4578275, 0.40821073),
            (0.26862954, 0.26130258, 0.27577711),
        )

    def with_zero_one_scaling(self) -> ModelInputSpec:
        """Return a spec mapping 0-255 pixels to [0, 1] without z-scoring."""
        return self._with_normalization((0.0, 0.0, 0.0), (1.0, 1.0, 1.0))

    def with_raw_pixel_scaling(self) -> ModelInputSpec:
        """Return a spec preserving the original 0-255 pixel range."""
        if self.dtype == "uint8":
            return replace(self, mean=None, std=None)
        raw_std = 1.0 / 255.0
        return self._with_normalization((0.0, 0.0, 0.0), (raw_std, raw_std, raw_std))

    def _with_normalization(
        self,
        mean: tuple[float, float, float],
        std: tuple[float, float, float],
    ) -> ModelInputSpec:
        """Apply RGB preset statistics in the configured channel order."""
        if self.color_order == "bgr":
            mean = (mean[2], mean[1], mean[0])
            std = (std[2], std[1], std[0])
        return replace(self, mean=mean, std=std)


@dataclass(frozen=True, slots=True)
class ResolvedModelSpec:
    model_id: str
    variant_id: str
    architecture_id: str
    resolved_artifacts: ResolvedArtifactBundle
    runtime: WorkerRuntimeSpec
    adapter_id: str
    input_spec: ModelInputSpec | None = None

    def __post_init__(self) -> None:
        for field_name in ("model_id", "variant_id", "architecture_id", "adapter_id"):
            value = getattr(self, field_name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{field_name} must not be empty")
        if self.input_spec is not None and not isinstance(
            self.input_spec, ModelInputSpec
        ):
            raise ValueError("input_spec must be a model input specification")

    def to_dict(self) -> dict[str, object]:
        data: dict[str, object] = {
            "model_id": self.model_id,
            "variant_id": self.variant_id,
            "architecture_id": self.architecture_id,
            "adapter_id": self.adapter_id,
            "resolved_artifacts": self.resolved_artifacts.to_dict(),
            "runtime": self.runtime.to_dict(),
        }
        if self.input_spec is not None:
            data["input_spec"] = self.input_spec.to_dict()
        return data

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
            input_spec=(
                ModelInputSpec.from_dict(data["input_spec"])
                if data.get("input_spec") is not None
                else None
            ),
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
    input_spec: ModelInputSpec | None = None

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
        if self.input_spec is not None and not isinstance(
            self.input_spec, ModelInputSpec
        ):
            raise ValueError("input_spec must be a model input specification")

    def to_dict(self) -> dict[str, object]:
        return {
            "variant_id": self.variant_id,
            "artifact_bundle": self.artifact_bundle.to_dict(),
            "backend_id": self.backend_id,
            "adapter_id": self.adapter_id,
            "display_name": self.display_name,
            "runtime_profile_id": self.runtime_profile_id,
            "estimated_download_bytes": self.estimated_download_bytes,
            "input_spec": self.input_spec.to_dict()
            if self.input_spec is not None
            else None,
        }

    @classmethod
    def from_dict(cls, data: object) -> ModelVariantSpec:
        if not isinstance(data, dict):
            raise ValueError("model variant must be an object")
        raw_input_spec = data.get("input_spec")
        return cls(
            variant_id=data["variant_id"],
            artifact_bundle=ArtifactBundleSpec.from_dict(data["artifact_bundle"]),
            backend_id=data["backend_id"],
            adapter_id=data["adapter_id"],
            display_name=data.get("display_name"),
            runtime_profile_id=data.get("runtime_profile_id"),
            estimated_download_bytes=data.get("estimated_download_bytes"),
            input_spec=ModelInputSpec.from_dict(raw_input_spec)
            if raw_input_spec is not None
            else None,
        )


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

    def to_dict(self) -> dict[str, object]:
        """Return a versioned, JSON-compatible model manifest."""
        return {
            "schema_version": 4,
            "model_id": self.model_id,
            "display_name": self.display_name,
            "architecture_id": self.architecture_id,
            "task_ids": list(self.task_ids),
            "variants": [variant.to_dict() for variant in self.variants],
            "description": self.description,
            "license_info": self.license_info.to_dict()
            if self.license_info is not None
            else None,
        }

    @classmethod
    def from_dict(cls, data: object) -> ModelCatalogEntry:
        """Restore a supported model manifest and validate its specifications."""
        if not isinstance(data, dict):
            raise ValueError("model catalog entry must be an object")
        version = data.get("schema_version")
        if type(version) is not int or version != 4:
            raise ValueError(f"unsupported model manifest schema_version: {version!r}")
        task_ids = data.get("task_ids")
        variants = data.get("variants")
        if not isinstance(task_ids, list) or not all(
            isinstance(item, str) for item in task_ids
        ):
            raise ValueError("task_ids must be an array of strings")
        if not isinstance(variants, list):
            raise ValueError("variants must be an array")
        raw_license = data.get("license_info")
        return cls(
            model_id=data["model_id"],
            display_name=data["display_name"],
            architecture_id=data["architecture_id"],
            task_ids=tuple(task_ids),
            variants=tuple(ModelVariantSpec.from_dict(item) for item in variants),
            description=data.get("description"),
            license_info=LicenseInfo.from_dict(raw_license)
            if raw_license is not None
            else None,
        )
