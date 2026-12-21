from PySide6.QtCore import SignalInstance
from PySide6.QtWidgets import QCheckBox, QDockWidget, QPushButton, QSlider, QWidget

from visverity.annotation.annotation_workflow_controller import (
    AnnotationWorkflowController,
)
from visverity.services.app_services import AppServices
from visverity.state.app_state import AppState
from visverity.ui.main_window.view_controllers.annotation_tableview_controller import (
    AnnotationTableViewController,
)


class AnnotationsDockController(QDockWidget):
    def __init__(
        self,
        parent: QWidget | None = None,
        services: AppServices | None = None,
    ) -> None:
        super().__init__(parent)
        self._services = services
        self._app_state: AppState | None = None
        self._annotation_workflow_controller: AnnotationWorkflowController | None = None
        self._annotations_tableview_controller: AnnotationTableViewController | None = (
            None
        )
        self._signal_connections: list[tuple[SignalInstance, object]] = []

    def _disconnect_signal_connections(self) -> None:
        for signal, slot in self._signal_connections:
            try:
                signal.disconnect(slot)
            except (TypeError, RuntimeError):
                pass
        self._signal_connections.clear()

    def _set_show_class_names(self, state: int) -> None:
        if self._app_state is None:
            return
        self._app_state.viewport.show_class_names = bool(state)

    def _sync_show_class_names(self, value: bool) -> None:
        if hasattr(self, "_show_class_names_checkbox"):
            self._show_class_names_checkbox.setChecked(value)

    def _set_show_anno_ids(self, state: int) -> None:
        if self._app_state is None:
            return
        self._app_state.viewport.show_annotation_ids = bool(state)

    def _sync_show_anno_ids(self, value: bool) -> None:
        if hasattr(self, "_show_anno_ids_checkbox"):
            self._show_anno_ids_checkbox.setChecked(value)

    def _set_marker_opacity(self, value: int) -> None:
        if self._app_state is None:
            return
        self._app_state.viewport.marker_opacity = int(value)

    def _sync_marker_opacity(self, opacity: int) -> None:
        if hasattr(self, "_marker_opacity_slider"):
            self._marker_opacity_slider.setValue(opacity)

    def _sync_change_annotation_class_button_state(self, *_args: object) -> None:
        if hasattr(self, "_change_annotation_class_button"):
            tableview_controller = self._annotations_tableview_controller
            has_selection = bool(
                tableview_controller is not None
                and tableview_controller.selected_annotation_keys()
            )
            dataset = (
                self._app_state.dataset.current_dataset
                if self._app_state is not None
                else None
            )
            self._change_annotation_class_button.setEnabled(
                has_selection
                and (dataset is None or dataset.write_block_reason is None)
            )

    def refresh_editability(self) -> None:
        """Refresh annotation edit controls after the dataset access changes."""
        self._sync_change_annotation_class_button_state()

    def _refresh_annotation_visibility(self) -> None:
        if self._services is not None:
            self._services.annotation_sync.refresh_annotation_visibility()

    def _set_show_archived_annotations(self, show: bool) -> None:
        if self._app_state is None:
            return
        self._app_state.dataset.show_archived_annotations = show
        self._refresh_annotation_visibility()

    def _sync_archived_annotations_checkbox(self, classes: list[dict]) -> None:
        has_archived = any(class_def.get("is_archived", False) for class_def in classes)
        if not has_archived:
            self._show_archived_annotations_checkbox.setChecked(False)
        self._show_archived_annotations_checkbox.setVisible(has_archived)

    def reset_archived_annotations(self) -> None:
        """Hide archived annotations when switching datasets."""
        self._show_archived_annotations_checkbox.setChecked(False)

    def closeEvent(self, event) -> None:
        self._disconnect_signal_connections()
        super().closeEvent(event)

    @property
    def show_class_names_checkbox(self) -> QCheckBox:
        return self._show_class_names_checkbox

    @property
    def show_anno_ids_checkbox(self) -> QCheckBox:
        return self._show_anno_ids_checkbox

    @property
    def marker_opacity_slider(self) -> QSlider:
        return self._marker_opacity_slider

    @property
    def show_all_annotations_button(self) -> QPushButton:
        return self._show_all_annotations_button

    @property
    def hide_all_annotations_button(self) -> QPushButton:
        return self._hide_all_annotations_button

    @property
    def change_annotation_class_button(self) -> QPushButton:
        return self._change_annotation_class_button

    def _set_and_ensure_ui_components(self) -> None:
        show_archived = self.findChild(QCheckBox, "showArchivedAnnotationsCheckBox")
        if show_archived is None:
            raise RuntimeError(
                "Could not find 'showArchivedAnnotationsCheckBox' in the UI."
            )
        self._show_archived_annotations_checkbox = show_archived
        show_class_names_checkbox = self.findChild(QCheckBox, "showClassNamesCheckBox")
        if show_class_names_checkbox is None:
            raise RuntimeError("Could not find 'showClassNamesCheckBox' in the UI.")
        self._show_class_names_checkbox = show_class_names_checkbox
        show_anno_ids_checkbox = self.findChild(QCheckBox, "showAnnoIdsCheckBox")
        if show_anno_ids_checkbox is None:
            raise RuntimeError("Could not find 'showAnnoIdsCheckBox' in the UI.")
        self._show_anno_ids_checkbox = show_anno_ids_checkbox
        marker_opacity_slider = self.findChild(QSlider, "markerOpacitySlider")
        if marker_opacity_slider is None:
            raise RuntimeError("Could not find 'markerOpacitySlider' in the UI.")
        self._marker_opacity_slider = marker_opacity_slider

        show_all_annotations_button = self.findChild(
            QPushButton, "showAllAnnotationsButton"
        )
        if show_all_annotations_button is None:
            raise RuntimeError("Could not find 'showAllAnnotationsButton' in the UI.")
        self._show_all_annotations_button = show_all_annotations_button
        hide_all_annotations_button = self.findChild(
            QPushButton, "hideAllAnnotationsButton"
        )
        if hide_all_annotations_button is None:
            raise RuntimeError("Could not find 'hideAllAnnotationsButton' in the UI.")
        self._hide_all_annotations_button = hide_all_annotations_button
        change_annotation_class_button = self.findChild(
            QPushButton, "changeAnnotationClassButton"
        )
        if change_annotation_class_button is None:
            raise RuntimeError(
                "Could not find 'changeAnnotationClassButton' in the UI."
            )
        self._change_annotation_class_button = change_annotation_class_button

    def _wire(
        self,
        app_state: AppState,
        annotation_workflow_controller: AnnotationWorkflowController,
        annotation_tableview_controller: AnnotationTableViewController,
    ) -> None:
        if self._services is None:
            raise RuntimeError("Services have not been bound!")

        self._disconnect_signal_connections()
        self._app_state = app_state
        self._annotation_workflow_controller = annotation_workflow_controller
        self._annotations_tableview_controller = annotation_tableview_controller

        self._show_archived_annotations_checkbox.toggled.connect(
            self._set_show_archived_annotations
        )
        self._signal_connections.append(
            (
                self._show_archived_annotations_checkbox.toggled,
                self._set_show_archived_annotations,
            )
        )
        app_state.dataset.classesChanged.connect(
            self._sync_archived_annotations_checkbox
        )
        self._signal_connections.append(
            (app_state.dataset.classesChanged, self._sync_archived_annotations_checkbox)
        )
        self._show_archived_annotations_checkbox.setChecked(
            app_state.dataset.show_archived_annotations
        )
        self._sync_archived_annotations_checkbox(app_state.dataset.classes)

        self.show_class_names_checkbox.stateChanged.connect(self._set_show_class_names)
        self._signal_connections.append(
            (self.show_class_names_checkbox.stateChanged, self._set_show_class_names)
        )

        app_state.viewport.showClassNamesChanged.connect(self._sync_show_class_names)
        self._signal_connections.append(
            (app_state.viewport.showClassNamesChanged, self._sync_show_class_names)
        )

        self.show_class_names_checkbox.stateChanged.connect(
            self._refresh_annotation_visibility
        )
        self._signal_connections.append(
            (
                self.show_class_names_checkbox.stateChanged,
                self._refresh_annotation_visibility,
            )
        )

        self.show_anno_ids_checkbox.stateChanged.connect(self._set_show_anno_ids)
        self._signal_connections.append(
            (self.show_anno_ids_checkbox.stateChanged, self._set_show_anno_ids)
        )

        app_state.viewport.showAnnotationIdsChanged.connect(self._sync_show_anno_ids)
        self._signal_connections.append(
            (app_state.viewport.showAnnotationIdsChanged, self._sync_show_anno_ids)
        )

        annotation_tableview_controller.selectedAnnotationsChanged.connect(
            self._sync_change_annotation_class_button_state
        )
        self._signal_connections.append(
            (
                annotation_tableview_controller.selectedAnnotationsChanged,
                self._sync_change_annotation_class_button_state,
            )
        )

        self.show_anno_ids_checkbox.stateChanged.connect(
            self._refresh_annotation_visibility
        )
        self._signal_connections.append(
            (
                self.show_anno_ids_checkbox.stateChanged,
                self._refresh_annotation_visibility,
            )
        )

        self.marker_opacity_slider.valueChanged.connect(self._set_marker_opacity)
        self._signal_connections.append(
            (self.marker_opacity_slider.valueChanged, self._set_marker_opacity)
        )

        app_state.viewport.markerOpacityChanged.connect(self._sync_marker_opacity)
        self._signal_connections.append(
            (app_state.viewport.markerOpacityChanged, self._sync_marker_opacity)
        )

        self.marker_opacity_slider.valueChanged.connect(
            self._services.annotation_sync.request_overlay_refresh
        )
        self._signal_connections.append(
            (
                self.marker_opacity_slider.valueChanged,
                self._services.annotation_sync.request_overlay_refresh,
            )
        )

        self.show_all_annotations_button.clicked.connect(
            self._services.show_all_annotations
        )
        self.hide_all_annotations_button.clicked.connect(
            self._services.hide_all_annotations
        )
        self.change_annotation_class_button.clicked.connect(
            annotation_workflow_controller.change_selected_annotation_class
        )
        self._sync_change_annotation_class_button_state(
            app_state.selection.selected_annotation_keys
        )

    def bind_and_wire(
        self,
        services: AppServices,
        app_state: AppState,
        annotation_workflow_controller: AnnotationWorkflowController,
        annotation_tableview_controller: AnnotationTableViewController,
    ) -> None:
        self._services = services
        self._app_state = app_state
        self._set_and_ensure_ui_components()
        self._wire(
            app_state, annotation_workflow_controller, annotation_tableview_controller
        )
