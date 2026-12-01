"""
Helper functions for storage locations of inference runtime profiles and model checkpoints.
"""

from pathlib import Path
import re

from PySide6.QtCore import QStandardPaths

from visverity.inference.backend_ids import (
    BackendId,
    ONNX_BACKEND_ID,
    SUPPORTED_BACKEND_IDS,
)


def get_app_data_dir() -> Path:
    r"""
    Returns a path to a platform specific app data directory where VisVerity can store application data.

    * On Linux this is ~/.local/share/visverity
    * On Windows this is C:/Users\<UserName>\AppData\Roaming\visverity
    * On MacOS this is ~/Library/Application Support/visverity
    """
    app_data_dir = QStandardPaths.writableLocation(
        QStandardPaths.StandardLocation.AppDataLocation
    )
    if not app_data_dir:
        raise RuntimeError("Unable to resolve writable application data location")
    return Path(app_data_dir)


def get_runtime_dir(backend: BackendId = ONNX_BACKEND_ID) -> Path:
    """Return the app-owned directory for an inference backend."""
    if backend not in SUPPORTED_BACKEND_IDS:
        raise ValueError(f"Unsupported inference backend: {backend}")
    runtime_dir = get_app_data_dir() / "inference" / "runtimes" / backend
    runtime_dir.mkdir(parents=True, exist_ok=True)
    return runtime_dir


def get_runtime_profile_dir(
    backend: BackendId = ONNX_BACKEND_ID, *, profile: str
) -> Path:
    """Return the root directory for one concrete backend runtime profile."""
    if (
        not isinstance(profile, str)
        or re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", profile) is None
    ):
        raise ValueError("Runtime profile must be a nonempty directory identifier")
    profile_dir = get_runtime_dir(backend) / profile
    profile_dir.mkdir(parents=True, exist_ok=True)
    return profile_dir


def get_runtime_packages_dir(
    backend: BackendId = ONNX_BACKEND_ID, *, profile: str
) -> Path:
    """Return the importable package directory inside one runtime profile."""
    return get_runtime_profile_dir(backend, profile=profile) / "packages"


def model_checkpoints_dir(
    model_family: str, *, backend: BackendId = ONNX_BACKEND_ID
) -> Path:
    """Return the SAM artifact cache shared by profiles of the specified backend."""
    model_families = ["sam2", "sam3"]
    if model_family not in model_families:
        raise ValueError(f"Unsupported model family: {model_family}")
    checkpoints_dir = get_runtime_dir(backend) / "models" / "sam" / model_family
    checkpoints_dir.mkdir(parents=True, exist_ok=True)
    return checkpoints_dir


def coreml_model_cache_dir() -> Path:
    """Return the persistent CoreML compilation cache alongside ONNX model data."""
    cache_dir = get_runtime_dir(ONNX_BACKEND_ID) / "models" / "coreml"
    cache_dir.mkdir(parents=True, exist_ok=True)
    return cache_dir
