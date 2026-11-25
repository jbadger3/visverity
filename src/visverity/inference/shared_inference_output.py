from __future__ import annotations

import math
import mmap
from pathlib import Path
from typing import Any
from uuid import uuid4

import numpy as np

from visverity.inference.protocol import InferenceProtocolError


class SharedInferenceOutput:
    """A shared representation used by the inference worker and consumer
    for outputs from a an inference request.
    """

    path: Path
    token: str
    request_id: int
    name: str | None = None
    shape: tuple[int, ...] | None = None
    dtype: str | None = None

    def __init__(
        self,
        directory: str | Path | None = None,
        path: Path | None = None,
        token: str | None = None,
        request_id: int | None = None,
        shape: tuple[int, ...] | None = None,
        dtype: str | None = None,
        name: str | None = None,
    ) -> None:
        """
        Initialize either either with directory and request_id (during first creation), or initialize with all parameters
        """
        if directory and request_id:
            self.directory = Path(directory).resolve(strict=True)
            if not self.directory.is_dir():
                raise InferenceProtocolError(
                    "Output lease directory must be a directory"
                )
            self.request_id = request_id
            self.token = token if token is not None else uuid4().hex
            self.path = (
                path
                if path is not None
                else self.directory / f"output-{self.request_id}-{self.token}.bin"
            )
            self.name = name
        elif path and request_id and token is not None:
            self.path = path
            self.token = token
            self.request_id = request_id
            self.directory = self.path.parent.resolve(strict=True)
            self.shape = shape
            self.dtype = dtype
            self.name = name

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": str(self.path),
            "token": self.token,
            "request_id": self.request_id,
            "shape": list(self.shape) if self.shape is not None else None,
            "dtype": self.dtype,
            "name": self.name,
        }

    @classmethod
    def from_dict(cls, value: Any) -> SharedInferenceOutput:
        if not isinstance(value, dict):
            raise InferenceProtocolError(
                "Inference output descriptor must be an object"
            )
        path = value.get("path")
        token = value.get("token")
        request_id = value.get("request_id")
        if path is None or token is None or request_id is None:
            raise InferenceProtocolError(
                "Output path, token, and request_id are required for desearialization of SharedInferenceOutput"
            )
        shape = value.get("shape")
        if shape is not None:
            shape = tuple(shape)
        dtype = value.get("dtype")
        name = value.get("name")
        if name is not None and not isinstance(name, str):
            raise InferenceProtocolError("Inference output name must be text")

        return cls(
            directory=None,
            path=Path(path),
            token=token,
            request_id=request_id,
            shape=shape,
            dtype=dtype,
            name=name,
        )

    def read(self, serialized_inference_output: dict[str, Any]) -> np.ndarray:
        if serialized_inference_output.get("name") != self.name:
            raise InferenceProtocolError(
                "Inference output name does not match the active request"
            )
        if serialized_inference_output.get("token") != self.token:
            raise InferenceProtocolError("Tokens for inference output do not match.")
        if serialized_inference_output.get(
            "request_id"
        ) != self.request_id or serialized_inference_output.get("path") != str(
            self.path
        ):
            raise InferenceProtocolError(
                "Output file does not match the active request"
            )
        shape = serialized_inference_output.get("shape")
        if shape is None:
            raise InferenceProtocolError("Output descriptor is missing shape")

        dtype = np.dtype(serialized_inference_output.get("dtype"))
        size = math.prod(shape) * dtype.itemsize

        if self.path.is_symlink() or not self.path.is_file():
            raise InferenceProtocolError(
                "Mask output file is missing or not a regular file"
            )

        with self.path.open("rb") as stream:
            if stream.seek(0, 2) != size:
                raise InferenceProtocolError(
                    "Mask output file size does not match its shape"
                )
            if size == 0:
                return np.empty(shape, dtype=dtype)
            with mmap.mmap(stream.fileno(), size, access=mmap.ACCESS_READ) as mapped:
                return np.ndarray(shape, dtype=dtype, buffer=mapped).copy()

    @staticmethod
    def write(
        serialized_inference_output: dict[str, Any],
        output: np.ndarray,
    ) -> dict[str, Any]:
        if (
            serialized_inference_output.get("shape") is not None
            or serialized_inference_output.get("dtype") is not None
        ):
            raise InferenceProtocolError(
                "Worker output destination must not already describe an array"
            )
        token = serialized_inference_output.get("token")
        path_str = serialized_inference_output.get("path")
        if path_str is None:
            raise InferenceProtocolError("Output file path is missing")
        path = Path(path_str)
        request_id = serialized_inference_output.get("request_id")
        if not path.is_absolute() or path.parent.resolve(strict=True) != path.parent:
            raise InferenceProtocolError(
                "Output file path must be in an existing output directory"
            )
        if path.parent.is_symlink():
            raise InferenceProtocolError("Output directory must not be a symbolic link")
        expected_name = f"output-{request_id}-{token}.bin"
        if path.name != expected_name:
            raise InferenceProtocolError(
                "Output file name does not match its request token"
            )
        array = np.array(output, copy=True, order="C", subok=False)
        completed_descriptor = serialized_inference_output.copy()
        completed_descriptor["shape"] = array.shape
        completed_descriptor["dtype"] = str(array.dtype)

        with path.open("x+b") as stream:
            stream.truncate(array.nbytes)
            if array.nbytes:
                with mmap.mmap(
                    stream.fileno(), array.nbytes, access=mmap.ACCESS_WRITE
                ) as mapped:
                    mapped[:] = memoryview(array).cast("B")
        return completed_descriptor

    def close(self) -> None:
        try:
            if self.path.is_file() and not self.path.is_symlink():
                self.path.unlink()
        except FileNotFoundError:
            pass
