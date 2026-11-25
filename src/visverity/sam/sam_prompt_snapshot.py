from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Any, Literal

from visverity.inference.protocol import InferenceProtocolError


@dataclass(frozen=True)
class SAMPromptSnapshot:
    """Validated complete SAM prompt state for an inference request."""

    points: tuple[tuple[float, float, Literal["pos", "neg"]], ...] = ()
    boxes: tuple[tuple[float, float, float, float, Literal["pos", "neg"]], ...] = ()
    text: str = ""

    def __post_init__(self) -> None:
        try:
            points = tuple(tuple(point) for point in self.points)
            boxes = tuple(tuple(box) for box in self.boxes)
        except TypeError as exc:
            raise InferenceProtocolError("Invalid prompt collection") from exc
        if not isinstance(self.text, str):
            raise InferenceProtocolError("Prompt text must be text")
        self._validate_collection(points, 2)
        self._validate_collection(boxes, 4)
        object.__setattr__(self, "points", points)
        object.__setattr__(self, "boxes", boxes)

    @staticmethod
    def _validate_collection(
        collection: tuple[tuple[Any, ...], ...], coordinates: int
    ) -> None:
        for prompt in collection:
            if len(prompt) != coordinates + 1:
                raise InferenceProtocolError("Invalid prompt dimensions")
            if prompt[-1] not in ("pos", "neg"):
                raise InferenceProtocolError("Invalid prompt label")
            if any(
                type(value) not in (int, float) or not math.isfinite(value)
                for value in prompt[:-1]
            ):
                raise InferenceProtocolError(
                    "Prompt coordinates must be finite numbers"
                )

    def to_dict(self) -> dict[str, Any]:
        return {
            "points": [list(point) for point in self.points],
            "boxes": [list(box) for box in self.boxes],
            "text": self.text,
        }

    @classmethod
    def from_dict(cls, data: Any) -> SAMPromptSnapshot:
        if not isinstance(data, dict):
            raise InferenceProtocolError("Prompts must be an object")
        return cls(
            points=data.get("points", ()),
            boxes=data.get("boxes", ()),
            text=data.get("text", ""),
        )
