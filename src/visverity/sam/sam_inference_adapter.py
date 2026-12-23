from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING

from visverity.inference.protocol import InferenceProtocolError
from visverity.sam.sam_prompt_snapshot import SAMPromptSnapshot
from visverity.app_support import performance_trace as perf

if TYPE_CHECKING:
    import numpy as np

    from visverity.inference.protocol import FileInput
    from visverity.sam.sam_controller import SamController


class SamInferenceAdapter:
    def __init__(self, controller: SamController) -> None:
        self._controller = controller

    def initialize(self) -> None:
        if not self._controller.init_model():
            raise InferenceProtocolError(
                "Model initialization did not produce a ready predictor"
            )

    def inspect(self) -> Mapping[str, object]:
        """Report that SAM input inspection is not currently supported."""
        raise NotImplementedError("SAM adapter input inspection is not supported")

    def predict(
        self,
        media: FileInput,
        prompts: Mapping[str, object] | None,
    ) -> Mapping[str, np.ndarray]:
        snapshot = SAMPromptSnapshot.from_dict(dict(prompts or {}))
        controller = self._controller
        controller.clear_prompts()
        controller.set_text_prompt(snapshot.text)
        perf.event(
            "sam.image_cache",
            hit=controller.current_image_path == media.path,
            point_count=len(snapshot.points),
            box_count=len(snapshot.boxes),
            has_text=bool(snapshot.text),
        )
        with perf.span("sam.image_setup"):
            controller.set_current_image(media.path)
        for point_x, point_y, label in snapshot.points:
            controller.add_point_prompt((point_x, point_y), label)
        for left, top, right, bottom, label in snapshot.boxes:
            controller.add_box_prompt((left, top, right, bottom), label)
        with perf.span("sam.predict"):
            prediction = controller.predict()
        with perf.span("sam.postprocess"):
            return controller.get_prediction_outputs(prediction)

    def teardown(self) -> None:
        self._controller.teardown()
