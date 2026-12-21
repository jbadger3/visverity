from __future__ import annotations

import logging
from typing import Any

from PySide6.QtCore import QEvent, QObject, QSignalBlocker, QSize, QTimer, Signal
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication, QButtonGroup, QWidget

from visverity.annotation.types import AnnotationType
from visverity.annotation.shared.class_colors import normalize_class_color
from visverity.dataset.domain import DatasetQuery, SortKey, SplitFilter
from visverity.projects.project import Project
import visverity.resources.resources_rc  # noqa: F401
from visverity.resources.icon_utils import load_themed_icon
from visverity.state.project_state import ProjectState
from visverity.services.settings import settings_defaults as defaults
from visverity.services.undo.undo_manager import UndoManager
from visverity.ui.main_window.view_controllers.media_tags import MediaTagsController
from visverity.ui.main_window.view_controllers.media_filter_row import (
    FilterField,
    FilterColors,
    FilterOptions,
    FilterValue,
    MediaFilterRow,
)
from visverity.ui.main_window.view_controllers.media_listview_controller import (
    MediaListViewController,
)
from visverity.ui.main_window.view_controllers.ui_media_view_widget import (
    Ui_MediaViewWidgetController,
)

SEARCH_DEBOUNCE_MS = 250
_logger = logging.getLogger(__name__)
_SPLIT_FILTERS = (
    None,
    SplitFilter.TRAIN,
    SplitFilter.VAL,
    SplitFilter.TEST,
    SplitFilter.UNASSIGNED,
)
_ANNOTATION_LABELS = {
    AnnotationType.BBOX: "Bounding boxes",
    AnnotationType.MASK: "Masks",
    AnnotationType.POLYGON: "Polygons",
    AnnotationType.KEYPOINTS: "Keypoints",
    AnnotationType.CAPTION: "Captions",
    AnnotationType.IMAGE_CLASS: "Image labels",
}

_Criterion = tuple[FilterField | None, FilterValue | None]


