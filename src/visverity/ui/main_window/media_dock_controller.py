from __future__ import annotations

from typing import Any

from PySide6.QtCore import QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QPainter, QPalette, QPen
from PySide6.QtWidgets import QDockWidget, QHBoxLayout, QLabel, QTabBar, QTabWidget, QWidget

from visverity.oxen.oxen_controller import OxenController
from visverity.resources.icon_utils import load_themed_icon
from visverity.services.app_services import AppServices
from visverity.state.app_state import AppState
from visverity.ui.main_window.view_controllers.media_view_widget_controller import MediaViewWidgetController

FILES_TAB_INDEX = 0
OXEN_TAB_INDEX = 1
TAB_ICON_SIZE = 20
TAB_FONT_POINT_SIZE = 11


class _TabSpinner(QWidget):
    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setFixedSize(14, 14)
        self.setAccessibleName("Updating repository")
        self._angle = 0
        self._timer = QTimer(self)
        self._timer.setInterval(60)
        self._timer.timeout.connect(self._advance)
        policy = self.sizePolicy()
        policy.setRetainSizeWhenHidden(True)
        self.setSizePolicy(policy)
        self.hide()

    def set_busy(self, busy: bool) -> None:
        self.setVisible(busy)
        if busy:
            self._timer.start()
        else:
            self._timer.stop()

    def _advance(self) -> None:
        self._angle = (self._angle + 30) % 360
        self.update()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        pen = QPen(self.palette().color(QPalette.ColorRole.WindowText), 2)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        painter.drawArc(QRectF(2, 2, 10, 10), self._angle * 16, 250 * 16)


class MediaDockController(QDockWidget):
    """Context-switching media dock: toggles between Files and Oxen tabs."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._ui_wired = False
        self._services: AppServices | None = None
        self._app_state: AppState | None = None
        # In-memory scaffolding for per-tab UI state preservation across switches.
        self._tab_view_states: dict[int, dict[str, Any]] = {}
        self._current_tab_index: int | None = None

    def bind_and_wire(self, services: AppServices, app_state: AppState) -> None:
        self._services = services
        self._app_state = app_state
        self._wire_ui()
        self._oxen_controller.bind_and_wire(services=services, app_state=app_state)

    def _wire_ui(self) -> None:
        if self._ui_wired:
            return
        tab_widget = self.findChild(QTabWidget, "mediaTabWidget")
        if tab_widget is None:
            raise RuntimeError("mediaTabWidget not found in UI")
        self._tab_widget = tab_widget
        tab_widget.setTabsClosable(False)
        tab_widget.setMovable(False)

        media_view_widget_controller = self.findChild(MediaViewWidgetController, "mediaViewWidgetController")
        if media_view_widget_controller is None:
            raise RuntimeError("mediaViewWidgetController not found in UI")
        self._media_view_widget_controller = media_view_widget_controller

        oxen_controller = self.findChild(OxenController, "oxenController")
        if oxen_controller is None:
            raise RuntimeError("oxenController not found in UI")
        self._oxen_controller = oxen_controller

        self._apply_tab_icons(tab_widget.tabBar())
        self._oxen_controller.refreshBusyChanged.connect(self._oxen_spinner.set_busy)
        self._oxen_spinner.set_busy(self._oxen_controller.refresh_busy)

        tab_widget.currentChanged.connect(self._on_current_tab_changed)
        self._current_tab_index = tab_widget.currentIndex()
        self._ui_wired = True

    def _apply_tab_icons(self, tab_bar: QTabBar) -> None:
        # QTabWidget's built-in tab icon renders to the left of the text; use tab
        # buttons on the right side to place the icons after the text instead.
        font = tab_bar.font()
        font.setPointSize(TAB_FONT_POINT_SIZE)
        tab_bar.setFont(font)

        icon_paths = {
            FILES_TAB_INDEX: ":/icons/files.svg",
            OXEN_TAB_INDEX: ":/icons/git-branch.svg",
        }
        icon_color = tab_bar.palette().color(QPalette.ColorRole.WindowText)
        for index, icon_path in icon_paths.items():
            icon_label = QLabel(tab_bar)
            icon_label.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
            icon_label.setAutoFillBackground(False)
            icon_label.setPixmap(
                load_themed_icon(
                    icon_path,
                    icon_color,
                    QSize(TAB_ICON_SIZE, TAB_ICON_SIZE),
                ).pixmap(QSize(TAB_ICON_SIZE, TAB_ICON_SIZE))
            )
            if index == OXEN_TAB_INDEX:
                container = QWidget(tab_bar)
                container.setFixedSize(TAB_ICON_SIZE + 19, TAB_ICON_SIZE)
                layout = QHBoxLayout(container)
                layout.setContentsMargins(0, 0, 0, 0)
                layout.setSpacing(5)
                layout.addWidget(icon_label)
                self._oxen_spinner = _TabSpinner(container)
                layout.addWidget(self._oxen_spinner)
                tab_bar.setTabButton(index, QTabBar.ButtonPosition.RightSide, container)
            else:
                tab_bar.setTabButton(index, QTabBar.ButtonPosition.RightSide, icon_label)

    def _on_current_tab_changed(self, index: int) -> None:
        previous_index = self._current_tab_index
        if previous_index is not None and previous_index != index:
            self._tab_view_states[previous_index] = self._page_for_tab(previous_index).capture_view_state()

        page = self._page_for_tab(index)
        page.restore_view_state(self._tab_view_states.get(index, {}))
        self._current_tab_index = index

    def _page_for_tab(self, index: int) -> MediaViewWidgetController | OxenController:
        if index == OXEN_TAB_INDEX:
            return self._oxen_controller
        return self._media_view_widget_controller

    @property
    def media_list_view(self):
        self._wire_ui()
        return self._media_view_widget_controller.media_list_view

    @property
    def media_view_widget_controller(self) -> MediaViewWidgetController:
        self._wire_ui()
        return self._media_view_widget_controller

    @property
    def oxen_controller(self) -> OxenController:
        self._wire_ui()
        return self._oxen_controller

