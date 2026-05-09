"""
Helper functions for storage locations of extra packages, model checkpoints, etc.
"""

from pathlib import Path

from PySide6.QtCore import QStandardPaths


def get_app_data_dir() -> Path:
    r"""
    Returns a path to a platform specific app data directory where Visverity can store application data.
    
    * On Linux this is ~/.local/share/visverity
    * On Windows this is C:/Users\<UserName>\AppData\Roaming\visverity
    * On MacOS this is ~/Library/Application Support/visverity
    """
    app_data_dir = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppDataLocation)
    if not app_data_dir:
        raise RuntimeError("Unable to resolve writable application data location")
    return Path(app_data_dir)

def get_extra_packages_dir() -> Path:
    """
    Returns a path to a platform specific app data directory where extra Python packages are installed.
    
    * On Linux this is used to store the onnxruntime-gpu and CUDA runtime dependencies for running SAM models.
    """
    app_data_dir = get_app_data_dir()
    extra_packages = app_data_dir / "extra_packages"
    extra_packages.mkdir(parents=True, exist_ok=True)
    return extra_packages

def model_checkpoints_dir(model_family: str) -> Path:
    """
    Returns a path to a directory where model checkpoints for the specified model family are stored.
    """
    model_families = ["sam2", "sam3"]
    if model_family not in model_families:
        raise ValueError(f"Unsupported model family: {model_family}")
    app_data_dir = get_app_data_dir()
    checkpoints_dir = app_data_dir / model_family / "checkpoints"
    checkpoints_dir.mkdir(parents=True, exist_ok=True)
    return checkpoints_dir