class MediaViewWidgetController(QWidget):
    """Wraps the media list view for use as a segment page in MediaDockController."""

    filterNotice = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ui = Ui_MediaViewWidgetController()
        self.ui.setupUi(self)
        self.tags_controller = MediaTagsController(
            self.ui.tagsButton, self.media_list_view, self
        )
        self.tags_controller.optionsChanged.connect(self._load_tags)
        self.tags_controller.definitionsChanged.connect(self._tag_definitions_changed)
        self.tags_controller.assignmentsChanged.connect(
            self._refresh_tag_dependent_view
        )
        self._media_count: int | None = 0
        self.media_list_view.mediaCountChanged.connect(self._update_media_count)
        self.media_list_view.loadFailed.connect(self._media_load_failed)
        icon_color = self.palette().color(QPalette.ColorRole.WindowText)
        self.ui.searchIconLabel.setPixmap(
            load_themed_icon(":/icons/search.svg", icon_color).pixmap(QSize(18, 18))
        )
        self.ui.filtersGroupBox.setIcon(
            load_themed_icon(":/icons/filter.svg", icon_color)
        )
        button_color = QApplication.palette().color(QPalette.ColorRole.ButtonText)
        self.ui.tagsButton.setIcon(load_themed_icon(":/icons/tag.svg", button_color))
        self.ui.tagsButton.setStyleSheet(
            "QToolButton:enabled { color: palette(button-text); }"
        )
        for button, path in (
            (self.ui.addFilterButton, ":/icons/plus.svg"),
            (self.ui.clearFiltersButton, ":/icons/x.svg"),
        ):
            button.setStyleSheet("QToolButton:enabled { color: palette(button-text); }")
            button.setIcon(load_themed_icon(path, button_color))
        self._workspace_dataset_view: Any | None = None
        self._project: Project | None = None
        self._project_state: ProjectState | None = None
        self._classes: list[dict[str, Any]] = []
        self._tags: list[str] = []
        self._tag_colors: dict[str, str] = {}
        self._color_palette = defaults.COLOR_PALETTE
        self._rows: list[MediaFilterRow] = []
        self._row_snapshots: dict[tuple[Any, ...], list[_Criterion]] = {}
        self._query_key: tuple[Any, ...] | None = None
        self._applying_filters = False
        self._filter_layout_timer = QTimer(self)
        self._filter_layout_timer.setSingleShot(True)
        self._filter_layout_timer.timeout.connect(self._update_filter_rows_height)
        self.ui.filterRowsArea.viewport().installEventFilter(self)
        self.ui.filterRowsWidget.installEventFilter(self)
        self._split_buttons = (
            self.ui.allSplitButton,
            self.ui.trainSplitButton,
            self.ui.valSplitButton,
            self.ui.testSplitButton,
            self.ui.unassignedSplitButton,
        )
        self._split_group = QButtonGroup(self)
        for index, button in enumerate(self._split_buttons):
            self._split_group.addButton(button, index)
        self._split_group.idClicked.connect(self._set_split)
        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(SEARCH_DEBOUNCE_MS)
        self._search_timer.timeout.connect(self._apply_search_text)
        self.ui.searchLineEdit.textChanged.connect(self._search_timer.start)
        self.ui.addFilterButton.clicked.connect(self._add_empty_row)
        self.ui.clearFiltersButton.clicked.connect(self._clear_filters)
        self._update_row_presentation()

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if (
            watched is self.ui.filterRowsArea.viewport()
            and event.type() == QEvent.Type.Resize
        ) or (
            watched is self.ui.filterRowsWidget
            and event.type() == QEvent.Type.LayoutRequest
        ):
            self._filter_layout_timer.start(0)
        return super().eventFilter(watched, event)

    @property
    def media_list_view(self) -> MediaListViewController:
        return self.ui.mediaListViewController

    def _update_media_count(self, count: int | None, dataset_count: int | None) -> None:
        self._media_count = count
        if count is None or dataset_count is None:
            text = "Counting media..."
        elif self.media_list_view.show_deleted:
            text = f"Files: {count:,}"
        else:
            text = f"Files: {count:,} of {dataset_count:,}"
        self.ui.mediaCountLabel.setText(text)

    def _media_load_failed(self, _message: str) -> None:
        if self._media_count is None:
            self.ui.mediaCountLabel.setText("Media count unavailable")

    def set_project(self, project: Project | None) -> None:
        self._reset_search()
        if project is not self._project:
            self._clear_filters()
            self._row_snapshots.clear()
        self._project = project
        if project is None:
            self._classes = []
            self._tags = []
            self._tag_colors = {}
        else:
            self._classes = (
                self._project_state.classes
                if self._project_state is not None
                and self._project_state.current_project is project
                else project.load_classes()
            )
            self._load_tags()
        self._refresh_options()
        self.tags_controller.set_project(project)
        self.media_list_view.set_project(project)

    def set_project_state(self, project_state: ProjectState) -> None:
        """Bind class updates for the active project."""
        if self._project_state is project_state:
            return
        if self._project_state is not None:
            self._project_state.classesChanged.disconnect(self._classes_changed)
        self._project_state = project_state
        self.tags_controller.set_project_state(project_state)
        project_state.classesChanged.connect(self._classes_changed)
        if self._project is project_state.current_project:
            self._classes_changed(project_state.classes)

    def set_color_palette(self, palette_name: str) -> None:
        """Use the class panel's palette for classes without stored colors."""
        self._color_palette = palette_name
        self._refresh_options()

    def set_undo_manager(self, manager: UndoManager) -> None:
        """Bind tag edits to the application's undo stack."""
        self.tags_controller.set_undo_manager(manager)

    def _tag_definitions_changed(self, renamed: dict[str, str | None]) -> None:
        previous = (
            self._workspace_dataset_view.active_query
            if self._workspace_dataset_view is not None
            else None
        )
        removed = False
        for row in self._rows[:]:
            value = row.value
            if (
                row.field is FilterField.TAG
                and isinstance(value, str)
                and value in renamed
            ):
                replacement = renamed[value]
                if replacement is None:
                    self._discard_row(row)
                    removed = True
                else:
                    row.set_criterion(FilterField.TAG, replacement)
        self._row_snapshots.clear()
        self._apply_filters()
        if (
            self._workspace_dataset_view is not None
            and self._workspace_dataset_view.active_query == previous
        ):
            self._refresh_tag_dependent_view()
        if removed:
            self.filterNotice.emit(
                "A filtered tag was deleted. Filters changed; results may broaden."
            )

    def _refresh_tag_dependent_view(self, media_id: int | None = None) -> None:
        if self._workspace_dataset_view is None:
            return
        query = self._workspace_dataset_view.active_query
        if (
            media_id is not None
            and query.media_ids is not None
            and media_id not in query.media_ids
        ):
            return
        if query.tags or query.search_text or query.sort_key is SortKey.UPDATED_AT:
            self.media_list_view.refresh()

    def set_workspace_dataset_view(self, workspace_dataset_view: Any) -> None:
        if workspace_dataset_view is self._workspace_dataset_view:
            return
        if self._workspace_dataset_view is not None:
            self._workspace_dataset_view.activeQueryChanged.disconnect(self._sync_query)
        self._workspace_dataset_view = workspace_dataset_view
        self.tags_controller.set_workspace_view(workspace_dataset_view)
        self._row_snapshots.clear()
        self._query_key = None
        workspace_dataset_view.activeQueryChanged.connect(self._sync_query)
        self._sync_query(workspace_dataset_view.active_query)
        self.media_list_view.set_workspace_dataset_view(workspace_dataset_view)

    def clear(self) -> None:
        self._reset_search()
        self._clear_filters()
        self._row_snapshots.clear()
        self._project = None
        self.tags_controller.set_project(None)
        self._classes = []
        self._tags = []
        self._tag_colors = {}
        self._refresh_options()
        self.media_list_view.clear()

    def _options(self) -> FilterOptions:
        return {
            FilterField.ANNOTATION: [
                (label, value.value) for value, label in _ANNOTATION_LABELS.items()
            ],
            FilterField.SPLIT: [
                ("All", "all"),
                ("Train", "train"),
                ("Val", "val"),
                ("Test", "test"),
                ("Unassigned", "unassigned"),
            ],
            FilterField.CLASS: [
                (str(item["name"]), item["id"])
                for item in self._classes
                if not item.get("is_archived", False)
            ],
            FilterField.TAG: [(tag, tag) for tag in self._tags],
            FilterField.MEDIA: [
                ("Active", "active"),
                ("All", "all"),
                ("Deleted only", "deleted"),
            ],
        }

    def _add_empty_row(self) -> None:
        self._load_tags()
        self._add_row(None, None)
        self._remember_rows()
        self._update_row_presentation()

    def _add_row(self, field: FilterField | None, value: FilterValue | None) -> None:
        row = MediaFilterRow(self._options(), self.ui.filterRowsWidget)
        row.set_value_colors(self._value_colors())
        row.set_criterion(field, value)
        row.changed.connect(self._apply_filters)
        row.removeRequested.connect(lambda: self._remove_row(row))
        row.valuesOpening.connect(
            lambda: self._load_tags() if row.field is FilterField.TAG else None
        )
        self._rows.append(row)
        self.ui.filterRowsLayout.addWidget(row)

    def _discard_row(self, row: MediaFilterRow) -> None:
        self._rows.remove(row)
        self.ui.filterRowsLayout.removeWidget(row)
        row.hide()
        row.deleteLater()

    def _remove_row(self, row: MediaFilterRow) -> None:
        self._discard_row(row)
        self._apply_filters()

    def _refresh_options(self) -> None:
        options = self._options()
        colors = self._value_colors()
        for row in self._rows:
            row.set_value_colors(colors)
            row.set_options(options)
        self._update_row_presentation()

    def _value_colors(self) -> FilterColors:
        colors: FilterColors = {
            (FilterField.CLASS, item["id"]): normalize_class_color(
                item.get("color"), item["id"], self._color_palette
            )
            for item in self._classes
            if not item.get("is_archived", False)
        }
        colors.update(
            ((FilterField.TAG, name), color) for name, color in self._tag_colors.items()
        )
        return colors

    def _load_tags(self) -> None:
        if self._project is None:
            return
        index = self._project.get_index()
        try:
            tags = index.list_tag_records()
        finally:
            index.close()
        self._tags = [tag.name for tag in tags]
        self._tag_colors = {}
        for tag in tags:
            if tag.color:
                color = QColor(tag.color)
                if color.isValid():
                    self._tag_colors[tag.name] = color.name()
                else:
                    _logger.warning("Invalid color for tag %r: %r", tag.name, tag.color)
        self._refresh_options()

    @staticmethod
    def _key(query: DatasetQuery) -> tuple[Any, ...]:
        splits = (query.split,) if query.split is not None else query.splits
        return (
            splits,
            query.annotation_types,
            query.class_ids,
            query.tags,
            query.include_deleted,
            query.deleted_only,
            query.active_only,
        )

    def _remember_rows(self) -> None:
        if self._workspace_dataset_view is not None:
            key = self._key(self._workspace_dataset_view.active_query)
            self._row_snapshots[key] = [(row.field, row.value) for row in self._rows]

    def _set_split(self, index: int) -> None:
        for row in self._rows[:]:
            if row.field is FilterField.SPLIT:
                self._discard_row(row)
        split = _SPLIT_FILTERS[index]
        if split is not None:
            self._add_row(FilterField.SPLIT, split.value)
        self._apply_filters()

    def _sync_split(self, query: DatasetQuery) -> None:
        splits = (query.split,) if query.split is not None else query.splits
        self.ui.splitGroupBox.setTitle(
            "Split (Multiple)" if len(splits) > 1 else "Split"
        )
        self._split_group.setExclusive(False)
        for button in self._split_buttons:
            button.setChecked(False)
        self._split_group.setExclusive(True)
        if len(splits) <= 1:
            self._split_buttons[
                _SPLIT_FILTERS.index(splits[0] if splits else None)
            ].setChecked(True)

    def _sync_query(self, query: DatasetQuery) -> None:
        if (
            self._project is not None
            and self._workspace_dataset_view is not None
            and query.class_ids
        ):
            active_ids = {
                item["id"]
                for item in self._classes
                if not item.get("is_archived", False)
            }
            selected = tuple(value for value in query.class_ids if value in active_ids)
            if selected != query.class_ids:
                criteria = self._row_snapshots.get(self._key(query))
                if criteria is not None:
                    cleaned = query.with_changes(class_ids=selected)
                    self._row_snapshots[self._key(cleaned)] = [
                        (field, value)
                        for field, value in criteria
                        if field is not FilterField.CLASS
                        or value is None
                        or value in active_ids
                    ]
                self._workspace_dataset_view.update_active_query(class_ids=selected)
                self.filterNotice.emit(
                    "A selected class is no longer available. Filters changed; results may broaden."
                )
                return
        key = self._key(query)
        self._sync_split(query)
        if not self._applying_filters and key != self._query_key:
            criteria = self._row_snapshots.get(key)
            if criteria is None:
                splits = (query.split,) if query.split is not None else query.splits
                criteria = [
                    *((FilterField.SPLIT, value.value) for value in splits),
                    *(
                        (FilterField.ANNOTATION, value.value)
                        for value in query.annotation_types
                    ),
                    *((FilterField.CLASS, value) for value in query.class_ids),
                    *((FilterField.TAG, value) for value in query.tags),
                ]
                if query.include_deleted or query.deleted_only:
                    criteria.append(
                        (FilterField.MEDIA, "deleted" if query.deleted_only else "all")
                    )
                if query.active_only:
                    criteria.append((FilterField.MEDIA, "active"))
            for row in self._rows[:]:
                self._discard_row(row)
            for field, value in criteria:
                self._add_row(field, value)
        self._query_key = key
        self._update_row_presentation()

    def _apply_filters(self) -> None:
        groups: dict[FilterField, list[FilterValue]] = {
            field: [] for field in FilterField
        }
        for row in self._rows:
            if row.field is not None and row.value is not None:
                groups[row.field].append(row.value)
        split_values = groups[FilterField.SPLIT]
        splits = tuple(
            dict.fromkeys(
                SplitFilter(value) for value in split_values if value != "all"
            )
        )
        states = groups[FilterField.MEDIA]
        deleted_only = "deleted" in states
        all_media = "all" in states and not deleted_only
        if self._workspace_dataset_view is not None:
            self._applying_filters = True
            try:
                self._workspace_dataset_view.update_active_query(
                    split=splits[0] if len(splits) == 1 else None,
                    splits=splits if len(splits) > 1 else (),
                    annotation_types=tuple(
                        AnnotationType(value)
                        for value in groups[FilterField.ANNOTATION]
                    ),
                    class_ids=tuple(groups[FilterField.CLASS]),
                    tags=tuple(groups[FilterField.TAG]),
                    include_deleted=all_media,
                    deleted_only=deleted_only,
                    active_only="active" in states,
                )
            finally:
                self._applying_filters = False
            self._query_key = self._key(self._workspace_dataset_view.active_query)
            self._remember_rows()
            self._sync_split(self._workspace_dataset_view.active_query)
        self._update_row_presentation()

    def _update_row_presentation(self) -> None:
        for index, row in enumerate(self._rows):
            row.and_label.setVisible(index > 0)
        completed = [
            row for row in self._rows if row.field is not None and row.value is not None
        ]
        self.ui.filtersGroupBox.setTitle(
            f"Filter ({len(completed)})" if completed else "Filter"
        )
        self.ui.filterRowsArea.setVisible(bool(self._rows))
        self._update_filter_rows_height()

    def _update_filter_rows_height(self) -> None:
        if self._rows:
            width = self.ui.filterRowsArea.viewport().width()
            height = self.ui.filterRowsLayout.heightForWidth(width)
            self.ui.filterRowsArea.setFixedHeight(min(150, height + 4))

    def _clear_filters(self) -> None:
        for row in self._rows[:]:
            self._discard_row(row)
        self._apply_filters()

    def _classes_changed(self, classes: list[dict[str, Any]]) -> None:
        if (
            self._project_state is None
            or self._project is not self._project_state.current_project
        ):
            return
        self._classes = classes
        active_ids = {
            item["id"] for item in classes if not item.get("is_archived", False)
        }
        removed = False
        for row in self._rows[:]:
            if (
                row.field is FilterField.CLASS
                and row.value is not None
                and row.value not in active_ids
            ):
                self._discard_row(row)
                removed = True
        self._refresh_options()
        if removed:
            self._apply_filters()
            self.filterNotice.emit(
                "A selected class is no longer available. Filters changed; results may broaden."
            )
        elif self._workspace_dataset_view is not None:
            query = self._workspace_dataset_view.active_query
            if (
                query.search_text
                or query.class_names
                or query.class_ids
                or query.annotation_types
            ):
                self.media_list_view.refresh()

    def _apply_search_text(self) -> None:
        if self._workspace_dataset_view is None:
            return
        self._workspace_dataset_view.update_active_query(
            search_text=self.ui.searchLineEdit.text()
        )

    def _reset_search(self) -> None:
        self._search_timer.stop()
        with QSignalBlocker(self.ui.searchLineEdit):
            self.ui.searchLineEdit.clear()
        if self._workspace_dataset_view is not None:
            self._workspace_dataset_view.update_active_query(search_text=None)

    def remove_image_path(self, path_value: str) -> bool:
        return self.media_list_view.remove_image_path(path_value)

    def restore_image_path(self, path_value: str) -> bool:
        return self.media_list_view.restore_image_path(path_value)

    def capture_view_state(self) -> dict[str, Any]:
        # TODO: capture scroll position/current selection for restore on segment switch-back.
        return {}

    def restore_view_state(self, state: dict[str, Any]) -> None:
        # TODO: re-apply scroll position/current selection captured by capture_view_state().
        pass
