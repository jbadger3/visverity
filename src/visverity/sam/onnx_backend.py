from __future__ import annotations

from pathlib import Path
import logging
import sys
from urllib.error import HTTPError
from urllib.parse import urljoin
from urllib.request import Request, urlopen

from PySide6.QtCore import Slot

from visverity.app_support import paths
from visverity.app_support.runtime.onnx_runtime import (
    CoreMLComputeUnits,
    coreml_cache_has_compiled_model,
    coreml_cache_path,
    prepare_onnx_runtime,
    select_onnx_providers,
)
from visverity.app_support.runtime.install_python_packages import InstallCanceled
from visverity.inference.protocol import WorkerRuntimeSpec
from visverity.inference.backend_ids import ONNX_BACKEND_ID
from visverity.inference.inference_model_spec import (
    ModelCatalogEntry,
    ModelVariantSpec,
    ResolvedArtifact,
    ResolvedArtifactBundle,
)
from visverity.sam.model_registry import MODEL_REGISTRY
from visverity.sam.backend_provider import SamBackendProvider
from visverity.sam.inference_process_sam_controller import InferenceProcessSamController
from visverity.sam.sam2_controller import SAM2Controller
from visverity.sam.sam3_controller import SAM3Controller
from visverity.services.runtime_jobs import BaseWorker

_logger = logging.getLogger(__name__)


def _coreml_first_load(architecture: str, artifacts: list[ResolvedArtifact]) -> bool:
    if sys.platform != "darwin" or architecture not in ("sam2", "sam3"):
        return False
    import onnxruntime as ort  # type: ignore[import-not-found]

    if "CoreMLExecutionProvider" not in select_onnx_providers(ort):
        return False
    paths = {artifact.artifact_id: Path(artifact.local_path) for artifact in artifacts}
    components: tuple[tuple[str, str | None, CoreMLComputeUnits], ...] = (
        (("encoder", None, "CPUAndGPU"), ("decoder", None, "CPUAndGPU"))
        if architecture == "sam2"
        else (
            ("image_encoder", "image_encoder_data", "CPUAndGPU"),
            ("text_encoder", "text_encoder_data", "CPUOnly"),
            ("decoder", "decoder_data", "CPUAndGPU"),
        )
    )
    return any(
        not coreml_cache_has_compiled_model(
            coreml_cache_path(
                ort,
                paths[component],
                external_data_path=paths.get(companion) if companion else None,
                coreml_model_format="MLProgram",
                coreml_compute_units=compute_units,
            )
        )
        for component, companion, compute_units in components
    )


