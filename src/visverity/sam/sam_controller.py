from __future__ import annotations

from typing import Any, Protocol, runtime_checkable

from PySide6.QtGui import QImage
import numpy as np


@runtime_checkable
class SamController(Protocol):
    """Runtime contract shared by SAM model controllers.

    max_box_prompts is the positive capacity for retained box prompts. Adding
    boxes beyond this capacity retains the most recent prompts.
    """

    model: Any | None
    max_box_prompts: int

    def init_model(self) -> bool:
        """Initialize model runtime resources."""
        ...

    def teardown(self) -> None:
        """Release runtime resources and invalidate sessions/prompts."""

    def clear_prompts(self) -> None:
        """Clear all active prompts."""

    def clear_box_prompts(self) -> None:
        """Clear active box prompts."""

    def add_point_prompt(self, point: tuple[float, float], label: str) -> None:
        """Add a point prompt with a model-specific label."""

    def add_box_prompt(
        self, box: tuple[float, float, float, float], label: str | None = None
    ) -> None:
        """Add a box prompt."""

    def set_current_image(self, image_path: str) -> None:
        """Set the image used for subsequent inference."""

    @property
    def current_image_path(self) -> str | None:
        """Get the current image path used for inference, if any."""

    def predict(self) -> Any:
        """Run model inference and return controller-specific prediction data."""

    def get_prediction_outputs(self, prediction: Any) -> dict[str, np.ndarray]:
        """Return named arrays from an inference prediction."""
        ...

    def set_text_prompt(self, prompt: str) -> None:
        """Set a text prompt when supported by the backend."""

    def _qimage_to_rgb_array(self, image: QImage) -> np.ndarray | None:
        """Convert QImage to RGB numpy array."""
        if image.isNull():
            return None

        rgb_image = image.convertToFormat(QImage.Format.Format_RGB888)
        width = rgb_image.width()
        height = rgb_image.height()
        if width <= 0 or height <= 0:
            return None

        row_stride = rgb_image.bytesPerLine()
        raw = rgb_image.bits().tobytes()  # type: ignore
        array = np.frombuffer(raw, dtype=np.uint8)
        if array.size < row_stride * height:
            return None
        array = array.reshape((height, row_stride))
        return np.array(
            array[:, : width * 3].reshape((height, width, 3)), dtype=np.uint8, copy=True
        )

    def load_image_from_path(self, image_path: str) -> np.ndarray | None:
        """Load an image from a file path and convert to RGB numpy array."""
        image = QImage(image_path)
        return self._qimage_to_rgb_array(image)
