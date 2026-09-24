from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from PySide6.QtGui import QPixmap


@dataclass(slots=True)
class ImageLoadResult:
    image_path: Path | None
    pixmap: QPixmap | None
    error: str | None = None

    @property
    def ok(self) -> bool:
        return self.error is None


def load_image(image_path: Path | None) -> ImageLoadResult:
    if image_path is None:
        return ImageLoadResult(image_path=None, pixmap=None)

    pixmap = QPixmap(str(image_path))
    if pixmap.isNull():
        return ImageLoadResult(
            image_path=image_path,
            pixmap=None,
            error=f"Unable to load image: {image_path}",
        )

    return ImageLoadResult(image_path=image_path, pixmap=pixmap)
