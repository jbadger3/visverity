from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING

from visverity.inference.protocol import InferenceProtocolError
from visverity.sam.sam_prompt_snapshot import SAMPromptSnapshot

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

    def predict(
        self,
        media: FileInput,
        prompts: Mapping[str, object] | None,
    ) -> Mapping[str, np.ndarray]:
        snapshot = SAMPromptSnapshot.from_dict(dict(prompts or {}))
        controller = self._controller
        controller.clear_prompts()
        controller.set_text_prompt(snapshot.text)
        controller.set_current_image(media.path)
        for point_x, point_y, label in snapshot.points:
            controller.add_point_prompt((point_x, point_y), label)
        for left, top, right, bottom, label in snapshot.boxes:
            controller.add_box_prompt((left, top, right, bottom), label)
        return controller.get_prediction_outputs(controller.predict())

    def teardown(self) -> None:
        self._controller.teardown()
