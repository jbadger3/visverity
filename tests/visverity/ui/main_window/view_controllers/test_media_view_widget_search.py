from __future__ import annotations

from pathlib import Path

import pytest
import qdarktheme
from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication, QPushButton, QStyle, QStyleOptionComboBox

from visverity.annotation.types import AnnotationType
from visverity.annotation.shared.class_colors import normalize_class_color
from visverity.dataset.domain import (
    DatasetMediaItem,
    DatasetQuery,
    SplitFilter,
)
from visverity.dataset.empty_workspace_dataset_provider import (
    EmptyWorkspaceDatasetProvider,
)
from visverity.dataset.workspace_dataset_view import WorkspaceDatasetView
from visverity.dataset.project_workspace_dataset_provider import (
    ProjectWorkspaceDatasetProvider,
)
from visverity.projects.project import Project
from visverity.state.project_state import ProjectState
from visverity.ui.main_window.view_controllers.media_filter_row import FilterField
from visverity.ui.main_window.view_controllers.media_view_widget_controller import (
    MediaViewWidgetController,
)


class _SearchProvider(EmptyWorkspaceDatasetProvider):
    def count_media(self, *, query: DatasetQuery) -> int:
        return len(self.get_media_page(limit=200, offset=0, query=query))

    def get_media_page(
        self, *, limit: int, offset: int, query: DatasetQuery
    ) -> list[DatasetMediaItem]:
        del limit
        if offset:
            return []
        names = ["cat.png", "dog.png"]
        if query.search_text:
            names = [name for name in names if name.startswith(query.search_text)]
        return [
            DatasetMediaItem(media_id=i, absolute_path=Path("/tmp") / name)
            for i, name in enumerate(names, 1)
        ]


def _ensure_app() -> QApplication:
    return QApplication.instance() or QApplication([])


def _add_filter(widget, field, value):
    widget.ui.addFilterButton.click()
    row = widget._rows[-1]
    row.field_combo.setCurrentIndex(row.field_combo.findData(field.value))
    row.value_combo.setCurrentIndex(row.value_combo.findData(value))
    return row


def test_search_text_filters_rows_and_clearing_restores_them(tmp_path: Path) -> None:
    _ensure_app()
    view = WorkspaceDatasetView(provider=_SearchProvider())
    widget = MediaViewWidgetController()
    widget.set_workspace_dataset_view(view)
    widget.set_project(Project.create(tmp_path / "project"))
    model = widget.media_list_view.model()
    assert model.rowCount() == 2

    widget.ui.searchLineEdit.setText("cat")
    widget._search_timer.timeout.emit()
    assert model.rowCount() == 1

    widget.ui.searchLineEdit.clear()
    widget._search_timer.timeout.emit()
    assert model.rowCount() == 2


def test_media_state_filter_updates_query(qtbot) -> None:
    view = WorkspaceDatasetView(provider=_SearchProvider())
    widget = MediaViewWidgetController()
    qtbot.addWidget(widget)
    widget.set_workspace_dataset_view(view)

    row = _add_filter(widget, FilterField.MEDIA, "all")
    assert view.active_query.include_deleted
    row.value_combo.setCurrentIndex(row.value_combo.findData("deleted"))
    assert view.active_query.deleted_only
    assert not view.active_query.include_deleted
    widget.ui.clearFiltersButton.click()
    assert not view.active_query.deleted_only


