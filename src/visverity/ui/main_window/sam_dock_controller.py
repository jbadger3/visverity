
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
from visverity.sam.sam_manager import SAMManager, SAM_MODELS_BY_DISPLAY_NAME, SAM_MODEL_OPTIONS

class SamDockController(QDockWidget):
    """Controller for the SAM dock widget.

    """

    def __init__(self, parent: QDockWidget | None = None) -> None:
        super().__init__(parent)
        self._ui_wired = False
        self._controls_wired = False
        self._review_widgets_wired = False
        self._sam_state: SAMState | None = None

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
        sam_model_options = SAM_MODEL_OPTIONS
        if self._controls_wired:
            return

        self.point_mode_button.setCheckable(True)
        self.box_mode_button.setCheckable(True)

        self.model_combo_box.blockSignals(True)
        self.model_combo_box.clear()
        self.model_combo_box.addItems(list(sam_model_options))
        current_model = sam_state.sam_model
        initial_model = current_model if current_model in sam_model_options else sam_model_options[0]
        sam_state.sam_model = initial_model
        self.model_combo_box.setCurrentText(sam_state.sam_model)
        self.model_combo_box.blockSignals(False)
        self.prompt_text_edit.setText(sam_state.sam_prompt)

        sam_state.modelChanged.connect(self._sync_model_combo)
        sam_state.inputModeChanged.connect(self._sync_input_mode_controls)
        sam_state.pointLabelChanged.connect(self._sync_point_label_controls)
        sam_state.promptChanged.connect(self._sync_prompt_text)

        self.model_combo_box.currentTextChanged.connect(
            lambda model_name: self._on_model_combo_changed(
                model_name=model_name,
                sam_model_options=sam_model_options,
            )
        )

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

        self._sync_model_combo(sam_state.sam_model)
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
        return host_window is not None and sam_manager.ensure_selected_model_ready(host_window)

    def apply_sam_model(
        self,
        *,
        sam_state: SAMState,
        model_name: str,
        sam_model_options: tuple[str, ...],
    ) -> bool:
        selected_model = model_name.strip() or sam_model_options[0]
        previous_model = sam_state.sam_model
        if selected_model == previous_model:
            return True

        sam_state.sam_model = selected_model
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
        self._accept_sam_push_button = self.findChild(QPushButton, "acceptSamPushButton")
        self._select_all_sam_push_button = self.findChild(QPushButton, "selectAllSamPushButton")
        self._deselect_all_sam_push_button = self.findChild(QPushButton, "deselectAllSamPushButton")
        self._sam_score_threshold_label = self.findChild(QLabel, "samScoreThresholdLabel")
        self._sam_score_threshold_slider = self.findChild(QSlider, "samScoreThresholdHorizontalSlider")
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
        minimum = int(slider.minimum())
        maximum = int(slider.maximum())
        value = int(slider.value())
        denominator = maximum - minimum
        if denominator <= 0:
            return 0.0
        normalized = (value - minimum) / float(denominator)
        return float(min(1.0, max(0.0, normalized)))

    def _require_sam_state(self) -> SAMState:
        sam_state = self._sam_state
        if sam_state is None:
            raise RuntimeError("SamDockController SAM state is not bound")
        return sam_state

    def _is_sam3_model_selected(self) -> bool:
        model_spec = SAM_MODELS_BY_DISPLAY_NAME.get(self._require_sam_state().sam_model.strip())
        return model_spec is not None and model_spec.family == "sam3"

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
                self.prompt_text_edit.setStatusTip("Prompt is available when SAM 3 is selected")
        except RuntimeError:
            return

    def _on_model_combo_changed(
        self,
        *,
        model_name: str,
        sam_model_options: tuple[str, ...],
    ) -> None:
        sam_state = self._require_sam_state()
        accepted = self.apply_sam_model(
            sam_state=sam_state,
            model_name=model_name,
            sam_model_options=sam_model_options,
        )
        if not accepted:
            self.model_combo_box.blockSignals(True)
            self.model_combo_box.setCurrentText(sam_state.sam_model)
            self.model_combo_box.blockSignals(False)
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

    def _sync_model_combo(self, model_name: str) -> None:
        try:
            self.model_combo_box.blockSignals(True)
            self.model_combo_box.setCurrentText(model_name)
            self.model_combo_box.blockSignals(False)
            self._enforce_sam3_input_mode_constraints()
            self._sync_input_mode_controls(self._require_sam_state().sam_input_mode)
            self._sync_prompt_enabled_state()
        except RuntimeError:
            return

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

    def _has_pending_sam_review_masks(self) -> bool:
        masks = self._require_sam_state().sam_current_masks
        if not isinstance(masks, np.ndarray):
            return False
        if masks.ndim == 2:
            return bool(np.any(masks > 0))
        if masks.ndim != 3 or masks.shape[0] == 0:
            return False
        for mask in masks:
            if isinstance(mask, np.ndarray) and mask.ndim == 2 and np.any(mask > 0):
                return True
        return False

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
        reference_widget = self._sam_group_box if isinstance(self._sam_group_box, QGroupBox) else content_widget
        target_height = int(reference_widget.sizeHint().height())
        if target_height <= 0:
            return

        if self.isFloating():
            self.resize(self.width(), target_height)
            return

        parent = self.parentWidget()
        if isinstance(parent, QMainWindow):
            parent.resizeDocks([self], [target_height], Qt.Orientation.Vertical)