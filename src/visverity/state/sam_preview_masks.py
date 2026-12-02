"""Compact SAM preview masks in original-image coordinates."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterator, Mapping

import numpy as np


@dataclass(frozen=True)
class CroppedPreviewMasks:
    """A batch of binary crops with their positions and original image size."""

    image_shape: tuple[int, int]
    crops: tuple[np.ndarray, ...]
    origins: tuple[tuple[int, int], ...]

    def __len__(self) -> int:
        return len(self.crops)

    @classmethod
    def from_outputs(cls, outputs: Mapping[str, np.ndarray]) -> CroppedPreviewMasks:
        """Validate and unpack cropped masks from an inference result."""
        pixels = outputs["mask_crop_pixels"]
        bounds = outputs["mask_crop_bounds"]
        image_shape = outputs["mask_image_shape"]
        if (
            pixels.ndim != 1
            or pixels.dtype != np.uint8
            or bounds.ndim != 2
            or bounds.shape[1] != 4
            or not np.issubdtype(bounds.dtype, np.integer)
            or image_shape.shape != (2,)
            or not np.issubdtype(image_shape.dtype, np.integer)
        ):
            raise ValueError("Invalid cropped SAM preview output")
        height, width = (int(value) for value in image_shape)
        if height <= 0 or width <= 0:
            raise ValueError("Invalid cropped SAM preview image size")
        crops: list[np.ndarray] = []
        origins: list[tuple[int, int]] = []
        offset = 0
        for box in bounds:
            x0, y0, x1, y1 = (int(value) for value in box)
            if not (0 <= x0 <= x1 <= width and 0 <= y0 <= y1 <= height):
                raise ValueError("Cropped SAM preview is outside the image")
            size = (x1 - x0) * (y1 - y0)
            if offset + size > pixels.size:
                raise ValueError("Cropped SAM preview pixels are incomplete")
            crops.append(pixels[offset : offset + size].reshape(y1 - y0, x1 - x0))
            origins.append((x0, y0))
            offset += size
        if offset != pixels.size:
            raise ValueError("Cropped SAM preview pixels have trailing data")
        return cls((height, width), tuple(crops), tuple(origins))

    def full_mask(self, index: int) -> np.ndarray:
        """Reconstruct one crop on its original image canvas."""
        result = np.zeros(self.image_shape, dtype=np.uint8)
        crop = self.crops[index]
        x, y = self.origins[index]
        result[y : y + crop.shape[0], x : x + crop.shape[1]] = crop
        return result


def iter_preview_masks(
    masks: np.ndarray | CroppedPreviewMasks | None,
) -> Iterator[tuple[int, np.ndarray, tuple[int, int]]]:
    """Iterate dense or cropped mask candidates without expanding crops."""
    if isinstance(masks, CroppedPreviewMasks):
        for index, (crop, origin) in enumerate(zip(masks.crops, masks.origins)):
            yield index, crop, origin
    elif isinstance(masks, np.ndarray) and masks.ndim == 3:
        for index, mask in enumerate(masks):
            yield index, mask, (0, 0)