def test_footer_counts_entire_slice_and_updates_with_filters(
    tmp_path: Path, qtbot
) -> None:
    project = Project.create(tmp_path / "project")
    project.save_classes([{"id": 1, "name": "fish"}, {"id": 2, "name": "dog"}])
    index = project.get_index()
    try:
        for name, class_id in (("fish-1", 1), ("fish-2", 1), ("dog", 2)):
            media_id = index.upsert_media(rel_path=f"media/{name}.png")
            index.replace_media_class_counts(media_id, {("bbox", class_id): 1})
            index.assign_media_split(media_id, "train" if name == "fish-1" else "val")
        deleted = index.upsert_media(rel_path="media/deleted.png")
        index.delete_media(deleted)
    finally:
        index.close()
    view = WorkspaceDatasetView(
        provider=ProjectWorkspaceDatasetProvider(project=project)
    )
    widget = MediaViewWidgetController()
    qtbot.addWidget(widget)
    widget.media_list_view._page_size = 1
    widget.set_workspace_dataset_view(view)
    widget.set_project(project)
    label = widget.ui.mediaCountLabel
    qtbot.waitUntil(lambda: label.text() == "Files: 3 of 3")
    assert widget.media_list_view.model().rowCount() == 1
    widget.media_list_view.load_next_page()
    qtbot.waitUntil(lambda: widget.media_list_view.model().rowCount() == 2)
    assert label.text() == "Files: 3 of 3"

    _add_filter(widget, FilterField.CLASS, 1)
    qtbot.waitUntil(lambda: label.text() == "Files: 2 of 3")
    widget.ui.trainSplitButton.click()
    qtbot.waitUntil(lambda: label.text() == "Files: 1 of 3")
    widget.ui.searchLineEdit.setText("dog")
    widget._search_timer.timeout.emit()
    qtbot.waitUntil(lambda: label.text() == "Files: 0 of 3")
    widget.ui.searchLineEdit.clear()
    widget._search_timer.timeout.emit()
    widget.ui.clearFiltersButton.click()
    qtbot.waitUntil(lambda: label.text() == "Files: 3 of 3")
    state = _add_filter(widget, FilterField.MEDIA, "all")
    qtbot.waitUntil(lambda: label.text() == "Files: 4")
    state.value_combo.setCurrentIndex(state.value_combo.findData("deleted"))
    qtbot.waitUntil(lambda: label.text() == "Files: 1")
    widget.ui.searchLineEdit.setText("fish")
    widget._search_timer.timeout.emit()
    qtbot.waitUntil(lambda: label.text() == "Files: 0")
    widget.clear()
    assert label.text() == "Files: 0 of 0"
    qtbot.waitUntil(lambda: not widget.media_list_view._runtime_jobs.active_jobs())


