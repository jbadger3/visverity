from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QListView, QMainWindow, QTableView, QWidget, QAbstractItemView

import visverity.ui.main_window.view_controllers.category_tableview_controller as category_controller_module
import visverity.ui.main_window.view_controllers.view_controllers_wiring as wiring_module
from visverity.state.selection_state import SelectionState
from visverity.ui.main_window.view_controllers.annotation_tableview_controller import AnnotationTableViewController
from visverity.ui.main_window.view_controllers.category_tableview_controller import CategoryTableViewController
from visverity.ui.main_window.view_controllers.media_listview_controller import MediaListViewController
from visverity.ui.main_window.view_controllers.modality_tableview_controller import ModalityTableViewController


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

        def list_assets(self, limit: int, offset: int):
            del limit, offset
            return [
                SimpleNamespace(id=1, rel_path=None, source_path="/tmp/image-a.png"),
                SimpleNamespace(id=2, rel_path=None, source_path="/tmp/image-b.png"),
            ]

        def close(self) -> None:
            self.closed = True

    class _FakeProject:
        def __init__(self) -> None:
            self.path = Path("/tmp/project")
            self._index = _FakeIndex()

        def get_index(self) -> _FakeIndex:
            return self._index

    list_view = QListView()
    selection_state = SelectionState()
    controller = MediaListViewController(list_view, selection_state=selection_state)

    controller.set_project(_FakeProject())

    assert controller._model.rowCount() == 2
    assert selection_state.selected_image_path == Path("/tmp/image-a.png")

    controller.clear()

    assert selection_state.selected_image_path is None


def test_category_tableview_controller_sets_rows_and_updates_callbacks(monkeypatch) -> None:
    _ensure_app()

    table_view = QTableView()
    visibility_events: list[tuple[int, bool]] = []
    name_events: list[tuple[int, str]] = []
    color_events: list[tuple[int, str]] = []
    controller = CategoryTableViewController(
        table_view,
        on_visibility_changed=lambda category_id, visible: visibility_events.append((category_id, visible)),
        on_name_changed=lambda category_id, name: name_events.append((category_id, name)),
        on_color_changed=lambda category_id, color_hex: color_events.append((category_id, color_hex)),
    )

    controller.set_categories(
        [{"id": 1, "name": "Cat", "color": "#ff0000"}],
        {1: True},
        {1: "#00ff00"},
    )

    assert controller.select_category_id(1) is True
    assert controller.selected_category_id() == 1

    controller._model.item(0, 0).setCheckState(Qt.CheckState.Unchecked)
    controller._model.item(0, 2).setText("Updated Cat")

    monkeypatch.setattr(
        category_controller_module.QColorDialog,
        "getColor",
        lambda *_args, **_kwargs: QColor("#123456"),
    )
    controller._on_index_double_clicked(controller._proxy_model.index(0, 3))

    assert visibility_events == [(1, False)]
    assert name_events == [(1, "Updated Cat")]
    assert color_events == [(1, "#123456")]


def test_modality_tableview_controller_updates_visibility_callbacks() -> None:
    _ensure_app()

    table_view = QTableView()
    events: list[tuple[str, bool]] = []
    controller = ModalityTableViewController(
        table_view,
        on_visibility_changed=lambda modality, visible: events.append((modality, visible)),
    )

    controller.set_modalities(["Segmentation (mask)"], {"Segmentation (mask)": False})

    assert controller._model.rowCount() == 1

    controller._model.item(0, 0).setCheckState(Qt.CheckState.Checked)

    assert events == [("Segmentation (mask)", True)]


def test_annotation_tableview_controller_updates_visibility_and_selection() -> None:
    _ensure_app()

    table_view = QTableView()
    visibility_events: list[tuple[str, bool]] = []
    selection_events: list[str | None] = []
    controller = AnnotationTableViewController(
        table_view,
        on_visibility_changed=lambda annotation_key, visible: visibility_events.append((annotation_key, visible)),
        on_selection_changed=selection_events.append,
    )

    controller.set_rows(
        [
            ("id:1", True, "1", "Cat", "bbox"),
            ("id:2", False, "2", "Dog", "segmentation"),
        ]
    )

    controller._model.item(1, 0).setCheckState(Qt.CheckState.Checked)
    controller.apply_click_selection("id:2", Qt.KeyboardModifier.NoModifier)

    assert visibility_events == [("id:2", True)]
    assert controller.selected_annotation_keys() == ["id:2"]
    assert selection_events[-1] == "id:2"


def test_annotation_tableview_controller_scrolls_selected_row_to_top() -> None:
    _ensure_app()

    class _RecordingTableView(QTableView):
        def __init__(self) -> None:
            super().__init__()
            self.scroll_calls: list[tuple[object, QAbstractItemView.ScrollHint]] = []

        def scrollTo(self, index, hint=QAbstractItemView.ScrollHint.EnsureVisible) -> None:  # type: ignore[override]
            self.scroll_calls.append((index, hint))

    table_view = _RecordingTableView()
    controller = AnnotationTableViewController(table_view)

    controller.set_rows(
        [
            ("id:1", True, "1", "Cat", "bbox"),
            ("id:2", True, "2", "Dog", "segmentation"),
        ]
    )

    controller.apply_click_selection("id:2", Qt.KeyboardModifier.NoModifier)

    assert len(table_view.scroll_calls) == 1
    scrolled_index, scroll_hint = table_view.scroll_calls[0]
    assert scroll_hint == QAbstractItemView.ScrollHint.PositionAtTop
    assert scrolled_index.isValid()


def test_list_wiring_creates_controllers_from_window() -> None:
    _ensure_app()

    window = QMainWindow()
    container = QWidget(window)
    window.setCentralWidget(container)

    images = QListView(container)
    images.setObjectName("mediaListView")
    categories = QTableView(container)
    categories.setObjectName("categoriesTableView")
    annotations = QTableView(container)
    annotations.setObjectName("annotationsTableView")
    selection_state = SelectionState()

    assert isinstance(
        wiring_module.create_media_listview_controller(window, selection_state),
        MediaListViewController,
    )
    assert isinstance(
        wiring_module.create_categories_tableview_controller(window, lambda *_args: None, lambda *_args: None, lambda *_args: None),
        CategoryTableViewController,
    )
    assert isinstance(
        wiring_module.create_annotations_tableview_controller(window, lambda *_args: None, lambda *_args: None),
        AnnotationTableViewController,
    )
