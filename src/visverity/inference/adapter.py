from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    import numpy as np

    from visverity.inference.protocol import FileInput

ONNXRUNTIME_ADAPTER_ID = "onnxruntime"


class InferenceAdapter(Protocol):
    """One model session inside an inference worker."""

    def initialize(self) -> None:
        """Load resources, raising if the model is not ready."""
        ...

    def predict(
        self,
        media: FileInput,
        prompts: Mapping[str, object] | None,
    ) -> Mapping[str, np.ndarray]:
        """Run inference and return arrays normalized for the model's task."""
        ...

    def teardown(self) -> None:
        """Release resources, including after partial initialization."""
        ...
