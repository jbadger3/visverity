from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from PySide6.QtGui import QPixmap


@dataclass(slots=True)
class ImageLoadResult:
    """The result of an image load operation.

    Attributes:
        image_path: The path to the image that was attempted to be loaded.
        pixmap: The loaded QPixmap if successful, otherwise None.
        error: An error message if the load failed, otherwise None.
    """

    image_path: Path | None
    pixmap: QPixmap | None
    error: str | None = None

    @property
    def ok(self) -> bool:
        return self.error is None


def load_image(image_path: Path | None) -> ImageLoadResult:
    """Load an image from the given path.

    Args:
        image_path: The path to the image to load.

    Returns:
        An :class:`ImageLoadResult` containing the loaded image or an error message.
    """
    if image_path is None:
        return ImageLoadResult(image_path=None, pixmap=None)

    pixmap = QPixmap(str(image_path))
    if pixmap.isNull():
        try:
            image_path.stat()
        except (FileNotFoundError, NotADirectoryError):
            reason = "The file is missing."
        except OSError as exc:
            reason = f"The file cannot be opened or checked: {exc}"
        else:
            reason = "The file cannot be opened."
        return ImageLoadResult(
            image_path=image_path,
            pixmap=None,
            error=f"Unable to load image! ⚠️\n{reason}\n{image_path}",
        )

    return ImageLoadResult(image_path=image_path, pixmap=pixmap)
