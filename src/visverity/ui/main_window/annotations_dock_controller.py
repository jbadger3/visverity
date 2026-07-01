from PySide6.QtWidgets import QCheckBox, QDockWidget, QPushButton, QSlider, QWidget

from visverity.annotation.annotation_workflow_controller import AnnotationWorkflowController
from visverity.services.app_services import AppServices
from visverity.state.app_state import AppState


class AnnotationsDockController(QDockWidget):
    def __init__(
        self,
        parent: QWidget | None = None,
        services: AppServices | None = None,
    ) -> None:
        super().__init__(parent)
        self._services = services
    
    @property
    def show_category_names_checkbox(self) -> QCheckBox:
        return self._show_category_names_checkbox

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
    def change_annotation_category_button(self) -> QPushButton:
        return self._change_annotation_category_button

    def _set_and_ensure_ui_components(self) -> None:
        show_category_names_checkbox = self.findChild(QCheckBox, "showCategoryNamesCheckBox")
        if show_category_names_checkbox is None:
            raise RuntimeError("Could not find 'showCategoryNamesCheckBox' in the UI.")
        self._show_category_names_checkbox = show_category_names_checkbox
        show_anno_ids_checkbox = self.findChild(QCheckBox, "showAnnoIdsCheckBox")
        if show_anno_ids_checkbox is None:
            raise RuntimeError("Could not find 'showAnnoIdsCheckBox' in the UI.")
        self._show_anno_ids_checkbox = show_anno_ids_checkbox
        marker_opacity_slider = self.findChild(QSlider, "markerOpacitySlider")
        if marker_opacity_slider is None:
            raise RuntimeError("Could not find 'markerOpacitySlider' in the UI.")
        self._marker_opacity_slider = marker_opacity_slider

        show_all_annotations_button = self.findChild(QPushButton, "showAllAnnotationsButton")
        if show_all_annotations_button is None:
            raise RuntimeError("Could not find 'showAllAnnotationsButton' in the UI.")
        self._show_all_annotations_button = show_all_annotations_button
        hide_all_annotations_button = self.findChild(QPushButton, "hideAllAnnotationsButton")
        if hide_all_annotations_button is None:
            raise RuntimeError("Could not find 'hideAllAnnotationsButton' in the UI.")
        self._hide_all_annotations_button = hide_all_annotations_button
        change_annotation_category_button = self.findChild(QPushButton, "changeAnnotationCategoryButton")
        if change_annotation_category_button is None:
            raise RuntimeError("Could not find 'changeAnnotationCategoryButton' in the UI.")
        self._change_annotation_category_button = change_annotation_category_button

    def _wire(self, app_state: AppState, annotation_workflow_controller: AnnotationWorkflowController) -> None:
        # UI -> State 
        self.show_category_names_checkbox.stateChanged.connect(lambda state: setattr(app_state.viewport, "show_category_names", bool(state)))
        # State -> checkbox
        app_state.viewport.showCategoryNamesChanged.connect(lambda value: self.show_category_names_checkbox.setChecked(value))
        # Checkbox -> UI Refresh
        self.show_category_names_checkbox.stateChanged.connect(self._services.annotation_sync.refresh_annotation_visibility)
        
        
        # UI -> State
        self.show_anno_ids_checkbox.stateChanged.connect(lambda state: setattr(app_state.viewport, "show_annotation_ids", bool(state)))
        # State -> checkbox
        app_state.viewport.showAnnotationIdsChanged.connect(lambda value: self.show_anno_ids_checkbox.setChecked(value))
        # Checkbox -> UI Refresh
        self.show_anno_ids_checkbox.stateChanged.connect(self._services.annotation_sync.refresh_annotation_visibility)

        # UI -> State
        self.marker_opacity_slider.valueChanged.connect(lambda value: setattr(app_state.viewport, "marker_opacity", int(value)))
        # State -> slider
        app_state.viewport.markerOpacityChanged.connect(lambda opacity: self.marker_opacity_slider.setValue(opacity))
        # Slider -> UI Refresh
        self.marker_opacity_slider.valueChanged.connect(self._services.annotation_sync.request_overlay_refresh)

        self.show_all_annotations_button.clicked.connect(self._services.show_all_annotations)
        self.hide_all_annotations_button.clicked.connect(self._services.hide_all_annotations)
        self.change_annotation_category_button.clicked.connect(annotation_workflow_controller.change_selected_annotation_category)
    

    def bind_and_wire(self, services: AppServices, app_state: AppState, annotation_workflow_controller: AnnotationWorkflowController) -> None:
        self._services = services
        self._app_state = app_state
        self._set_and_ensure_ui_components()
        self._wire(app_state, annotation_workflow_controller)