class OnnxModelPreparationWorker(BaseWorker):
    def __init__(
        self, model_spec: ModelCatalogEntry, variant_spec: ModelVariantSpec
    ) -> None:
        super().__init__()
        self._model_spec = model_spec
        self._variant_spec = variant_spec

    def _download_artifact(self, url: str, target: Path, label: str) -> None:
        self.check_interruption_points()
        if target.is_file():
            self.progress.emit(1, 1, f"Using cached {label}")
            return
        if not url:
            raise RuntimeError(
                f"Model artifact URL is missing: {self._variant_spec.display_name or label} / {label}"
            )

        target.parent.mkdir(parents=True, exist_ok=True)
        partial = target.with_suffix(f"{target.suffix}.part")
        downloaded = partial.stat().st_size if partial.exists() else 0
        headers = {"User-Agent": "VisVerity/0.1"}
        if downloaded:
            headers["Range"] = f"bytes={downloaded}-"
        response = urlopen(Request(url, headers=headers), timeout=120)
        status = int(getattr(response, "status", 200) or 200)
        if downloaded and status != 206:
            response.close()
            partial.unlink(missing_ok=True)
            downloaded = 0
            response = urlopen(
                Request(url, headers={"User-Agent": "VisVerity/0.1"}), timeout=120
            )
            status = int(getattr(response, "status", 200) or 200)
        mode = "ab" if downloaded and status == 206 else "wb"
        with response, partial.open(mode) as stream:
            content_length = response.headers.get("Content-Length", "0")
            reported_length = int(content_length) if content_length.isdigit() else 0
            total = downloaded + reported_length if reported_length else 0
            self.progress.emit(downloaded, total, f"Downloading {label}")
            while True:
                self.check_interruption_points()
                chunk = response.read(1024 * 256)
                if not chunk:
                    break
                stream.write(chunk)
                downloaded += len(chunk)
                self.progress.emit(downloaded, total, f"Downloading {label}")
        partial.replace(target)

    @Slot()
    def run(self) -> None:
        fields = {
            "model_id": self._model_spec.model_id,
            "variant_id": self._variant_spec.variant_id,
        }
        try:
            self.check_interruption_points()
            artifact_bundle = self._variant_spec.artifact_bundle
            if artifact_bundle is None:
                raise RuntimeError(
                    "ONNX model specification is missing its artifact bundle"
                )
            runtime_path = prepare_onnx_runtime(
                should_cancel=lambda: bool(self._is_cancelled),
                on_status=lambda message: self.progress.emit(0, 0, message),
                on_output_line=lambda stream, line: self.output.emit(
                    str(stream), str(line)
                ),
            )
            resolved_artifacts: list[ResolvedArtifact] = []
            for artifact in artifact_bundle.files:
                self.check_interruption_points()
                filename = artifact.filename
                if not filename:
                    raise RuntimeError(
                        f"Unable to determine artifact file name: {artifact.artifact_id}"
                    )
                target = (
                    paths.model_checkpoints_dir(self._model_spec.architecture_id)
                    / filename
                )
                url = urljoin(artifact_bundle.source.location, filename)
                label = self._variant_spec.display_name or self._model_spec.display_name
                self._download_artifact(url, target, f"{label} {artifact.artifact_id}")
                local_path = str(target.resolve())
                resolved_artifacts.append(
                    ResolvedArtifact(
                        artifact_id=artifact.artifact_id,
                        role=artifact.role,
                        local_path=local_path,
                        checksum=artifact.checksum,
                    )
                )
            self.check_interruption_points()
            self.finished.emit(
                {
                    "resolved_artifacts": ResolvedArtifactBundle(
                        bundle_id=artifact_bundle.bundle_id,
                        artifacts=tuple(resolved_artifacts),
                    ),
                    "runtime_spec": WorkerRuntimeSpec(
                        backend=ONNX_BACKEND_ID,
                        runtime_path=str(runtime_path)
                        if runtime_path is not None
                        else None,
                    ),
                    "coreml_first_load": _coreml_first_load(
                        self._model_spec.architecture_id, resolved_artifacts
                    ),
                    "canceled": False,
                }
            )
        except (InterruptedError, InstallCanceled):
            self.finished.emit({"canceled": True})
        except HTTPError as exc:
            _logger.exception("SAM artifact download failed", extra={"fields": fields})
            self.failed.emit(
                f"Failed to prepare {self._variant_spec.display_name or self._model_spec.display_name}: {exc}"
            )
        except Exception as exc:
            _logger.exception("SAM preparation failed", extra={"fields": fields})
            self.failed.emit(str(exc))


def create_onnx_backend() -> SamBackendProvider:
    def create_proxy(spec: ModelCatalogEntry) -> InferenceProcessSamController:
        controller_type = {
            "sam2": SAM2Controller,
            "sam3": SAM3Controller,
        }.get(spec.architecture_id)
        if controller_type is None:
            raise ValueError(
                f"Unsupported ONNX SAM architecture: {spec.architecture_id}"
            )
        return InferenceProcessSamController(
            max_box_prompts=controller_type.max_box_prompts
        )

    def prepare_worker(
        spec: ModelCatalogEntry, variant: ModelVariantSpec
    ) -> OnnxModelPreparationWorker:
        return OnnxModelPreparationWorker(spec, variant)

    return SamBackendProvider(
        models=tuple(MODEL_REGISTRY),
        prepare_worker=prepare_worker,
        create_proxy=create_proxy,
    )
