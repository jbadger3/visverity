from __future__ import annotations

from pathlib import Path
import hashlib
import logging
import platform
import sys
from typing import Any, Callable, Literal

from visverity.app_support.gpu_runtime import detect_linux_cuda_major_version
from visverity.app_support.paths import coreml_model_cache_dir
from visverity.app_support.runtime.install_python_packages import InstallCanceled
from visverity.app_support.runtime.runtime_management import (
    RuntimeProfile,
    build_runtime_profile_id,
    prepare_runtime,
)
from visverity.inference.backend_ids import ONNX_BACKEND_ID


ONNXRUNTIME_GPU_VERSION = "1.21.0"
CoreMLModelFormat = Literal["NeuralNetwork", "MLProgram"]
CoreMLComputeUnits = Literal["ALL", "CPUOnly", "CPUAndGPU", "CPUAndNeuralEngine"]
_logger = logging.getLogger(__name__)


def select_onnx_providers(ort: Any) -> list[str]:
    """Select available accelerators in priority order, with CPU fallback."""
    available = set(ort.get_available_providers())
    preferred = ["CUDAExecutionProvider"]
    if sys.platform == "darwin":
        preferred.append("CoreMLExecutionProvider")
    selected = [provider for provider in preferred if provider in available] + [
        "CPUExecutionProvider"
    ]
    return selected


def coreml_cache_path(
    ort: Any,
    checkpoint_path: Path,
    *,
    external_data_path: Path | None = None,
    coreml_model_format: CoreMLModelFormat = "NeuralNetwork",
    coreml_compute_units: CoreMLComputeUnits | None = None,
) -> Path:
    """Return the cache namespace for a model and its CoreML configuration."""
    fingerprint = hashlib.sha256()
    fingerprint.update(
        f"{getattr(ort, '__version__', '')}:{platform.machine()}".encode()
    )
    if coreml_model_format == "MLProgram":
        fingerprint.update(f"\0ModelFormat={coreml_model_format}".encode())
        fingerprint.update(b"\0RequireStaticInputShapes=1")
    if coreml_compute_units is not None:
        fingerprint.update(f"\0MLComputeUnits={coreml_compute_units}".encode())
    for path in (checkpoint_path, external_data_path):
        if path is not None:
            stat = path.stat()
            fingerprint.update(
                f"{path.resolve()}:{stat.st_size}:{stat.st_mtime_ns}:{stat.st_ctime_ns}".encode()
            )
    return coreml_model_cache_dir() / fingerprint.hexdigest()


def coreml_cache_has_compiled_model(cache_dir: Path) -> bool:
    """Check for compiled CoreML partitions in an ONNX Runtime cache namespace."""
    partitions = [path for path in cache_dir.glob("*/*") if path.is_dir()]
    return bool(partitions) and all(
        (partition / "model" / "compiled_model.mlmodelc").is_dir()
        for partition in partitions
    )


def create_onnx_session(
    ort: Any,
    checkpoint_path: Path,
    providers: list[str],
    *,
    label: str,
    external_data_path: Path | None = None,
    coreml_model_format: CoreMLModelFormat = "NeuralNetwork",
    coreml_compute_units: CoreMLComputeUnits | None = None,
) -> Any:
    """Create an ONNX session with persistent CoreML caching and failure diagnostics.

    Args:
        ort: The ONNX Runtime module.
        checkpoint_path: Model checkpoint to load.
        providers: Requested execution providers in priority order.
        label: Model component name for diagnostics.
        external_data_path: Optional companion containing external model weights.
        coreml_model_format: CoreML model format, when using the CoreML provider.
        coreml_compute_units: Optional CoreML compute-unit selection.

    Returns:
        The initialized ONNX session.

    Raises:
        Exception: If ONNX session initialization fails.
    """
    fields = {
        "component": label,
        "checkpoint": str(checkpoint_path),
        "requested_providers": ", ".join(providers),
    }
    try:
        configured: list[str | tuple[str, dict[str, str]]] = list(providers)
        if sys.platform == "darwin" and "CoreMLExecutionProvider" in providers:
            coreml_options = {
                "EnableOnSubgraphs": "0",
                "ModelFormat": coreml_model_format,
            }
            if coreml_model_format == "MLProgram":
                coreml_options["RequireStaticInputShapes"] = "1"
            if coreml_compute_units is not None:
                coreml_options["MLComputeUnits"] = coreml_compute_units
            cache_dir = coreml_cache_path(
                ort,
                checkpoint_path,
                external_data_path=external_data_path,
                coreml_model_format=coreml_model_format,
                coreml_compute_units=coreml_compute_units,
            )
            cache_dir.mkdir(parents=True, exist_ok=True)
            coreml_options["ModelCacheDirectory"] = str(cache_dir)
            configured = [
                (provider, coreml_options)
                if provider == "CoreMLExecutionProvider"
                else provider
                for provider in providers
            ]
        return ort.InferenceSession(str(checkpoint_path), providers=configured)
    except Exception:
        _logger.exception(
            "ONNX session initialization failed",
            extra={"fields": fields},
        )
        raise


