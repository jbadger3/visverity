from __future__ import annotations

import numpy as np
from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtWidgets import (
    QComboBox,
    QDockWidget,
    QGroupBox,
    QLabel,
    QLineEdit,
    QMainWindow,
    QPushButton,
    QRadioButton,
    QSlider,
    QTableView,
    QToolButton,
    QWidget,
)

from visverity.state.sam_state import SAMState
from visverity.sam.model_registry import MODEL_REGISTRY
from visverity.state.sam_preview_masks import iter_preview_masks
from visverity.inference.inference_model_spec import ModelCatalogEntry
from visverity.sam.sam_manager import (
    SAMManager,
    SAM_MODELS_BY_SELECTION,
    SAM_MODEL_NO_SELECTION,
)


class SamDockController(QDockWidget):
    """Controller for the SAM dock widget."""

    MODEL_VARIANT_ROLE = int(Qt.ItemDataRole.UserRole) + 1

    def __init__(self, parent: QDockWidget | None = None) -> None:
        super().__init__(parent)
        self._ui_wired = False
        self._controls_wired = False
        self._review_widgets_wired = False
        self._sam_state: SAMState | None = None
        self._sam_manager: SAMManager | None = None

    def set_model_manager(self, manager: SAMManager) -> None:
        if self._sam_manager is manager:
            return
        self._sam_manager = manager
        manager.modelsChanged.connect(self._on_model_catalog_changed)

    def _on_model_catalog_changed(self) -> None:
        if self._controls_wired and self.model_combo_box.isVisible():
            self._refresh_model_catalog()

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if (
            self._controls_wired
            and watched is self.model_combo_box
            and event.type() == QEvent.Type.Show
        ):
            self._refresh_model_catalog()
        return super().eventFilter(watched, event)

    def _model_specs(self) -> tuple[ModelCatalogEntry, ...]:
        return (
            self._sam_manager.model_specs
            if self._sam_manager is not None
            else tuple(MODEL_REGISTRY)
        )

    @property
    def selected_model_spec(self) -> ModelCatalogEntry | None:
        sam_state = self._require_sam_state()
        model_id, variant_id = sam_state.sam_model_id, sam_state.sam_variant_id
        if self._sam_manager is not None:
            return self._sam_manager.get_model_spec(model_id, variant_id)
        selection = SAM_MODELS_BY_SELECTION.get((model_id, variant_id))
        return selection[0] if selection is not None else None

    def _refresh_model_catalog(self) -> None:
        if self._sam_state is None or not self._ui_wired:
            return
        was_blocked = self.model_combo_box.blockSignals(True)
        try:
            self.model_combo_box.clear()
            self.model_combo_box.addItem("No model selected", SAM_MODEL_NO_SELECTION)
            for spec in self._model_specs():
                for variant in spec.variants:
                    self.model_combo_box.addItem(
                        variant.display_name
                        or f"{spec.display_name} {variant.variant_id}",
                        spec.model_id,
                    )
                    self.model_combo_box.setItemData(
                        self.model_combo_box.count() - 1,
                        variant.variant_id,
                        self.MODEL_VARIANT_ROLE,
                    )
            selected_index = next(
                (
                    index
                    for index in range(self.model_combo_box.count())
                    if self.model_combo_box.itemData(index)
                    == self._sam_state.sam_model_id
                    and self.model_combo_box.itemData(index, self.MODEL_VARIANT_ROLE)
                    == self._sam_state.sam_variant_id
                ),
                -1,
            )
            if selected_index < 0:
                selected_index = 0
            self.model_combo_box.setCurrentIndex(selected_index)
        finally:
            self.model_combo_box.blockSignals(was_blocked)
        self._sync_input_mode_controls(self._sam_state.sam_input_mode)
        self._sync_prompt_enabled_state()
        self._sync_score_threshold_minimum()

    def bind_and_wire(self, sam_state: SAMState) -> None:
        """Bind SAMState and ensure dock UI controls are wired."""
        self._sam_state = sam_state
        self._wire_ui()
        self._wire_controls(sam_state=sam_state)
        self.wire_review_widgets_visibility(sam_state=sam_state)

    def _wire_controls(
        self,
        *,
        sam_state: SAMState,
    ) -> None:
        if self._controls_wired:
            return

        self.point_mode_button.setCheckable(True)
        self.box_mode_button.setCheckable(True)

        self.model_combo_box.installEventFilter(self)
        self.prompt_text_edit.setText(sam_state.sam_prompt)

        sam_state.modelChanged.connect(self._sync_model_combo)
        sam_state.variantChanged.connect(self._sync_model_variant_combo)
        sam_state.inputModeChanged.connect(self._sync_input_mode_controls)
        sam_state.pointLabelChanged.connect(self._sync_point_label_controls)
        sam_state.promptChanged.connect(self._sync_prompt_text)

        self.model_combo_box.activated.connect(self._on_model_combo_changed)

        self.point_mode_button.clicked.connect(self._on_point_mode_button_clicked)
        self.box_mode_button.clicked.connect(self._on_box_mode_button_clicked)
        self.point_pos_radio.toggled.connect(self._on_point_pos_toggled)
        self.point_neg_radio.toggled.connect(self._on_point_neg_toggled)
        if self.score_threshold_slider is not None:
            self.score_threshold_slider.valueChanged.connect(
                lambda *_args: self._sync_score_threshold_label()
            )

        self.prompt_text_edit.editingFinished.connect(
            lambda: self.apply_sam_prompt(
                sam_state=self._require_sam_state(),
                prompt_text=self.prompt_text_edit.text(),
            )
        )

        self._sync_model_combo(sam_state.sam_model_id)
        self._sync_input_mode_controls(sam_state.sam_input_mode)
        self._sync_point_label_controls(sam_state.sam_point_label)
        self._sync_prompt_text(sam_state.sam_prompt)
        self._sync_score_threshold_label()
        self._sync_prompt_enabled_state()
        self._controls_wired = True

    def wire_review_widgets_visibility(
        self,
        *,
        sam_state: SAMState,
    ) -> None:
        self._sam_state = sam_state
        self._wire_ui()
        if self._review_widgets_wired:
            return
        sam_state.currentMasksChanged.connect(self._sync_review_widgets_visibility)
        self._sync_review_widgets_visibility()
        self._review_widgets_wired = True

    def ensure_sam_tool_ready(
        self,
        *,
        host_window: QWidget | None,
        sam_manager: SAMManager | None,
    ) -> bool:
        if sam_manager is None:
            return True
        return isinstance(
            host_window, QMainWindow
        ) and sam_manager.ensure_selected_model_ready(host_window)

    def apply_sam_model(
        self,
        *,
        sam_state: SAMState,
        model_id: str,
        variant_id: str | None = None,
    ) -> bool:
        selected_model = model_id.strip()
        if not selected_model:
            selected_variant = ""
        elif variant_id is not None:
            selected_variant = variant_id.strip()
        else:
            model_spec = next(
                (
                    spec
                    for spec in self._model_specs()
                    if spec.model_id == selected_model
                ),
                None,
            )
            variants = model_spec.variants if model_spec is not None else ()
            if len(variants) == 1:
                selected_variant = variants[0].variant_id
            elif sam_state.sam_model_id == selected_model and any(
                variant.variant_id == sam_state.sam_variant_id for variant in variants
            ):
                selected_variant = sam_state.sam_variant_id
            else:
                return False

        if selected_model and not any(
            spec.model_id == selected_model
            and any(variant.variant_id == selected_variant for variant in spec.variants)
            for spec in self._model_specs()
        ):
            return False
        if (selected_model, selected_variant) == (
            sam_state.sam_model_id,
            sam_state.sam_variant_id,
        ):
            return True

        sam_state.sam_model_id = selected_model
        sam_state.sam_variant_id = selected_variant
        return True

    def apply_sam_input_mode(
        self,
        *,
        sam_state: SAMState,
        mode_name: str,
    ) -> None:
        selected_mode = "box" if mode_name == "box" else "point"
        sam_state.sam_input_mode = selected_mode

    def apply_sam_point_label(
        self,
        *,
        sam_state: SAMState,
        label_name: str,
    ) -> None:
        selected_label = "neg" if label_name == "neg" else "pos"
        sam_state.sam_point_label = selected_label

    def apply_sam_prompt(
        self,
        *,
        sam_state: SAMState,
        prompt_text: str,
    ) -> None:
        """Always apply the prompt and emit the signal, even if unchanged."""
        sam_state.sam_prompt = prompt_text

    def _wire_ui(self) -> None:
        if self._ui_wired:
            return
        sam_model_combo_box = self.findChild(QComboBox, "samModelComboBox")
        if sam_model_combo_box is None:
            raise RuntimeError("samModelComboBox not found in UI")
        self._sam_model_combo_box = sam_model_combo_box
        sam_point_mode_button = self.findChild(QToolButton, "samPointModeButton")
        if sam_point_mode_button is None:
            raise RuntimeError("samPointModeButton not found in UI")
        self._sam_point_mode_button = sam_point_mode_button
        sam_box_mode_button = self.findChild(QToolButton, "samBoxModeButton")
        if sam_box_mode_button is None:
            raise RuntimeError("samBoxModeButton not found in UI")
        self._sam_box_mode_button = sam_box_mode_button
        sam_point_pos_radio = self.findChild(QRadioButton, "samPointPosRadio")
        if sam_point_pos_radio is None:
            raise RuntimeError("samPointPosRadio not found in UI")
        self._sam_point_pos_radio = sam_point_pos_radio
        sam_point_neg_radio = self.findChild(QRadioButton, "samPointNegRadio")
        if sam_point_neg_radio is None:
            raise RuntimeError("samPointNegRadio not found in UI")
        self._sam_point_neg_radio = sam_point_neg_radio
        sam_prompt_text_edit = self.findChild(QLineEdit, "samPromptLineEdit")
        if sam_prompt_text_edit is None:
            raise RuntimeError("samPromptLineEdit not found in UI")
        self._sam_prompt_text_edit = sam_prompt_text_edit
        self._accept_sam_push_button = self.findChild(
            QPushButton, "acceptSamPushButton"
        )
        self._select_all_sam_push_button = self.findChild(
            QPushButton, "selectAllSamPushButton"
        )
        self._deselect_all_sam_push_button = self.findChild(
            QPushButton, "deselectAllSamPushButton"
        )
        self._sam_score_threshold_label = self.findChild(
            QLabel, "samScoreThresholdLabel"
        )
        self._sam_score_threshold_slider = self.findChild(
            QSlider, "samScoreThresholdHorizontalSlider"
        )
        sam_table_view = self.findChild(QTableView, "samTableView")
        if sam_table_view is None:
            sam_table_view = self.findChild(QTableView, "samTableViewController")
        self._sam_table_view = sam_table_view
        self._sam_group_box = self.findChild(QGroupBox, "samGroupBox")
        self._ui_wired = True

    @property
    def model_combo_box(self) -> QComboBox:
        return self._sam_model_combo_box

    @property
    def point_mode_button(self) -> QToolButton:
        return self._sam_point_mode_button

    @property
    def box_mode_button(self) -> QToolButton:
        return self._sam_box_mode_button

    @property
    def point_pos_radio(self) -> QRadioButton:
        return self._sam_point_pos_radio

    @property
    def point_neg_radio(self) -> QRadioButton:
        return self._sam_point_neg_radio

    @property
    def prompt_text_edit(self) -> QLineEdit:
        return self._sam_prompt_text_edit

    @property
    def accept_push_button(self) -> QPushButton | None:
        return self._accept_sam_push_button

    @property
    def select_all_push_button(self) -> QPushButton | None:
        return self._select_all_sam_push_button

    @property
    def deselect_all_push_button(self) -> QPushButton | None:
        return self._deselect_all_sam_push_button

    @property
    def table_view(self) -> QTableView | None:
        return self._sam_table_view

    @property
    def score_threshold_label(self) -> QLabel | None:
        return self._sam_score_threshold_label

    @property
    def score_threshold_slider(self) -> QSlider | None:
        return self._sam_score_threshold_slider

    def score_threshold(self) -> float:
        slider = self.score_threshold_slider
        if slider is None:
            return 0.0
        maximum = int(slider.maximum())
        value = int(slider.value())
        if maximum <= 0:
            return 0.0
        normalized = value / float(maximum)
        return float(min(1.0, max(0.0, normalized)))

    def _require_sam_state(self) -> SAMState:
        sam_state = self._sam_state
        if sam_state is None:
            raise RuntimeError("SamDockController SAM state is not bound")
        return sam_state

    def _is_sam3_model_selected(self) -> bool:
        model_spec = self.selected_model_spec
        return model_spec is not None and model_spec.architecture_id == "sam3"

    def _enforce_sam3_input_mode_constraints(self) -> None:
        sam_state = self._require_sam_state()
        if self._is_sam3_model_selected() and sam_state.sam_input_mode != "box":
            self.apply_sam_input_mode(
                sam_state=sam_state,
                mode_name="box",
            )

    def _sync_prompt_enabled_state(self) -> None:
        try:
            is_sam3 = self._is_sam3_model_selected()
            self.prompt_text_edit.setEnabled(is_sam3)
            if is_sam3:
                self.prompt_text_edit.setStatusTip("Text prompt used for SAM 3")
            else:
                self.prompt_text_edit.setStatusTip(
                    "Prompt is available when SAM 3 is selected"
                )
        except RuntimeError:
            return

    def _on_model_combo_changed(self, index: int) -> None:
        sam_state = self._require_sam_state()
        model_id = str(self.model_combo_box.itemData(index) or "")
        variant_id = str(
            self.model_combo_box.itemData(index, self.MODEL_VARIANT_ROLE) or ""
        )
        if self._sam_manager is not None:
            host_window = self.window()
            accepted = isinstance(
                host_window, QMainWindow
            ) and self._sam_manager.select_model(host_window, model_id, variant_id)
        else:
            accepted = self.apply_sam_model(
                sam_state=sam_state, model_id=model_id, variant_id=variant_id
            )
        if not accepted:
            self._sync_model_combo(sam_state.sam_model_id)
        self._enforce_sam3_input_mode_constraints()
        self._sync_input_mode_controls(sam_state.sam_input_mode)
        self._sync_prompt_enabled_state()

    def _on_point_mode_button_clicked(self, checked: bool) -> None:
        if checked:
            if self._is_sam3_model_selected():
                self.apply_sam_input_mode(
                    sam_state=self._require_sam_state(),
                    mode_name="box",
                )
                return
            self.apply_sam_input_mode(
                sam_state=self._require_sam_state(),
                mode_name="point",
            )

    def _on_box_mode_button_clicked(self, checked: bool) -> None:
        if checked:
            self.apply_sam_input_mode(
                sam_state=self._require_sam_state(),
                mode_name="box",
            )

    def _on_point_pos_toggled(self, checked: bool) -> None:
        if checked:
            self.apply_sam_point_label(
                sam_state=self._require_sam_state(),
                label_name="pos",
            )

    def _on_point_neg_toggled(self, checked: bool) -> None:
        if checked:
            self.apply_sam_point_label(
                sam_state=self._require_sam_state(),
                label_name="neg",
            )

    def _sync_model_combo(self, model_id: str) -> None:
        try:
            was_blocked = self.model_combo_box.blockSignals(True)
            try:
                variant_id = self._require_sam_state().sam_variant_id
                selected_index = next(
                    (
                        index
                        for index in range(self.model_combo_box.count())
                        if self.model_combo_box.itemData(index) == model_id
                        and self.model_combo_box.itemData(
                            index, self.MODEL_VARIANT_ROLE
                        )
                        == variant_id
                    ),
                    -1,
                )
                self.model_combo_box.setCurrentIndex(max(0, selected_index))
            finally:
                self.model_combo_box.blockSignals(was_blocked)
            self._enforce_sam3_input_mode_constraints()
            self._sync_input_mode_controls(self._require_sam_state().sam_input_mode)
            self._sync_prompt_enabled_state()
            self._sync_score_threshold_minimum()
        except RuntimeError:
            return

    def _sync_model_variant_combo(self, _variant_id: str) -> None:
        self._sync_model_combo(self._require_sam_state().sam_model_id)

    def _sync_input_mode_controls(self, mode_name: str) -> None:
        try:
            is_sam3 = self._is_sam3_model_selected()
            if is_sam3 and mode_name != "box":
                self.apply_sam_input_mode(
                    sam_state=self._require_sam_state(),
                    mode_name="box",
                )
                mode_name = "box"
            self.point_mode_button.setEnabled(not is_sam3)
            self.point_mode_button.setChecked(mode_name == "point")
            self.box_mode_button.setChecked(mode_name == "box")
            enable_point_labels = mode_name == "point" or is_sam3
            self.point_pos_radio.setEnabled(enable_point_labels)
            self.point_neg_radio.setEnabled(enable_point_labels)
        except RuntimeError:
            return

    def _sync_point_label_controls(self, label_name: str) -> None:
        try:
            self.point_pos_radio.setChecked(label_name == "pos")
            self.point_neg_radio.setChecked(label_name == "neg")
        except RuntimeError:
            return

    def _sync_prompt_text(self, prompt_text: str) -> None:
        try:
            if self.prompt_text_edit.text() == prompt_text:
                return
            self.prompt_text_edit.blockSignals(True)
            self.prompt_text_edit.setText(prompt_text)
            self.prompt_text_edit.blockSignals(False)
        except RuntimeError:
            return

    def _sync_score_threshold_label(self) -> None:
        label = self.score_threshold_label
        if label is None:
            return
        label.setText(f"Score Threshold: {self.score_threshold():.2f}")

    def _sync_score_threshold_minimum(self) -> None:
        slider = self.score_threshold_slider
        if slider is None:
            return
        slider.setMinimum(30 if self._is_sam3_model_selected() else 0)

    def _has_pending_sam_review_masks(self) -> bool:
        masks = self._require_sam_state().sam_current_masks
        if isinstance(masks, np.ndarray) and masks.ndim == 2:
            return bool(np.any(masks > 0))
        return any(np.any(mask > 0) for _, mask, _ in iter_preview_masks(masks))

    def _sync_review_widgets_visibility(self, *_args: object) -> None:
        show_review_widgets = self._has_pending_sam_review_masks()
        widgets = [
            self.score_threshold_label,
            self.score_threshold_slider,
            self.table_view,
            self.accept_push_button,
            self.select_all_push_button,
            self.deselect_all_push_button,
        ]
        for widget in widgets:
            if widget is not None:
                widget.setVisible(show_review_widgets)

        content_widget = self.widget()
        if not isinstance(content_widget, QWidget):
            return

        content_widget.adjustSize()
        reference_widget = (
            self._sam_group_box
            if isinstance(self._sam_group_box, QGroupBox)
            else content_widget
        )
        target_height = int(reference_widget.sizeHint().height())
        if target_height <= 0:
            return

        if self.isFloating():
            self.resize(self.width(), target_height)
            return

        parent = self.parentWidget()
        if isinstance(parent, QMainWindow):
            parent.resizeDocks([self], [target_height], Qt.Orientation.Vertical)
