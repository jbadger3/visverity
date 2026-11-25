from __future__ import annotations

from typing import Final, Literal


BackendId = Literal["onnx", "torch"]

ONNX_BACKEND_ID: Final[BackendId] = "onnx"
TORCH_BACKEND_ID: Final[BackendId] = "torch"
SUPPORTED_BACKEND_IDS: Final[tuple[BackendId, ...]] = (
    ONNX_BACKEND_ID,
    TORCH_BACKEND_ID,
)
