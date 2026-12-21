from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QAbstractItemView

from visverity.dataset.project_workspace_dataset_provider import (
    ProjectWorkspaceDatasetProvider,
)
from visverity.dataset.workspace_dataset_view import WorkspaceDatasetView
from visverity.annotation.shared.class_colors import palette_colors
import visverity.ui.main_window.view_controllers.classes_tableview_controller as class_controller_module
from visverity.state.app_state import AppState
from visverity.ui.main_window.view_controllers.annotation_tableview_controller import (
    AnnotationTableViewController,
)
from visverity.ui.main_window.view_controllers.classes_tableview_controller import (
    ClassesTableViewController,
)
from visverity.ui.main_window.view_controllers.media_listview_controller import (
    MediaListViewController,
)


def _ensure_app() -> None:
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance()
    if app is None:
        QApplication([])


def test_media_listview_controller_sets_project_and_updates_selection_state() -> None:
    _ensure_app()

    class _FakeIndex:
        def __init__(self) -> None:
            self.closed = False

        def count_media(self, query) -> int:
            return 2

        def query_media(self, query, *, limit: int, offset: int):
            del query, limit, offset
            return [
                SimpleNamespace(
                    id=1,
                    rel_path="image-a.png",
                    width=None,
                    height=None,
                    is_linked=False,
                    is_deleted=False,
                    import_id=None,
                ),
                SimpleNamespace(
                    id=2,
                    rel_path="image-b.png",
                    width=None,
                    height=None,
                    is_linked=False,
                    is_deleted=False,
                    import_id=None,
                ),
            ]

        def get_annotation_states(self, media_ids: list[int]) -> dict[int, object]:
            del media_ids
            return {}

        def duplicate_filenames(self, filenames: list[str]) -> set[str]:
            return set()

        def close(self) -> None:
            self.closed = True

    class _FakeProject:
        def __init__(self) -> None:
            self.path = Path("/tmp")
            self._index = _FakeIndex()

        def get_index(self) -> _FakeIndex:
            return self._index

        def resolve_media_path(self, media, *, roots=None) -> Path:
            return self.path / media.rel_path

    class _SynchronousProjectProvider(ProjectWorkspaceDatasetProvider):
        pass

    project = _FakeProject()
    data_view = WorkspaceDatasetView(
        provider=_SynchronousProjectProvider(project=project)
    )
    state = AppState()
    controller = MediaListViewController(workspace_dataset_view=data_view)
    controller.selectedImageChanged.connect(
        lambda path: setattr(state.selection, "selected_image_path", path)
    )

    controller.set_project(project)

    assert controller._model.rowCount() == 2
    assert state.selection.selected_image_path == Path("/tmp/image-a.png")

    controller.clear()

    assert state.selection.selected_image_path is None


def test_class_tableview_controller_sets_rows_and_updates_callbacks(
    monkeypatch,
) -> None:
    _ensure_app()

    visibility_events: list[tuple[int, bool]] = []
    name_events: list[tuple[int, str]] = []
    color_events: list[tuple[int, str]] = []
    controller = ClassesTableViewController()
    controller.classVisibilityChanged.connect(
        lambda class_id, visible: visibility_events.append((class_id, visible))
    )
    controller.classNameChanged.connect(
        lambda class_id, name: name_events.append((class_id, name))
    )
    controller.classColorChanged.connect(
        lambda class_id, color_hex: color_events.append((class_id, color_hex))
    )

    controller.set_classes(
        [{"id": 1, "name": "Cat", "color": "#ff0000"}],
        {1: True},
        {1: "#00ff00"},
    )

    assert controller.select_class_id(1) is True
    assert controller.selected_class_id() == 1

    controller.class_table_model.item(0, 0).setCheckState(Qt.CheckState.Unchecked)
    controller.class_table_model.item(0, 2).setText("Updated Cat")

    initial_colors = []

    def choose_color(current, *args, **kwargs):
        initial_colors.append(current.name())
        return QColor("#123456")

    monkeypatch.setattr(
        class_controller_module.QColorDialog,
        "getColor",
        choose_color,
    )
    controller._on_index_double_clicked(controller._proxy_model.index(0, 3))

    assert visibility_events == [(1, False)]
    assert name_events == [(1, "Updated Cat")]
    assert color_events == [(1, "#123456")]
    assert initial_colors == ["#00ff00"]