def test_footer_reports_count_failure_and_recovers(
    tmp_path: Path, qtbot, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = Project.create(tmp_path / "project")
    view = WorkspaceDatasetView(
        provider=ProjectWorkspaceDatasetProvider(project=project)
    )
    widget = MediaViewWidgetController()
    qtbot.addWidget(widget)
    widget.set_workspace_dataset_view(view)
    original = ProjectWorkspaceDatasetProvider.count_media
    failures = []
    widget.media_list_view.loadFailed.connect(failures.append)

    def fail(_provider, *, query):
        raise ValueError("count query failed")

    monkeypatch.setattr(ProjectWorkspaceDatasetProvider, "count_media", fail)
    widget.set_project(project)
    qtbot.waitUntil(
        lambda: widget.ui.mediaCountLabel.text() == "Media count unavailable"
    )
    assert failures == ["count query failed"]
    monkeypatch.setattr(ProjectWorkspaceDatasetProvider, "count_media", original)
    widget.media_list_view.refresh()
    assert widget.ui.mediaCountLabel.text() == "Counting media..."
    qtbot.waitUntil(lambda: widget.ui.mediaCountLabel.text() == "Files: 0 of 0")


def test_custom_provider_publishes_queries_without_project(qtbot) -> None:
    view = WorkspaceDatasetView(provider=_SearchProvider())
    widget = MediaViewWidgetController()
    qtbot.addWidget(widget)
    widget.set_workspace_dataset_view(view)
    pages = []
    view.mediaPageChanged.connect(pages.append)
    view.update_active_query(search_text="cat")
    assert len(pages) == 1
    assert [item.absolute_path.name for item in pages[0]] == ["cat.png"]
    assert widget.ui.mediaCountLabel.text() == "Files: 1 of 2"


def test_filter_panel_combines_choices_and_tracks_archived_classes(
    tmp_path: Path, qtbot
) -> None:
    project = Project.create(tmp_path / "project")
    classes = project.save_classes([{"id": 1, "name": "dog"}, {"id": 2, "name": "car"}])
    index = project.get_index()
    try:
        same = index.upsert_media(rel_path="media/same.png")
        separate = index.upsert_media(rel_path="media/separate.png")
        index.replace_media_class_counts(same, {("bbox", 1): 1})
        index.replace_media_class_counts(separate, {("mask", 1): 1, ("bbox", 2): 1})
        conn = index._get_connection()
        conn.execute("INSERT INTO tags(name) VALUES ('night')")
        tag_id = conn.execute("SELECT id FROM tags WHERE name = 'night'").fetchone()[0]
        conn.execute("INSERT INTO media_tags VALUES (?, ?)", (same, tag_id))
        conn.execute("INSERT INTO media_tags VALUES (?, ?)", (separate, tag_id))
    finally:
        index.close()
    view = WorkspaceDatasetView(
        provider=ProjectWorkspaceDatasetProvider(project=project)
    )
    state = ProjectState(current_project=project, classes=classes)
    widget = MediaViewWidgetController()
    qtbot.addWidget(widget)
    widget.set_workspace_dataset_view(view)
    widget.set_project_state(state)
    widget.set_project(project)
    notices = []
    widget.filterNotice.connect(notices.append)

    _add_filter(widget, FilterField.ANNOTATION, "bbox")
    class_row = _add_filter(widget, FilterField.CLASS, 1)
    _add_filter(widget, FilterField.TAG, "night")
    assert view.active_query.annotation_types == (AnnotationType.BBOX,)
    assert view.active_query.class_ids == (1,)
    assert view.active_query.tags == ("night",)
    qtbot.waitUntil(lambda: widget.media_list_view.model().rowCount() == 1)
    assert class_row.value_combo.currentText() == "dog"
    mask = _add_filter(widget, FilterField.ANNOTATION, "mask")
    qtbot.waitUntil(lambda: not widget.media_list_view._is_loading)
    assert widget.media_list_view.model().rowCount() == 0
    mask.remove_button.click()
    qtbot.waitUntil(lambda: widget.media_list_view.model().rowCount() == 1)

    with view.override(
        active_query=DatasetQuery(
            annotation_types=(AnnotationType.CAPTION,), deleted_only=True
        )
    ):
        assert any(
            row.field is FilterField.MEDIA and row.value == "deleted"
            for row in widget._rows
        )
        assert any(row.value_combo.currentText() == "Captions" for row in widget._rows)
    assert not any(row.field is FilterField.MEDIA for row in widget._rows)
    assert any(row.value_combo.currentText() == "dog" for row in widget._rows)

    renamed = project.save_classes(
        [{"id": 1, "name": "puppy"}, {"id": 2, "name": "car"}]
    )
    state.classes = renamed
    assert view.active_query.class_ids == (1,)
    assert any(row.value_combo.currentText() == "puppy" for row in widget._rows)
    state.classes = project.set_class_archived(1, True)
    assert view.active_query.class_ids == ()
    assert not any(
        row.field is FilterField.CLASS and row.value == 1 for row in widget._rows
    )
    assert all(value != 1 for _, value in widget._options()[FilterField.CLASS])
    assert notices and "broaden" in notices[0]
    state.classes = project.set_class_archived(1, False)
    assert any(value == 1 for _, value in widget._options()[FilterField.CLASS])
    assert view.active_query.class_ids == ()


def test_split_selector_filters_search_and_tracks_query_changes(
    tmp_path: Path, qtbot
) -> None:
    project = Project.create(tmp_path / "project")
    index = project.get_index()
    try:
        train = index.upsert_media(rel_path="media/dog.png")
        val = index.upsert_media(rel_path="media/cat.png")
        index.upsert_media(rel_path="media/unassigned.png")
        index.assign_media_split(train, "train")
        index.assign_media_split(val, "val")
    finally:
        index.close()
    view = WorkspaceDatasetView(
        provider=ProjectWorkspaceDatasetProvider(project=project)
    )
    widget = MediaViewWidgetController()
    qtbot.addWidget(widget)
    widget.set_workspace_dataset_view(view)
    widget.set_project(project)
    model = widget.media_list_view.model()
    qtbot.waitUntil(lambda: model.rowCount() == 3)

    widget.ui.trainSplitButton.click()
    assert widget.ui.trainSplitButton.isChecked()
    assert view.active_query.split is SplitFilter.TRAIN
    qtbot.waitUntil(lambda: model.rowCount() == 1)
    widget.ui.searchLineEdit.setText("cat")
    widget._search_timer.timeout.emit()
    qtbot.waitUntil(lambda: not widget.media_list_view._is_loading)
    assert model.rowCount() == 0
    widget.ui.valSplitButton.click()
    assert view.active_query.search_text == "cat"
    qtbot.waitUntil(lambda: model.rowCount() == 1)
    widget.ui.searchLineEdit.clear()
    widget._search_timer.timeout.emit()
    widget.ui.unassignedSplitButton.click()
    assert view.active_query.split is SplitFilter.UNASSIGNED
    qtbot.waitUntil(lambda: model.rowCount() == 1)

    with view.override(active_query=DatasetQuery(split=SplitFilter.TEST)):
        assert widget.ui.testSplitButton.isChecked()
        qtbot.waitUntil(lambda: not widget.media_list_view._is_loading)
        assert model.rowCount() == 0
    assert widget.ui.unassignedSplitButton.isChecked()
    qtbot.waitUntil(lambda: model.rowCount() == 1)
    widget.set_project(project)
    assert widget.ui.unassignedSplitButton.isChecked()
    widget.clear()
    assert widget.ui.allSplitButton.isChecked()
    assert view.active_query.split is None


def test_rows_combine_split_values_and_synchronize_shortcut(
    tmp_path: Path, qtbot
) -> None:
    project = Project.create(tmp_path / "project")
    index = project.get_index()
    try:
        train = index.upsert_media(rel_path="media/train.png")
        val = index.upsert_media(rel_path="media/val.png")
        index.upsert_media(rel_path="media/unassigned.png")
        index.assign_media_split(train, "train")
        index.assign_media_split(val, "val")
    finally:
        index.close()
    view = WorkspaceDatasetView(
        provider=ProjectWorkspaceDatasetProvider(project=project)
    )
    widget = MediaViewWidgetController()
    qtbot.addWidget(widget)
    widget.set_workspace_dataset_view(view)
    widget.set_project(project)

    _add_filter(widget, FilterField.SPLIT, "train")
    _add_filter(widget, FilterField.SPLIT, "unassigned")
    assert view.active_query.splits == (SplitFilter.TRAIN, SplitFilter.UNASSIGNED)
    qtbot.waitUntil(lambda: not widget.media_list_view._is_loading)
    assert widget.media_list_view.model().rowCount() == 0
    assert widget.ui.splitGroupBox.title() == "Split (Multiple)"
    assert not any(button.isChecked() for button in widget._split_buttons)
    widget.ui.valSplitButton.click()
    assert view.active_query.split is SplitFilter.VAL
    assert view.active_query.splits == ()
    assert [(row.field, row.value) for row in widget._rows] == [
        (FilterField.SPLIT, "val")
    ]
    qtbot.waitUntil(lambda: widget.media_list_view.model().rowCount() == 1)

    all_row = _add_filter(widget, FilterField.SPLIT, "all")
    assert view.active_query.split is SplitFilter.VAL
    assert widget.ui.valSplitButton.isChecked()
    qtbot.waitUntil(lambda: widget.media_list_view.model().rowCount() == 1)
    all_row.remove_button.click()
    assert view.active_query.split is SplitFilter.VAL
    widget.ui.clearFiltersButton.click()
    assert not widget._rows and view.active_query.split is None


def test_incomplete_rows_survive_search_and_override_restore(qtbot) -> None:
    view = WorkspaceDatasetView(provider=_SearchProvider())
    widget = MediaViewWidgetController()
    qtbot.addWidget(widget)
    widget.set_workspace_dataset_view(view)
    _add_filter(widget, FilterField.SPLIT, "train")
    widget.ui.addFilterButton.click()
    incomplete = widget._rows[-1]
    incomplete.field_combo.setCurrentIndex(
        incomplete.field_combo.findData(FilterField.TAG.value)
    )
    view.update_active_query(search_text="cat")
    assert widget._rows[-1] is incomplete
    assert incomplete.value is None
    with view.override(active_query=DatasetQuery(split=SplitFilter.VAL)):
        assert [(row.field, row.value) for row in widget._rows] == [
            (FilterField.SPLIT, "val")
        ]
    assert [(row.field, row.value) for row in widget._rows] == [
        (FilterField.SPLIT, "train"),
        (FilterField.TAG, None),
    ]


def test_media_state_rows_use_and(tmp_path: Path, qtbot) -> None:
    project = Project.create(tmp_path / "project")
    index = project.get_index()
    try:
        index.upsert_media(rel_path="media/active.png")
        deleted_id = index.upsert_media(rel_path="media/deleted.png")
        index.delete_media(deleted_id)
    finally:
        index.close()
    view = WorkspaceDatasetView(
        provider=ProjectWorkspaceDatasetProvider(project=project)
    )
    widget = MediaViewWidgetController()
    qtbot.addWidget(widget)
    widget.set_workspace_dataset_view(view)
    widget.set_project(project)
    model = widget.media_list_view.model()
    active = _add_filter(widget, FilterField.MEDIA, "active")
    all_row = _add_filter(widget, FilterField.MEDIA, "all")
    qtbot.waitUntil(lambda: not widget.media_list_view._is_loading)
    assert model.rowCount() == 1
    deleted = _add_filter(widget, FilterField.MEDIA, "deleted")
    assert view.active_query.active_only and view.active_query.deleted_only
    assert not view.active_query.include_deleted
    qtbot.waitUntil(lambda: not widget.media_list_view._is_loading)
    assert model.rowCount() == 0
    active.remove_button.click()
    assert not view.active_query.active_only
    assert view.active_query.deleted_only and not view.active_query.include_deleted
    qtbot.waitUntil(lambda: not widget.media_list_view._is_loading)
    assert model.rowCount() == 1
    assert model.item(0).text() == "deleted.png (deleted)"
    deleted.remove_button.click()
    qtbot.waitUntil(lambda: not widget.media_list_view._is_loading)
    assert model.rowCount() == 2
    all_row.remove_button.click()
    assert not view.active_query.deleted_only and not view.active_query.include_deleted


def test_and_labels_follow_rows_when_added_removed_and_restored(qtbot) -> None:
    view = WorkspaceDatasetView(provider=_SearchProvider())
    widget = MediaViewWidgetController()
    qtbot.addWidget(widget)
    widget.set_workspace_dataset_view(view)
    first = _add_filter(widget, FilterField.ANNOTATION, "bbox")
    second = _add_filter(widget, FilterField.ANNOTATION, "mask")
    third = _add_filter(widget, FilterField.TAG, "night")
    assert first.and_label.isHidden()
    assert not second.and_label.isHidden()
    assert second.and_label.text() == "AND"
    assert not third.and_label.isHidden()
    first.remove_button.click()
    assert second.and_label.isHidden()
    assert not third.and_label.isHidden()
    with view.override(active_query=DatasetQuery(split=SplitFilter.VAL)):
        assert len(widget._rows) == 1
        assert widget._rows[0].and_label.isHidden()
    assert [row.and_label.isHidden() for row in widget._rows] == [True, False]


def test_filter_rows_fit_narrow_dock_and_scroll_vertically(qtbot) -> None:
    widget = MediaViewWidgetController()
    qtbot.addWidget(widget)
    widget.resize(320, 600)
    widget.show()
    assert widget.ui.filtersGroupBox.isVisible()
    assert widget.ui.addFilterButton.isVisible()
    assert widget.ui.addFilterButton.text() == ""
    assert widget.ui.addFilterButton.accessibleName() == "Add filter"
    assert widget.ui.clearFiltersButton.text() == "Clear all"
    assert widget.ui.clearFiltersButton.accessibleName() == "Clear all filters"
    assert widget.ui.addFilterButton.autoRaise()
    assert widget.ui.clearFiltersButton.autoRaise()
    assert not widget.ui.addFilterButton.icon().isNull()
    assert not widget.ui.clearFiltersButton.icon().isNull()
    assert not widget.ui.searchIconLabel.pixmap().isNull()
    assert widget.ui.filtersGroupBox.title() == "Filter"
    assert (
        widget.ui.searchIconLabel.geometry().right()
        < widget.ui.searchLineEdit.geometry().left()
    )
    buttons = widget.ui.filterButtonsLayout.geometry()
    add_button = widget.ui.addFilterButton.geometry()
    clear_button = widget.ui.clearFiltersButton.geometry()
    assert add_button.left() == buttons.left()
    assert clear_button.right() == buttons.right()
    assert add_button.center().y() == clear_button.center().y()
    row = _add_filter(widget, FilterField.ANNOTATION, "bbox")
    assert widget.ui.filtersGroupBox.title() == "Filter (1)"
    qtbot.waitUntil(lambda: row.field_combo.isVisible())
    qtbot.waitUntil(
        lambda: (
            widget.ui.filterRowsArea.geometry().bottom()
            < widget.ui.addFilterButton.geometry().top()
        )
    )

    def assert_text_fits(combo, *, check_tooltip=True):
        def fits():
            option = QStyleOptionComboBox()
            option.initFrom(combo)
            edit_rect = combo.style().subControlRect(
                QStyle.ComplexControl.CC_ComboBox,
                option,
                QStyle.SubControl.SC_ComboBoxEditField,
                combo,
            )
            return edit_rect.width() >= combo.fontMetrics().horizontalAdvance(
                combo.currentText()
            )

        qtbot.waitUntil(fits)
        if check_tooltip and combo.currentData() is not None:
            assert combo.toolTip() == combo.currentText()

    for index in range(row.field_combo.count()):
        row.field_combo.setCurrentIndex(index)
        assert_text_fits(row.field_combo)
    row.field_combo.setCurrentIndex(
        row.field_combo.findData(FilterField.ANNOTATION.value)
    )
    for index in range(row.value_combo.count()):
        row.value_combo.setCurrentIndex(index)
        assert_text_fits(row.value_combo)
    for _ in range(4):
        widget.ui.addFilterButton.click()
    qtbot.waitUntil(lambda: widget.ui.filterRowsArea.verticalScrollBar().maximum() > 0)
    assert widget.ui.filterRowsArea.horizontalScrollBar().maximum() == 0
    assert_text_fits(row.field_combo)
    assert_text_fits(row.value_combo)
    long_name = "A deliberately long class name " * 4
    widget._classes = [{"id": 1, "name": long_name}]
    class_row = _add_filter(widget, FilterField.CLASS, 1)
    assert class_row.value_combo.toolTip() == long_name


def test_filter_group_stays_compact_and_leaves_extra_space_for_media(qtbot) -> None:
    widget = MediaViewWidgetController()
    qtbot.addWidget(widget)
    widget.resize(450, 600)
    widget.show()
    group = widget.ui.filtersGroupBox
    qtbot.waitUntil(lambda: group.height() == group.sizeHint().height())
    empty_height = group.height()
    media_height = widget.media_list_view.height()
    widget.resize(450, 900)
    qtbot.waitUntil(lambda: widget.media_list_view.height() > media_height)
    assert group.height() == empty_height

    row = _add_filter(widget, FilterField.ANNOTATION, "bbox")
    qtbot.waitUntil(lambda: group.height() > empty_height)
    qtbot.waitUntil(lambda: group.height() == group.sizeHint().height())
    assert widget.ui.filterRowsArea.geometry().bottom() < (
        widget.ui.addFilterButton.geometry().top()
    )
    row.remove_button.click()
    qtbot.waitUntil(lambda: group.height() == empty_height)


def test_filter_rows_wrap_and_dropdowns_fit_selection_not_longest_option(qtbot) -> None:
    widget = MediaViewWidgetController()
    qtbot.addWidget(widget)
    long_name = "A much longer class name than dog " * 2
    widget._classes = [{"id": 1, "name": "dog"}, {"id": 2, "name": long_name}]
    widget.resize(700, 600)
    widget.show()
    row = _add_filter(widget, FilterField.CLASS, 1)

    def combo_position(combo):
        return combo.mapTo(row, combo.rect().topLeft())

    def same_line():
        return abs(
            combo_position(row.field_combo).y() - combo_position(row.value_combo).y()
        ) < min(row.field_combo.height(), row.value_combo.height())

    qtbot.waitUntil(same_line)
    short_width = row.value_combo.sizeHint().width()
    qtbot.waitUntil(lambda: row.value_combo.width() == short_width)
    row.value_combo.showPopup()
    try:
        popup = row.value_combo.view()
        qtbot.waitUntil(popup.isVisible)
        assert (
            popup.viewport().width()
            >= row.value_combo.fontMetrics().horizontalAdvance(long_name)
        )
        assert popup.width() > short_width
    finally:
        row.value_combo.hidePopup()
    assert row.value_combo.width() == short_width

    row.value_combo.setCurrentIndex(row.value_combo.findData(2))
    qtbot.waitUntil(lambda: row.value_combo.width() > short_width)
    long_width = row.value_combo.sizeHint().width()
    widget.resize(320, 600)
    qtbot.waitUntil(
        lambda: (
            combo_position(row.value_combo).y() > combo_position(row.field_combo).y()
        )
    )
    qtbot.waitUntil(
        lambda: (
            combo_position(row.value_combo).y() + row.value_combo.height()
            <= row.height()
        )
    )
    assert row.value_combo.width() < long_width
    assert row.value_combo.toolTip() == long_name
    assert widget.ui.filterRowsArea.horizontalScrollBar().maximum() == 0

    row.value_combo.setCurrentIndex(row.value_combo.findData(1))
    widget.resize(700, 600)
    qtbot.waitUntil(same_line)
    qtbot.waitUntil(lambda: row.value_combo.width() == short_width)


@pytest.mark.parametrize("count", [9, 10])
@pytest.mark.parametrize("field", [FilterField.CLASS, FilterField.TAG])
def test_large_value_lists_offer_search_without_changing_filter_until_selected(
    qtbot, count, field
) -> None:
    view = WorkspaceDatasetView(provider=_SearchProvider())
    widget = MediaViewWidgetController()
    qtbot.addWidget(widget)
    widget.set_workspace_dataset_view(view)
    names = [f"Value {index:02d} [pet]" for index in range(count)]
    widget._classes = [
        {"id": index + 1, "name": name} for index, name in enumerate(names)
    ]
    widget._tags = names
    widget.resize(450, 600)
    widget.show()
    row = _add_filter(widget, field, None)
    combo = row.value_combo
    combo.showPopup()
    try:
        if count == 9:
            assert combo._search_popup is None
            qtbot.waitUntil(combo.view().isVisible)
            return
        popup = combo._search_popup
        assert popup is not None
        qtbot.waitUntil(popup.search_edit.hasFocus)
        assert popup.search_edit.geometry().bottom() < popup.list_view.geometry().top()
        qtbot.waitUntil(lambda: popup.list_view.verticalScrollBar().maximum() > 0)
        query = view.active_query
        qtbot.keyClicks(popup.search_edit, "08 [P")
        assert popup.list_view.model().rowCount() == 1
        assert combo.count() == count + 1
        assert view.active_query == query
        assert row.value is None
        if field is FilterField.CLASS:
            index = popup.list_view.model().index(0, 0)
            qtbot.mouseClick(
                popup.list_view.viewport(),
                Qt.MouseButton.LeftButton,
                pos=popup.list_view.visualRect(index).center(),
            )
        else:
            qtbot.keyClick(popup.search_edit, Qt.Key.Key_Return)
        assert not popup.isVisible()
        assert row.value == (9 if field is FilterField.CLASS else names[8])
        assert view.active_query.class_ids == (
            (9,) if field is FilterField.CLASS else ()
        )
        assert view.active_query.tags == (
            (names[8],) if field is FilterField.TAG else ()
        )

        combo.showPopup()
        assert popup.search_edit.text() == ""
        assert popup.list_view.model().rowCount() == count + 1
        selected_query = view.active_query
        popup.search_edit.setText("no such value")
        assert popup.empty_label.isVisible()
        assert popup.list_view.model().rowCount() == 0
        qtbot.keyClick(popup.search_edit, Qt.Key.Key_Return)
        assert popup.isVisible()
        qtbot.keyClick(popup.search_edit, Qt.Key.Key_Escape)
        assert not popup.isVisible()
        assert view.active_query == selected_query
    finally:
        combo.hidePopup()


def test_value_search_supports_keyboard_navigation(qtbot) -> None:
    widget = MediaViewWidgetController()
    qtbot.addWidget(widget)
    widget._tags = [f"Tag {index:02d}" for index in range(10)]
    widget.show()
    row = _add_filter(widget, FilterField.TAG, None)
    row.value_combo.showPopup()
    popup = row.value_combo._search_popup
    assert popup is not None
    try:
        popup.search_edit.setText("tag")
        qtbot.keyClick(popup.search_edit, Qt.Key.Key_Down)
        qtbot.keyClick(popup.list_view, Qt.Key.Key_Down)
        qtbot.keyClick(popup.list_view, Qt.Key.Key_Return)
        assert row.value == "Tag 01"
        assert not popup.isVisible()
    finally:
        row.value_combo.hidePopup()


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_selected_class_and_tag_outlines_follow_colors(
    tmp_path: Path, qapp, qtbot, theme
) -> None:
    previous_stylesheet = qapp.styleSheet()
    previous_palette = qapp.palette()
    try:
        qapp.setStyleSheet(qdarktheme.load_stylesheet(theme))
        qapp.setPalette(qdarktheme.load_palette(theme))
        project = Project.create(tmp_path / "project")
        classes = project.save_classes(
            [
                {"id": 1, "name": "dog", "color": "#c02040"},
                {"id": 2, "name": "cat", "color": "#208040"},
            ]
        )
        index = project.get_index()
        try:
            index._get_connection().executemany(
                "INSERT INTO tags(name, color) VALUES (?, ?)",
                [("night", "#4050c0"), ("plain", None)],
            )
        finally:
            index.close()
        state = ProjectState(current_project=project, classes=classes)
        widget = MediaViewWidgetController()
        qtbot.addWidget(widget)
        widget.set_project_state(state)
        widget.set_project(project)
        widget.resize(600, 600)
        widget.show()

        def assert_outline(combo, color):
            def matches():
                image = combo.grab().toImage()
                return (
                    image.pixelColor(image.width() // 2, 0).rgb() == QColor(color).rgb()
                )

            qtbot.waitUntil(matches)

        row = _add_filter(widget, FilterField.CLASS, 1)
        assert_outline(row.value_combo, "#c02040")
        row.value_combo.setCurrentIndex(row.value_combo.findData(2))
        assert_outline(row.value_combo, "#208040")
        state.classes = project.save_classes(
            [
                {"id": 1, "name": "dog", "color": "#c02040"},
                {"id": 2, "name": "cat", "color": "#8030c0"},
            ]
        )
        assert_outline(row.value_combo, "#8030c0")
        row.field_combo.setCurrentIndex(row.field_combo.findData(FilterField.TAG.value))
        assert row.value_combo.styleSheet() == ""
        row.value_combo.setCurrentIndex(row.value_combo.findData("night"))
        assert_outline(row.value_combo, "#4050c0")
        row.value_combo.setCurrentIndex(row.value_combo.findData("plain"))
        assert row.value_combo.styleSheet() == ""
        row.value_combo.setCurrentIndex(0)
        assert row.value_combo.styleSheet() == ""
    finally:
        qapp.setStyleSheet(previous_stylesheet)
        qapp.setPalette(previous_palette)


def test_class_filter_outline_uses_current_palette_for_uncolored_class(qtbot) -> None:
    widget = MediaViewWidgetController()
    qtbot.addWidget(widget)
    widget._classes = [{"id": 2, "name": "dog"}]
    row = _add_filter(widget, FilterField.CLASS, 2)
    first_style = row.value_combo.styleSheet()
    widget.set_color_palette("glasbey-warm")
    assert (
        normalize_class_color(None, 2, "glasbey-warm") in row.value_combo.styleSheet()
    )
    assert row.value_combo.styleSheet() != first_style


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_filter_action_colors_match_standard_buttons(qapp, qtbot, theme) -> None:
    previous_stylesheet = qapp.styleSheet()
    previous_palette = qapp.palette()
    try:
        qapp.setStyleSheet(qdarktheme.load_stylesheet(theme))
        qapp.setPalette(qdarktheme.load_palette(theme))
        widget = MediaViewWidgetController()
        qtbot.addWidget(widget)
        row = _add_filter(widget, FilterField.ANNOTATION, "bbox")
        reference = QPushButton("Other action", widget)
        reference.ensurePolished()
        expected = reference.palette().color(QPalette.ColorRole.ButtonText)
        for button in (
            widget.ui.addFilterButton,
            widget.ui.clearFiltersButton,
            row.remove_button,
        ):
            button.ensurePolished()
            assert button.palette().color(QPalette.ColorRole.ButtonText) == expected
            image = button.icon().pixmap(QSize(32, 32)).toImage()
            colors = [
                image.pixelColor(x, y)
                for y in range(image.height())
                for x in range(image.width())
                if image.pixelColor(x, y).alpha() > 200
            ]
            assert colors
            assert all(color.rgb() == expected.rgb() for color in colors)
        assert row.remove_button.icon().pixmap(QSize(32, 32)).toImage() == (
            widget.ui.clearFiltersButton.icon().pixmap(QSize(32, 32)).toImage()
        )
    finally:
        qapp.setStyleSheet(previous_stylesheet)
        qapp.setPalette(previous_palette)


def test_archived_class_is_removed_when_overridden_query_is_restored(
    tmp_path: Path, qtbot
) -> None:
    project = Project.create(tmp_path / "project")
    classes = project.save_classes([{"id": 1, "name": "dog"}])
    state = ProjectState(current_project=project, classes=classes)
    view = WorkspaceDatasetView(
        provider=ProjectWorkspaceDatasetProvider(project=project)
    )
    widget = MediaViewWidgetController()
    qtbot.addWidget(widget)
    widget.set_workspace_dataset_view(view)
    widget.set_project_state(state)
    widget.set_project(project)
    notices = []
    widget.filterNotice.connect(notices.append)
    _add_filter(widget, FilterField.CLASS, 1)
    widget.ui.addFilterButton.click()
    pending = widget._rows[-1]
    pending.field_combo.setCurrentIndex(
        pending.field_combo.findData(FilterField.TAG.value)
    )
    with view.override(active_query=DatasetQuery(split=SplitFilter.TRAIN)):
        state.classes = project.set_class_archived(1, True)
    assert view.active_query.class_ids == ()
    assert [(row.field, row.value) for row in widget._rows] == [(FilterField.TAG, None)]
    assert notices and "broaden" in notices[-1]
