"""
This module contains support helper functions that ensure extra packages
downloaded to the application data directory are visible to python interpreter
"""

import sys
from pathlib import Path


def ensure_path_visible_to_python(path: Path) -> None:
    """
    Ensure that the given path is visible to the Python interpreter.
    """
    if not path.exists():
        raise ValueError(f"Path does not exist: {path}")
    path_str = str(path.resolve())
    if path_str not in sys.path:
        sys.path.insert(0, path_str)
