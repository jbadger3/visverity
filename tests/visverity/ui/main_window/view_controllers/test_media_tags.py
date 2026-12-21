from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QContextMenuEvent
from PySide6.QtWidgets import QDialog, QMenu, QMessageBox

from visverity.dataset.domain import DatasetQuery
from visverity.dataset.empty_workspace_dataset_provider import (
    EmptyWorkspaceDatasetProvider,
)
from visverity.dataset.project_workspace_dataset_provider import (
    ProjectWorkspaceDatasetProvider,
)
from visverity.dataset.workspace_dataset_view import WorkspaceDatasetView
from visverity.projects.project import Project, ProjectAccessMode
from visverity.projects.project_index import ProjectIndex
from visverity.services.undo.undo_manager import UndoManager
from visverity.state.project_state import ProjectState
from visverity.ui.main_window.view_controllers import media_listview_controller
from visverity.ui.main_window.view_controllers.media_listview_controller import (
    MEDIA_ID_ROLE,
)
from visverity.ui.main_window.view_controllers import media_tags
from visverity.ui.main_window.view_controllers.media_filter_row import FilterField
from visverity.ui.main_window.view_controllers.media_view_widget_controller import (
    MediaViewWidgetController,
)


@pytest.fixture
def tagging(tmp_path: Path, qtbot):
    project = Project.create(tmp_path / "project")
    index = project.get_index()
    try:
        first = index.upsert_media(rel_path="media/first.png")
        second = index.upsert_media(rel_path="media/second.png")
    finally:
        index.close()
    view = WorkspaceDatasetView(
        provider=ProjectWorkspaceDatasetProvider(project=project)
    )
    manager = UndoManager()
    widget = MediaViewWidgetController()
    qtbot.addWidget(widget)
    widget.set_workspace_dataset_view(view)
    widget.set_undo_manager(manager)
    widget.set_project(project)
    qtbot.waitUntil(lambda: widget.ui.tagsButton.isEnabled())
    yield project, view, widget, manager, first, second
    widget.clear()
    qtbot.waitUntil(lambda: not widget.media_list_view._runtime_jobs.active_jobs())
    manager.clear()


def _assigned(project: Project, media_id: int) -> frozenset[int]:
    index = project.get_index()
    try:
        return index.media_tag_ids(media_id)
    finally:
        index.close()


