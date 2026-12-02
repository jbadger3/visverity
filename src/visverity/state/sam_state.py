"""SAM model and prompting state for Visverity."""

from __future__ import annotations

from typing import Any

import numpy as np
from PySide6.QtCore import QObject, Signal

from visverity.services.settings import settings_defaults as defaults
from visverity.state.sam_preview_masks import CroppedPreviewMasks


class SAMState(QObject):
    """Reactive SAM state with Qt signals for state changes."""

    modelChanged = Signal(str)
    variantChanged = Signal(str)
    inputModeChanged = Signal(str)
    pointLabelChanged = Signal(str)
    pointPromptsChanged = Signal(list)
    boxPromptChanged = Signal(object)
    currentMasksChanged = Signal(object)
    currentScoresChanged = Signal(object)
    reviewSelectionChanged = Signal(object)
    reviewActiveMaskIndexChanged = Signal(object)
    promptChanged = Signal(str)
    changed = Signal(str)

    def __init__(
        self,
        sam_model_id: str = defaults.SAM_MODEL,
        sam_input_mode: str = defaults.SAM_INPUT_MODE,
        sam_point_label: str = defaults.SAM_POINT_LABEL,
        sam_point_prompts: list[tuple[float, float, str]] | None = None,
        sam_box_prompt: tuple[float, float, float, float] | None = None,
        sam_current_masks: Any | None = None,
        sam_current_scores: list[float] | None = None,
        sam_review_selection: list[bool] | None = None,
        sam_review_active_mask_index: int | None = None,
        sam_prompt: str = defaults.SAM_PROMPT,
        sam_variant_id: str = defaults.SAM_MODEL_VARIANT,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._sam_model_id = str(sam_model_id)
        self._sam_variant_id = str(sam_variant_id)
        self._sam_input_mode = str(sam_input_mode)
        self._sam_point_label = str(sam_point_label)
        self._sam_point_prompts = list(sam_point_prompts or [])
        self._sam_box_prompt = sam_box_prompt
        self._sam_box_prompts: list[tuple[float, float, float, float, str]] = (
            [(*sam_box_prompt, "pos")] if sam_box_prompt is not None else []
        )
        self._sam_current_masks = sam_current_masks
        self._sam_current_scores = list(sam_current_scores or [])
        self._sam_review_selection = [
            bool(selected) for selected in (sam_review_selection or [])
        ]
        self._sam_review_active_mask_index = (
            int(sam_review_active_mask_index)
            if isinstance(sam_review_active_mask_index, int)
            else None
        )
        self._sam_prompt = str(sam_prompt)

    @property
    def sam_model_id(self) -> str:
        return self._sam_model_id

    @sam_model_id.setter
    def sam_model_id(self, value: str) -> None:
        normalized = str(value)
        if normalized == self._sam_model_id:
            return
        self._sam_model_id = normalized
        self.modelChanged.emit(normalized)
        self.changed.emit("sam_model_id")

    @property
    def sam_variant_id(self) -> str:
        return self._sam_variant_id

    @sam_variant_id.setter
    def sam_variant_id(self, value: str) -> None:
        normalized = str(value)
        if normalized == self._sam_variant_id:
            return
        self._sam_variant_id = normalized
        self.variantChanged.emit(normalized)
        self.changed.emit("sam_variant_id")

    @property
    def sam_input_mode(self) -> str:
        return self._sam_input_mode

    @sam_input_mode.setter
    def sam_input_mode(self, value: str) -> None:
        normalized = str(value)
        if normalized == self._sam_input_mode:
            return
        self._sam_input_mode = normalized
        self.inputModeChanged.emit(normalized)
        self.changed.emit("sam_input_mode")

    @property
    def sam_point_label(self) -> str:
        return self._sam_point_label

    @sam_point_label.setter
    def sam_point_label(self, value: str) -> None:
        normalized = str(value)
        if normalized == self._sam_point_label:
            return
        self._sam_point_label = normalized
        self.pointLabelChanged.emit(normalized)
        self.changed.emit("sam_point_label")

    @property
    def sam_point_prompts(self) -> list[tuple[float, float, str]]:
        return self._sam_point_prompts

    @sam_point_prompts.setter
    def sam_point_prompts(self, value: list[tuple[float, float, str]] | None) -> None:
        normalized = list(value or [])
        self._sam_point_prompts = normalized
        self.pointPromptsChanged.emit(list(normalized))
        self.changed.emit("sam_point_prompts")

    @property
    def sam_box_prompt(self) -> tuple[float, float, float, float] | None:
        return self._sam_box_prompt

    @sam_box_prompt.setter
    def sam_box_prompt(self, value: tuple[float, float, float, float] | None) -> None:
        prompts = [(*value, "pos")] if value is not None else []
        if value == self._sam_box_prompt and prompts == self._sam_box_prompts:
            return
        self._sam_box_prompt = value
        self._sam_box_prompts = prompts
        self.boxPromptChanged.emit(value)
        self.changed.emit("sam_box_prompt")

    @property
    def sam_box_prompts(self) -> list[tuple[float, float, float, float, str]]:
        """Return active labeled box prompts in insertion order."""
        return list(self._sam_box_prompts)

    @sam_box_prompts.setter
    def sam_box_prompts(
        self, value: list[tuple[float, float, float, float, str]]
    ) -> None:
        normalized = list(value)
        if normalized == self._sam_box_prompts:
            return
        self._sam_box_prompts = normalized
        self._sam_box_prompt = normalized[-1][:4] if normalized else None
        self.boxPromptChanged.emit(self._sam_box_prompt)
        self.changed.emit("sam_box_prompts")

    @property
    def sam_current_masks(self) -> np.ndarray | CroppedPreviewMasks | None:
        return self._sam_current_masks

    @sam_current_masks.setter
    def sam_current_masks(self, value: np.ndarray | CroppedPreviewMasks | None) -> None:
        self._sam_current_masks = value
        self.currentMasksChanged.emit(value)
        self.changed.emit("sam_current_masks")

    @property
    def sam_current_scores(self) -> list[float]:
        return list(self._sam_current_scores)

    @sam_current_scores.setter
    def sam_current_scores(self, value: list[float] | None) -> None:
        normalized = [float(score) for score in (value or [])]
        self._sam_current_scores = normalized
        self.currentScoresChanged.emit(list(normalized))
        self.changed.emit("sam_current_scores")

    @property
    def sam_review_selection(self) -> list[bool]:
        return list(self._sam_review_selection)

    @sam_review_selection.setter
    def sam_review_selection(self, value: list[bool] | None) -> None:
        normalized = [bool(selected) for selected in (value or [])]
        self._sam_review_selection = normalized
        self.reviewSelectionChanged.emit(list(normalized))
        self.changed.emit("sam_review_selection")

    @property
    def sam_review_active_mask_index(self) -> int | None:
        return self._sam_review_active_mask_index

    @sam_review_active_mask_index.setter
    def sam_review_active_mask_index(self, value: int | None) -> None:
        normalized = int(value) if isinstance(value, int) else None
        if normalized == self._sam_review_active_mask_index:
            return
        self._sam_review_active_mask_index = normalized
        self.reviewActiveMaskIndexChanged.emit(normalized)
        self.changed.emit("sam_review_active_mask_index")

    @property
    def sam_prompt(self) -> str:
        return self._sam_prompt

    @sam_prompt.setter
    def sam_prompt(self, prompt: str) -> None:
        """Always set up to emit"""
        self._sam_prompt = prompt
        self.promptChanged.emit(prompt)
        self.changed.emit("sam_prompt")