def test_class_table_defaults_follow_palette_without_recoloring_rows(
    monkeypatch,
) -> None:
    _ensure_app()
    controller = ClassesTableViewController()
    controller.set_color_palette("glasbey-cool")
    controller.set_classes([{"id": 2, "name": "New"}], {}, {})
    item = controller.class_table_model.item(0, 3)
    assert (
        item.data(class_controller_module.CLASS_COLOR_ROLE)
        == palette_colors("glasbey-cool")[1]
    )
    controller.set_color_palette("glasbey-warm")
    assert (
        item.data(class_controller_module.CLASS_COLOR_ROLE)
        == palette_colors("glasbey-cool")[1]
    )
    original = item.data(class_controller_module.CLASS_COLOR_ROLE)
    monkeypatch.setattr(
        class_controller_module.QColorDialog, "getColor", lambda *args: QColor()
    )
    controller._on_index_double_clicked(controller._proxy_model.index(0, 3))
    assert item.data(class_controller_module.CLASS_COLOR_ROLE) == original


def test_archived_classes_are_hidden_and_not_assignable() -> None:
    _ensure_app()
    controller = ClassesTableViewController()
    controller.set_classes(
        [
            {"id": 1, "name": "Active"},
            {"id": 2, "name": "Archived", "is_archived": True},
        ],
        {},
        {},
    )

    assert controller.model().rowCount() == 1
    assert not controller.select_class_id(2)
    controller.set_show_archived(True)
    assert controller.model().rowCount() == 2
    assert controller.select_class_id(2)
    assert controller.selected_class_id() == 2
    assert controller.selected_assignable_class_id() is None
    assert controller.class_table_model.item(1, 2).text() == "Archived (archived)"
    assert not controller.class_table_model.item(1, 2).isEditable()
    controller.set_show_archived(False)
    assert controller.model().rowCount() == 1


def test_class_color_updates_preserve_rows_selection_and_visibility() -> None:
    _ensure_app()
    controller = ClassesTableViewController()
    controller.set_classes(
        [{"id": 1, "name": "First"}, {"id": 3, "name": "Third"}],
        {1: True, 3: False},
        {1: "#123456", 3: "#654321"},
    )
    controller.select_class_id(3)
    color_events = []
    controller.classColorChanged.connect(lambda *args: color_events.append(args))
    original_items = [controller.class_table_model.item(row, 3) for row in range(2)]

    controller.update_class_colors({1: "#FF0000", 3: "#00FF00"})

    assert controller.selected_class_id() == 3
    assert [
        controller.class_table_model.item(row, 3) for row in range(2)
    ] == original_items
    assert [
        item.data(class_controller_module.CLASS_COLOR_ROLE) for item in original_items
    ] == ["#FF0000", "#00FF00"]
    assert (
        controller.class_table_model.item(1, 0).checkState() == Qt.CheckState.Unchecked
    )
    assert color_events == []


def test_annotation_tableview_controller_updates_visibility_and_selection() -> None:
    _ensure_app()

    visibility_events: list[tuple[str, bool]] = []
    selection_events: list[list[str]] = []
    controller = AnnotationTableViewController()
    controller.annotation_table_model.annotationVisibilityChanged.connect(
        lambda annotation_key, visible: visibility_events.append(
            (annotation_key, visible)
        )
    )
    controller.selectedAnnotationsChanged.connect(selection_events.append)

    controller.annotation_table_model.set_rows(
        [
            ("id:1", True, "1", "Cat", "bbox", ""),
            ("id:2", False, "2", "Dog", "segmentation", ""),
        ]
    )

    controller.annotation_table_model.item(1, 0).setCheckState(Qt.CheckState.Checked)
    controller.apply_click_selection("id:2", Qt.KeyboardModifier.NoModifier)

    assert visibility_events == [("id:2", True)]
    assert controller.selected_annotation_keys() == ["id:2"]
    assert selection_events[-1] == ["id:2"]


def test_annotation_tableview_controller_scrolls_selected_row_to_top() -> None:
    _ensure_app()

    class _RecordingAnnotationTable(AnnotationTableViewController):
        def __init__(self) -> None:
            super().__init__()
            self.scroll_calls: list[tuple[object, QAbstractItemView.ScrollHint]] = []

        def scrollTo(
            self, index, hint=QAbstractItemView.ScrollHint.EnsureVisible
        ) -> None:  # type: ignore[override]
            self.scroll_calls.append((index, hint))

    table_view = _RecordingAnnotationTable()
    controller = table_view

    controller.annotation_table_model.set_rows(
        [
            ("id:1", True, "1", "Cat", "bbox", ""),
            ("id:2", True, "2", "Dog", "segmentation", ""),
        ]
    )

    controller.apply_click_selection("id:2", Qt.KeyboardModifier.NoModifier)

    assert len(table_view.scroll_calls) == 1
    scrolled_index, scroll_hint = table_view.scroll_calls[0]
    assert scroll_hint == QAbstractItemView.ScrollHint.PositionAtTop
    assert scrolled_index.isValid()