def test_search_create_and_auto_save_tags_with_undo(
    tagging, qtbot, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, view, widget, manager, first, second = tagging
    index = project.get_index()
    try:
        night = index.create_tag("Night", "#123456")
        rain = index.create_tag("Rain")
    finally:
        index.close()
    widget.ui.tagsButton.click()
    popup = widget.tags_controller.popup
    assert popup.isVisible()
    assert popup.title_label.text() == "Tags for first.png"
    assert manager.count() == 0
    popup.tag_list.item(0).setCheckState(Qt.CheckState.Checked)
    assert _assigned(project, first) == frozenset({night})
    assert popup.isVisible()
    popup.search_edit.setText("RAIN")
    assert popup.tag_list.item(0).isHidden()
    assert not popup.tag_list.item(1).isHidden()
    assert not popup.create_button.isVisible()
    popup.tag_list.item(1).setCheckState(Qt.CheckState.Checked)
    assert _assigned(project, first) == frozenset({night, rain})
    popup.search_edit.setText("New [tag]")
    assert popup.empty_label.isVisible()
    colors_requested = []

    def choose_color(*_args):
        colors_requested.append(True)
        return QColor("#abcdef")

    monkeypatch.setattr(media_tags.QColorDialog, "getColor", choose_color)
    popup.create_button.click()
    assert colors_requested == [True]
    assert popup.isVisible()
    index = project.get_index()
    try:
        assert (
            next(
                tag.color for tag in index.list_tag_records() if tag.name == "New [tag]"
            )
            == "#abcdef"
        )
    finally:
        index.close()
    assert len(popup.checked_ids()) == 3
    qtbot.waitUntil(lambda: widget.ui.tagsButton.text() == "Tags (3)")
    assigned = _assigned(project, first)
    assert {night, rain} < assigned
    assert _assigned(project, second) == frozenset()
    assert manager.count() == 5

    view.update_active_query(tags=("Night",))
    qtbot.waitUntil(lambda: widget.ui.mediaCountLabel.text() == "Files: 1 of 2")
    for _ in range(5):
        manager.undo()
    qtbot.waitUntil(lambda: widget.ui.mediaCountLabel.text() == "Files: 0 of 2")
    assert _assigned(project, first) == frozenset()
    assert not widget.ui.tagsButton.isEnabled()
    for _ in range(5):
        manager.redo()
    qtbot.waitUntil(lambda: widget.ui.mediaCountLabel.text() == "Files: 1 of 2")
    assert _assigned(project, first) == assigned


@pytest.mark.parametrize(
    ("key", "color"),
    [(Qt.Key.Key_Return, "#123456"), (Qt.Key.Key_Enter, None)],
)
def test_enter_creates_missing_tag_and_prompts_for_color(
    tagging, qtbot, monkeypatch: pytest.MonkeyPatch, key, color
) -> None:
    project, _view, widget, manager, first, _second = tagging
    widget.ui.tagsButton.click()
    popup = widget.tags_controller.popup
    requested = []

    def choose_color(*_args):
        index = project.get_index()
        try:
            assert [tag.name for tag in index.list_tag_records()] == ["Night"]
        finally:
            index.close()
        requested.append(True)
        return QColor(color) if color else QColor()

    monkeypatch.setattr(media_tags.QColorDialog, "getColor", choose_color)
    popup.search_edit.setText("  Night  ")
    qtbot.keyClick(popup.search_edit, key)
    assert requested == [True]
    assert popup.isVisible()
    assert popup.search_edit.hasFocus()
    index = project.get_index()
    try:
        tags = index.list_tag_records()
        assert len(tags) == 1
        assert tags[0].name == "Night"
        assert tags[0].color == color
        assert popup.checked_ids() == frozenset({tags[0].id})
    finally:
        index.close()
    assigned = frozenset({tags[0].id})
    assert _assigned(project, first) == assigned
    assert manager.count() == (3 if color else 2)

    for text in ("nIgHt", "  ", ""):
        popup.search_edit.setText(text)
        qtbot.keyClick(popup.search_edit, key)
    assert requested == [True]
    assert popup.isVisible()
    assert _assigned(project, first) == assigned


def test_context_menu_targets_clicked_file_and_escape_keeps_saved_assignments(
    tagging, qtbot, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, _view, widget, manager, first, second = tagging
    listing = widget.media_list_view
    widget.show()
    qtbot.waitExposed(widget)
    position = listing.visualRect(listing.model().index(1, 0)).center()

    def menu_factory(parent):
        menu = QMenu(parent)
        monkeypatch.setattr(menu, "exec", lambda _point: menu.actions()[-1])
        return menu

    monkeypatch.setattr(media_listview_controller, "QMenu", menu_factory)
    listing.contextMenuEvent(
        QContextMenuEvent(
            QContextMenuEvent.Reason.Mouse, position, listing.mapToGlobal(position)
        )
    )
    popup = widget.tags_controller.popup
    assert popup.media_id == second
    assert popup.title_label.text() == "Tags for second.png"
    popup.search_edit.setText("Created")
    monkeypatch.setattr(media_tags.QColorDialog, "getColor", lambda *_args: QColor())
    popup.create_button.click()
    assert popup.checked_ids()
    qtbot.keyClick(popup, Qt.Key.Key_Escape)
    assert not popup.isVisible()
    assert _assigned(project, first) == frozenset()
    assert _assigned(project, second) == popup.checked_ids()
    assert widget.ui.tagsButton.text() == "Tags (0)"
    assert manager.count() == 2
    manager.undo()
    assert _assigned(project, second) == frozenset()


def test_manage_rename_color_delete_and_undo_preserve_filter_and_search(
    tagging, qtbot, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, view, widget, manager, first, _second = tagging
    index = project.get_index()
    try:
        tag_id = index.create_tag("Nocturnal")
        index.set_media_tags(first, frozenset({tag_id}))
    finally:
        index.close()
    widget._load_tags()
    view.update_active_query(tags=("Nocturnal",))
    qtbot.waitUntil(lambda: widget.ui.tagsButton.isEnabled())
    monkeypatch.setattr(
        media_tags.QColorDialog, "getColor", lambda *_args: QColor("#abcdef")
    )

    def edit(dialog):
        dialog.name_edit.setText("Stormy")
        dialog.color_button.click()
        dialog.save_button.click()
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(media_tags.ManageTagsDialog, "exec", edit)
    widget.tags_controller._manage()
    qtbot.waitUntil(lambda: widget.ui.mediaCountLabel.text() == "Files: 1 of 2")
    assert view.active_query.tags == ("Stormy",)
    row = next(row for row in widget._rows if row.field is FilterField.TAG)
    assert row.value == "Stormy"
    assert "#abcdef" in row.value_combo.styleSheet()
    index = project.get_index()
    try:
        assert [
            media.id for media in index.query_media(DatasetQuery(search_text="Stormy"))
        ] == [first]
        assert index.query_media(DatasetQuery(search_text="Nocturnal")) == []
    finally:
        index.close()
    widget.ui.tagsButton.click()
    popup = widget.tags_controller.popup
    assert popup.tag_list.item(0).text() == "Stormy"
    manager.undo()
    assert view.active_query.tags == ("Nocturnal",)
    assert popup.isVisible()
    assert popup.tag_list.item(0).text() == "Nocturnal"
    manager.redo()
    assert view.active_query.tags == ("Stormy",)
    assert popup.tag_list.item(0).text() == "Stormy"
    notices = []
    widget.filterNotice.connect(notices.append)
    monkeypatch.setattr(
        media_tags.QMessageBox,
        "question",
        lambda *_args: QMessageBox.StandardButton.Yes,
    )
    widget.tags_controller._delete_definition(tag_id)
    qtbot.waitUntil(lambda: widget.ui.mediaCountLabel.text() == "Files: 2 of 2")
    assert view.active_query.tags == ()
    assert notices and "deleted" in notices[-1]
    assert _assigned(project, first) == frozenset()
    manager.undo()
    assert _assigned(project, first) == frozenset({tag_id})
    index = project.get_index()
    try:
        assert index.get_tag(tag_id).name == "Stormy"
        assert [
            media.id for media in index.query_media(DatasetQuery(search_text="Stormy"))
        ] == [first]
    finally:
        index.close()


@pytest.mark.parametrize(
    ("name", "color", "error"),
    [
        ("", None, "name is required"),
        (" \t ", None, "name is required"),
        (" rAiN ", None, "already exists"),
        ("Night", "red", "#RRGGBB"),
    ],
)
def test_invalid_tag_edit_preserves_undo_and_redo_history(
    tagging, monkeypatch: pytest.MonkeyPatch, name, color, error
) -> None:
    project, _view, widget, manager, first, _second = tagging
    index = project.get_index()
    try:
        night = index.create_tag("Night", "#123456")
        index.create_tag("Rain")
        original = index.get_tag(night)
    finally:
        index.close()
    widget.tags_controller._apply(first, frozenset({night}))
    manager.undo()
    warnings = []
    monkeypatch.setattr(
        media_tags.QMessageBox,
        "warning",
        lambda _parent, _title, text: warnings.append(text),
    )
    widget.tags_controller._save_definition(night, name, color)
    assert warnings and error in warnings[-1]
    assert manager.can_redo()
    manager.redo()
    assert _assigned(project, first) == frozenset({night})
    manager.undo()
    assert _assigned(project, first) == frozenset()
    index = project.get_index()
    try:
        assert index.get_tag(night) == original
    finally:
        index.close()


@pytest.mark.parametrize("color", [None, "#abcdef"])
def test_delete_recreate_tag_round_trips_through_undo_and_redo(
    tagging, monkeypatch: pytest.MonkeyPatch, color
) -> None:
    project, _view, widget, manager, first, second = tagging
    index = project.get_index()
    try:
        original_id = index.create_tag("Night", "#123456")
        index.set_media_tags(first, frozenset({original_id}))
        index.set_media_tags(second, frozenset({original_id}))
        original = index.get_tag(original_id)
    finally:
        index.close()
    monkeypatch.setattr(
        media_tags.QMessageBox,
        "question",
        lambda *_args: QMessageBox.StandardButton.Yes,
    )
    monkeypatch.setattr(
        media_tags.QColorDialog,
        "getColor",
        lambda *_args: QColor(color) if color else QColor(),
    )
    widget.tags_controller._delete_definition(original_id)
    widget.ui.tagsButton.click()
    popup = widget.tags_controller.popup
    popup.search_edit.setText("Night")
    popup.create_button.click()
    index = project.get_index()
    try:
        recreated = index.list_tag_records()[0]
        assert recreated.name == "Night"
        assert recreated.color == color
    finally:
        index.close()
    assert _assigned(project, first) == frozenset({recreated.id})
    assert _assigned(project, second) == frozenset()

    manager.undo()  # Assignment.
    if color:
        manager.undo()  # Color.
    manager.undo()  # Creation.
    index = project.get_index()
    try:
        assert index.list_tag_records() == []
    finally:
        index.close()
    manager.undo()  # Original deletion.
    index = project.get_index()
    try:
        assert index.list_tag_records() == [original]
        assert index.media_tag_ids(first) == frozenset({original_id})
        assert index.media_tag_ids(second) == frozenset({original_id})
    finally:
        index.close()

    while manager.can_redo():
        manager.redo()
    index = project.get_index()
    try:
        assert index.list_tag_records() == [recreated]
        assert index.media_tag_ids(first) == frozenset({recreated.id})
        assert index.media_tag_ids(second) == frozenset()
    finally:
        index.close()


@pytest.mark.parametrize("name", ["  ", " nIgHt "])
def test_invalid_tag_creation_preserves_existing_history(
    tagging, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    project, _view, widget, manager, first, _second = tagging
    index = project.get_index()
    try:
        night = index.create_tag("Night")
    finally:
        index.close()
    widget.tags_controller._apply(first, frozenset({night}))
    manager.undo()
    warnings = []
    monkeypatch.setattr(
        media_tags.QMessageBox,
        "warning",
        lambda _parent, _title, text: warnings.append(text),
    )
    monkeypatch.setattr(media_tags.QColorDialog, "getColor", lambda *_args: QColor())
    widget.tags_controller._create(name)
    assert warnings
    assert manager.can_redo()
    manager.redo()
    assert _assigned(project, first) == frozenset({night})
    index = project.get_index()
    try:
        assert [tag.name for tag in index.list_tag_records()] == ["Night"]
    finally:
        index.close()


def test_tag_edits_blocked_for_read_only_operations_and_custom_views(
    tagging, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, view, widget, _manager, first, _second = tagging
    state = ProjectState(current_project=project)
    widget.set_project_state(state)
    state.operation_active = True
    assert not widget.ui.tagsButton.isEnabled()
    state.operation_active = False
    assert widget.ui.tagsButton.isEnabled()
    widget.ui.tagsButton.click()
    project.set_access_mode(ProjectAccessMode.HISTORICAL_READ_ONLY)
    widget.tags_controller.refresh_editability()
    assert not widget.ui.tagsButton.isEnabled()
    assert not widget.tags_controller.popup.isVisible()
    warnings = []
    monkeypatch.setattr(
        media_tags.QMessageBox,
        "warning",
        lambda _parent, _title, text: warnings.append(text),
    )
    widget.tags_controller._apply(first, frozenset())
    assert warnings and "unavailable" in warnings[0]
    assert _assigned(project, first) == frozenset()
    project.set_access_mode(ProjectAccessMode.EDITABLE)
    view.set_provider(EmptyWorkspaceDatasetProvider())
    assert not widget.ui.tagsButton.isEnabled()
    view.set_suspended(True)
    assert not widget.ui.tagsButton.isEnabled()


def test_tagging_a_later_file_preserves_selection_when_slice_is_unchanged(
    tagging,
) -> None:
    project, _view, widget, manager, _first, second = tagging
    index = project.get_index()
    try:
        index.create_tag("Night")
    finally:
        index.close()
    listing = widget.media_list_view
    listing.setCurrentIndex(listing.model().index(1, 0))
    widget.ui.tagsButton.click()
    popup = widget.tags_controller.popup
    popup.tag_list.item(0).setCheckState(Qt.CheckState.Checked)
    assert popup.isVisible()
    assert listing.currentIndex().data(MEDIA_ID_ROLE) == second
    assert widget.ui.tagsButton.text() == "Tags (1)"
    assert widget.ui.mediaCountLabel.text() == "Files: 2 of 2"
    manager.undo()
    assert popup.isVisible()
    assert popup.tag_list.item(0).checkState() == Qt.CheckState.Unchecked
    assert listing.currentIndex().data(MEDIA_ID_ROLE) == second
    assert _assigned(project, second) == frozenset()
    manager.redo()
    assert popup.tag_list.item(0).checkState() == Qt.CheckState.Checked
    popup.tag_list.item(0).setCheckState(Qt.CheckState.Unchecked)
    assert _assigned(project, second) == frozenset()
    listing.setCurrentIndex(listing.model().index(0, 0))
    assert not popup.isVisible()


def test_auto_save_keeps_popup_open_until_file_leaves_tag_filter(
    tagging, qtbot
) -> None:
    project, view, widget, manager, first, _second = tagging
    index = project.get_index()
    try:
        night = index.create_tag("Night")
        rain = index.create_tag("Rain")
        index.set_media_tags(first, frozenset({night}))
    finally:
        index.close()
    widget._load_tags()
    view.update_active_query(tags=("Night",))
    qtbot.waitUntil(lambda: widget.ui.mediaCountLabel.text() == "Files: 1 of 2")
    widget.ui.tagsButton.click()
    popup = widget.tags_controller.popup
    assert manager.count() == 0
    popup.tag_list.item(1).setCheckState(Qt.CheckState.Checked)
    qtbot.waitUntil(lambda: widget.ui.mediaCountLabel.text() == "Files: 1 of 2")
    assert popup.isVisible()
    assert _assigned(project, first) == frozenset({night, rain})
    popup.tag_list.item(0).setCheckState(Qt.CheckState.Unchecked)
    qtbot.waitUntil(lambda: widget.ui.mediaCountLabel.text() == "Files: 0 of 2")
    assert not popup.isVisible()
    assert _assigned(project, first) == frozenset({rain})
    manager.undo()
    qtbot.waitUntil(lambda: widget.ui.mediaCountLabel.text() == "Files: 1 of 2")
    assert _assigned(project, first) == frozenset({night, rain})


@pytest.mark.parametrize("filtered", [False, True])
def test_assignment_edits_and_undo_do_not_reload_tag_definitions(
    tagging, qtbot, monkeypatch: pytest.MonkeyPatch, filtered: bool
) -> None:
    project, view, widget, manager, first, _second = tagging
    index = project.get_index()
    try:
        night = index.create_tag("Night")
        rain = index.create_tag("Rain")
        index.set_media_tags(first, frozenset({night}))
    finally:
        index.close()
    widget._load_tags()
    if filtered:
        view.update_active_query(tags=("Night",))
        qtbot.waitUntil(lambda: widget.ui.mediaCountLabel.text() == "Files: 1 of 2")
    widget.ui.tagsButton.click()
    popup = widget.tags_controller.popup
    catalog_reads = []
    original = ProjectIndex.list_tag_records

    def list_tags(self):
        catalog_reads.append(True)
        return original(self)

    monkeypatch.setattr(ProjectIndex, "list_tag_records", list_tags)
    popup.tag_list.item(1).setCheckState(Qt.CheckState.Checked)
    expected_count = "Files: 1 of 2" if filtered else "Files: 2 of 2"
    qtbot.waitUntil(lambda: widget.ui.mediaCountLabel.text() == expected_count)
    assert _assigned(project, first) == frozenset({night, rain})
    manager.undo()
    qtbot.waitUntil(lambda: widget.ui.mediaCountLabel.text() == expected_count)
    assert _assigned(project, first) == frozenset({night})
    assert popup.isVisible()
    assert popup.tag_list.item(1).checkState() == Qt.CheckState.Unchecked
    assert catalog_reads == []


def test_assignment_outside_media_id_scope_does_not_reload_current_view(
    tagging, qtbot, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, view, widget, manager, first, second = tagging
    index = project.get_index()
    try:
        night = index.create_tag("Night")
        index.set_media_tags(first, frozenset({night}))
    finally:
        index.close()
    widget._load_tags()
    view.update_active_query(media_ids=(first,), tags=("Night",))
    qtbot.waitUntil(lambda: widget.ui.mediaCountLabel.text() == "Files: 1 of 2")
    widget.ui.tagsButton.click()
    popup = widget.tags_controller.popup
    refreshes = []
    original = widget.media_list_view.refresh

    def refresh():
        refreshes.append(True)
        original()

    monkeypatch.setattr(widget.media_list_view, "refresh", refresh)
    widget.tags_controller._apply(second, frozenset({night}))
    assert _assigned(project, second) == frozenset({night})
    manager.undo()
    assert _assigned(project, second) == frozenset()
    assert popup.isVisible()
    assert popup.media_id == first
    assert popup.checked_ids() == frozenset({night})
    assert widget.ui.tagsButton.text() == "Tags (1)"
    assert refreshes == []


def test_auto_save_failure_is_reported_and_reopening_restores_saved_state(
    tagging, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, _view, widget, manager, first, _second = tagging
    index = project.get_index()
    try:
        index.create_tag("Night")
    finally:
        index.close()
    warnings = []
    monkeypatch.setattr(
        media_tags.QMessageBox,
        "warning",
        lambda _parent, _title, text: warnings.append(text),
    )

    def fail_save(*_args):
        raise sqlite3.OperationalError("Tag save failed")

    monkeypatch.setattr(ProjectIndex, "set_media_tags", fail_save)
    widget.ui.tagsButton.click()
    popup = widget.tags_controller.popup
    popup.tag_list.item(0).setCheckState(Qt.CheckState.Checked)
    assert warnings and "Tag save failed" in warnings[0]
    assert _assigned(project, first) == frozenset()
    assert manager.count() == 0
    assert not popup.isVisible()
    widget.ui.tagsButton.click()
    assert popup.tag_list.item(0).checkState() == Qt.CheckState.Unchecked