def onnx_runtime_profile() -> RuntimeProfile:
    """Returns the runtime profile for ONNX runtime with CUDA support on Linux."""
    if platform.system().lower() != "linux":
        raise RuntimeError(
            "Managed ONNX runtime installation is supported only on Linux"
        )
    packages = (
        f"onnxruntime-gpu=={ONNXRUNTIME_GPU_VERSION}",
        "nvidia_cuda_runtime_cu12",
        "nvidia_cudnn_cu12",
    )
    versions = (("onnxruntime-gpu", ONNXRUNTIME_GPU_VERSION),)
    index_url = "https://pypi.org/simple"
    build, device = "cu12", "cuda"
    system = platform.system().lower()
    machine = platform.machine().lower()
    profile_id = build_runtime_profile_id(
        backend=ONNX_BACKEND_ID,
        system=system,
        machine=machine,
        python_tag=sys.implementation.cache_tag,
        build=build,
        device=device,
        packages=packages,
        versions=versions,
        index_url=index_url,
    )
    return RuntimeProfile(
        backend=ONNX_BACKEND_ID,
        profile_id=profile_id,
        build=build,
        device=device,
        packages=packages,
        versions=versions,
        index_url=index_url,
    )


def prepare_onnx_runtime(
    *,
    should_cancel: Callable[[], bool] | None = None,
    on_status: Callable[[str], None] | None = None,
    on_output_line: Callable[[str, str], None] | None = None,
) -> Path | None:
    """Prepares the ONNX runtime environment for Linux with CUDA support.

    Args:
        should_cancel: Optional callable that returns True if the installation should be canceled.
        on_status: Optional callable that receives status messages.
        on_output_line: Optional callable that receives output lines from the preparation process.

    Returns:
        The path to the prepared runtime directory, or None if not applicable.

    Raises:
        InstallCanceled: If the preparation is canceled.
        RuntimeError: If the required CUDA version is not detected or preparation fails.
    """
    if should_cancel is not None and should_cancel():
        raise InstallCanceled("ONNX runtime preparation cancelled")
    if platform.system().lower() != "linux":
        return None
    if on_status is not None:
        on_status("Detecting CUDA version...")
    cuda_major = detect_linux_cuda_major_version()
    if should_cancel is not None and should_cancel():
        raise InstallCanceled("ONNX runtime preparation cancelled")
    if cuda_major is None or cuda_major < 12:
        detected = "none" if cuda_major is None else str(cuda_major)
        raise RuntimeError(
            "Unable to prepare ONNX runtime dependencies because CUDA 12 or later "
            f"could not be detected (detected: {detected})."
        )
    target = prepare_runtime(
        onnx_runtime_profile(),
        should_cancel=should_cancel,
        on_status=on_status,
        on_output_line=on_output_line,
    )
    return target


def preload_onnx_runtime_libraries(ort: Any, runtime_path: Path | None) -> None:
    """Preloads the necessary ONNX runtime libraries for Linux with CUDA support.

    Args:
        ort: The ONNX runtime module.
        runtime_path: The path to the prepared runtime directory.

    Raises:
        RuntimeError: If the required ONNX runtime libraries cannot be preloaded.

    Note:
        The onnx library normally automatically loads these libraries, but
        since we are manually preparing the runtime environment from a non-standard location,
        we need to explicitly preload them here.
    """
    preload = getattr(ort, "preload_dlls", None)
    if not callable(preload):
        raise RuntimeError(
            f"onnxruntime-gpu=={ONNXRUNTIME_GPU_VERSION} is required (missing preload_dlls)"
        )
    if sys.platform.lower() != "linux":
        preload()
        return
    if runtime_path is None:
        raise RuntimeError(
            "Linux ONNX CUDA preloading requires a selected runtime path"
        )
    packages_path = runtime_path / "packages"
    preload(
        cuda=True,
        cudnn=False,
        msvc=False,
        directory=str(packages_path / "nvidia" / "cuda_runtime" / "lib"),
    )
    preload(
        cuda=False,
        cudnn=True,
        msvc=False,
        directory=str(packages_path / "nvidia" / "cudnn" / "lib"),
    )
