from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QAbstractItemView

from visverity.dataset.project_workspace_dataset_provider import ProjectWorkspaceDatasetProvider
from visverity.dataset.workspace_dataset_view import WorkspaceDatasetView
import visverity.ui.main_window.view_controllers.category_tableview_controller as category_controller_module
from visverity.state.app_state import app_state
from visverity.ui.main_window.view_controllers.annotation_tableview_controller import AnnotationTableViewController
from visverity.ui.main_window.view_controllers.category_tableview_controller import CategoryTableViewController
from visverity.ui.main_window.view_controllers.media_listview_controller import MediaListViewController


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

        def list_assets(self, *, status=None, limit: int, offset: int):
            del status, limit, offset
            return [
                SimpleNamespace(id=1, rel_path=None, source_path="/tmp/image-a.png", width=None, height=None),
                SimpleNamespace(id=2, rel_path=None, source_path="/tmp/image-b.png", width=None, height=None),
            ]

        def get_annotation_states(self, asset_ids: list[int]) -> dict[int, object]:
            del asset_ids
            return {}

        def close(self) -> None:
            self.closed = True

    class _FakeProject:
        def __init__(self) -> None:
            self.path = Path("/tmp/project")
            self._index = _FakeIndex()

        def get_index(self) -> _FakeIndex:
            return self._index

    project = _FakeProject()
    data_view = WorkspaceDatasetView(provider=ProjectWorkspaceDatasetProvider(project=project))
    app_state.selection.selected_image_path = None
    controller = MediaListViewController(workspace_dataset_view=data_view)
    controller.selectedImageChanged.connect(
        lambda path: setattr(app_state.selection, "selected_image_path", path)
    )

    controller.set_project(project)

    assert controller._model.rowCount() == 2
    assert app_state.selection.selected_image_path == Path("/tmp/image-a.png")

    controller.clear()

    assert app_state.selection.selected_image_path is None


def test_category_tableview_controller_sets_rows_and_updates_callbacks(monkeypatch) -> None:
    _ensure_app()

    visibility_events: list[tuple[int, bool]] = []
    name_events: list[tuple[int, str]] = []
    color_events: list[tuple[int, str]] = []
    controller = CategoryTableViewController()
    controller.categoryVisibilityChanged.connect(
        lambda category_id, visible: visibility_events.append((category_id, visible))
    )
    controller.categoryNameChanged.connect(
        lambda category_id, name: name_events.append((category_id, name))
    )
    controller.categoryColorChanged.connect(
        lambda category_id, color_hex: color_events.append((category_id, color_hex))
    )

    controller.set_categories(
        [{"id": 1, "name": "Cat", "color": "#ff0000"}],
        {1: True},
        {1: "#00ff00"},
    )

    assert controller.select_category_id(1) is True
    assert controller.selected_category_id() == 1

    controller.category_table_model.item(0, 0).setCheckState(Qt.CheckState.Unchecked)
    controller.category_table_model.item(0, 2).setText("Updated Cat")

    monkeypatch.setattr(
        category_controller_module.QColorDialog,
        "getColor",
        lambda *_args, **_kwargs: QColor("#123456"),
    )
    controller._on_index_double_clicked(controller._proxy_model.index(0, 3))

    assert visibility_events == [(1, False)]
    assert name_events == [(1, "Updated Cat")]
    assert color_events == [(1, "#123456")]


def test_annotation_tableview_controller_updates_visibility_and_selection() -> None:
    _ensure_app()

    visibility_events: list[tuple[str, bool]] = []
    selection_events: list[str | None] = []
    controller = AnnotationTableViewController()
    controller.annotation_table_model.annotationVisibilityChanged.connect(
        lambda annotation_key, visible: visibility_events.append((annotation_key, visible))
    )
    controller.selectedAnnotationChanged.connect(selection_events.append)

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
    assert selection_events[-1] == "id:2"


def test_annotation_tableview_controller_scrolls_selected_row_to_top() -> None:
    _ensure_app()

    class _RecordingAnnotationTable(AnnotationTableViewController):
        def __init__(self) -> None:
            super().__init__()
            self.scroll_calls: list[tuple[object, QAbstractItemView.ScrollHint]] = []

        def scrollTo(self, index, hint=QAbstractItemView.ScrollHint.EnsureVisible) -> None:  # type: ignore[override]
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




