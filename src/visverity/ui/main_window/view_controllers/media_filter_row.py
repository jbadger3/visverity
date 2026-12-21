from __future__ import annotations

from enum import Enum

from PySide6.QtCore import (
    QAbstractItemModel,
    QEvent,
    QModelIndex,
    QObject,
    QPoint,
    QRect,
    QSignalBlocker,
    QSize,
    QSortFilterProxyModel,
    Qt,
    Signal,
)
from PySide6.QtGui import QHideEvent, QIcon, QKeyEvent, QPaintEvent, QPalette
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLayout,
    QLayoutItem,
    QLineEdit,
    QListView,
    QSizePolicy,
    QStyle,
    QStyleOptionComboBox,
    QStyleOptionGroupBox,
    QStylePainter,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from visverity.resources.icon_utils import load_themed_icon


class FilterGroupBox(QGroupBox):
    """Group box with an icon beside its native border title."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._icon = QIcon()

    def setIcon(self, icon: QIcon) -> None:
        """Set the icon drawn before the group title."""
        self._icon = icon
        self.updateGeometry()
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:
        if self._icon.isNull():
            super().paintEvent(event)
            return
        option = QStyleOptionGroupBox()
        self.initStyleOption(option)
        icon_size = 18
        space_width = max(1, option.fontMetrics.horizontalAdvance(" "))
        padding = " " * ((icon_size + 4 + space_width - 1) // space_width)
        option.text = padding + option.text
        painter = QStylePainter(self)
        painter.drawComplexControl(QStyle.ComplexControl.CC_GroupBox, option)
        title_rect = self.style().subControlRect(
            QStyle.ComplexControl.CC_GroupBox,
            option,
            QStyle.SubControl.SC_GroupBoxLabel,
            self,
        )
        icon_rect = QRect(0, 0, icon_size, icon_size)
        icon_rect.moveCenter(title_rect.center())
        icon_rect.moveLeft(title_rect.left())
        self._icon.paint(painter, icon_rect)


class FilterField(str, Enum):
    ANNOTATION = "annotation"
    SPLIT = "split"
    CLASS = "class"
    TAG = "tag"
    MEDIA = "media"


_FIELD_LABELS = {
    FilterField.ANNOTATION: "Annotation type",
    FilterField.SPLIT: "Dataset split",
    FilterField.CLASS: "Class",
    FilterField.TAG: "Tag",
    FilterField.MEDIA: "Media state",
}

FilterValue = str | int
FilterOptions = dict[FilterField, list[tuple[str, FilterValue]]]
FilterColors = dict[tuple[FilterField, FilterValue], str]


class _FilterCombo(QComboBox):
    opening = Signal()

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.currentTextChanged.connect(self.updateGeometry)

    def sizeHint(self) -> QSize:
        option = QStyleOptionComboBox()
        self.initStyleOption(option)
        metrics = self.fontMetrics()
        return self.style().sizeFromContents(
            QStyle.ContentsType.CT_ComboBox,
            option,
            QSize(metrics.horizontalAdvance(self.currentText()) + 2, metrics.height()),
            self,
        )

    def minimumSizeHint(self) -> QSize:
        return QSize(40, self.sizeHint().height())

    def showPopup(self) -> None:
        self.opening.emit()
        self._show_standard_popup()

    def _popup_width(self) -> int:
        view = self.view()
        width = max(
            self.width(),
            view.sizeHintForColumn(0)
            + 2 * view.frameWidth()
            + view.verticalScrollBar().sizeHint().width(),
        )
        screen = self.screen()
        if screen is not None:
            width = min(width, screen.availableGeometry().width())
        return width

    def _show_standard_popup(self) -> None:
        self.view().setMinimumWidth(self._popup_width())
        super().showPopup()


class _FilterValuePopup(QFrame):
    selected = Signal(int)
    closed = Signal()

    def __init__(self, model: QAbstractItemModel, parent: QWidget) -> None:
        super().__init__(parent, Qt.WindowType.Popup)
        self.setFrameShape(QFrame.Shape.StyledPanel)
        self._proxy = QSortFilterProxyModel(self)
        self._proxy.setSourceModel(model)
        self._proxy.setFilterCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(4)
        self.search_edit = QLineEdit(self)
        self.search_edit.setPlaceholderText("Search values...")
        self.search_edit.setAccessibleName("Search filter values")
        self.search_edit.setClearButtonEnabled(True)
        layout.addWidget(self.search_edit)
        self.list_view = QListView(self)
        self.list_view.setAccessibleName("Matching filter values")
        self.list_view.setModel(self._proxy)
        self.list_view.setUniformItemSizes(True)
        self.list_view.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        layout.addWidget(self.list_view, 1)
        self.empty_label = QLabel("No matching values", self)
        self.empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.empty_label, 1)
        self.search_edit.textChanged.connect(self._filter_values)
        self.list_view.clicked.connect(self._select)
        self.search_edit.installEventFilter(self)
        self.list_view.installEventFilter(self)

    def prepare(self, current_index: int, choice_width: int) -> QSize:
        self.search_edit.clear()
        self._filter_values("")
        source = self._proxy.sourceModel()
        if source is not None:
            current = self._proxy.mapFromSource(source.index(current_index, 0))
            self.list_view.setCurrentIndex(current)
            self.list_view.scrollTo(current)
        row_height = self.list_view.sizeHintForRow(0)
        return QSize(
            max(self.search_edit.sizeHint().width(), choice_width)
            + 12
            + 2 * self.frameWidth(),
            self.search_edit.sizeHint().height()
            + 8 * row_height
            + 2 * self.list_view.frameWidth()
            + 16,
        )

    def _filter_values(self, text: str) -> None:
        self._proxy.setFilterFixedString(text)
        has_values = self._proxy.rowCount() > 0
        self.empty_label.setVisible(not has_values)
        self.list_view.setVisible(has_values)
        self.list_view.setCurrentIndex(self._proxy.index(0, 0))

    def _select(self, index: QModelIndex) -> None:
        if index.isValid():
            self.selected.emit(self._proxy.mapToSource(index).row())
            self.hide()

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if isinstance(event, QKeyEvent) and event.type() == QEvent.Type.KeyPress:
            if event.key() == Qt.Key.Key_Escape:
                self.hide()
                return True
            if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self._select(self.list_view.currentIndex())
                return True
            if watched is self.search_edit and event.key() in (
                Qt.Key.Key_Down,
                Qt.Key.Key_Up,
            ):
                self.list_view.setFocus()
                return True
        return super().eventFilter(watched, event)

    def hideEvent(self, event: QHideEvent) -> None:
        super().hideEvent(event)
        self.closed.emit()


class _FilterValueCombo(_FilterCombo):
    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self._search_popup: _FilterValuePopup | None = None

    def showPopup(self) -> None:
        self.opening.emit()
        if self.count() - 1 < 10:
            self._show_standard_popup()
            return
        if self._search_popup is None:
            self._search_popup = _FilterValuePopup(self.model(), self)
            self._search_popup.selected.connect(self._select_value)
            self._search_popup.closed.connect(self.hidePopup)
        popup = self._search_popup
        size = popup.prepare(self.currentIndex(), self._popup_width())
        screen = self.screen()
        if screen is None:
            raise RuntimeError("Cannot display filter choices without a screen")
        bounds = screen.availableGeometry()
        size = size.boundedTo(bounds.size())
        below = self.mapToGlobal(QPoint(0, self.height()))
        top = below.y()
        if top + size.height() > bounds.bottom() + 1:
            top = self.mapToGlobal(QPoint(0, 0)).y() - size.height()
        popup.setGeometry(
            max(bounds.left(), min(below.x(), bounds.right() - size.width() + 1)),
            max(bounds.top(), min(top, bounds.bottom() - size.height() + 1)),
            size.width(),
            size.height(),
        )
        popup.show()
        popup.list_view.scrollTo(popup.list_view.currentIndex())
        popup.search_edit.setFocus(Qt.FocusReason.PopupFocusReason)

    def hidePopup(self) -> None:
        if self._search_popup is not None:
            self._search_popup.hide()
        super().hidePopup()

    def _select_value(self, index: int) -> None:
        self.setCurrentIndex(index)
        self.activated.emit(index)
        self.textActivated.emit(self.itemText(index))


class _FilterFlowLayout(QLayout):
    """Keep label/dropdown pairs together and wrap at their preferred widths."""

    def __init__(self) -> None:
        super().__init__()
        self._items: list[QLayoutItem] = []
        self.setContentsMargins(0, 0, 0, 0)
        self.setSpacing(4)

    def addItem(self, item: QLayoutItem) -> None:
        self._items.append(item)

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, index: int) -> QLayoutItem | None:
        return self._items[index] if 0 <= index < len(self._items) else None

    def takeAt(self, index: int) -> QLayoutItem | None:
        return self._items.pop(index) if 0 <= index < len(self._items) else None

    def expandingDirections(self) -> Qt.Orientation:
        return Qt.Orientation(0)

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        return self._arrange(QRect(0, 0, width, 0), apply=False)

    def sizeHint(self) -> QSize:
        return QSize(
            sum(item.sizeHint().width() for item in self._items)
            + self.spacing() * max(0, len(self._items) - 1),
            max((item.sizeHint().height() for item in self._items), default=0),
        )

    def minimumSize(self) -> QSize:
        size = QSize()
        for item in self._items:
            size = size.expandedTo(item.minimumSize())
        return size

    def setGeometry(self, rect: QRect) -> None:
        super().setGeometry(rect)
        self._arrange(rect, apply=True)

    def _arrange(self, rect: QRect, *, apply: bool) -> int:
        x, y, line_height = 0, 0, 0
        for item in self._items:
            size = item.sizeHint()
            width = min(size.width(), rect.width())
            if x and x + width > rect.width():
                x = 0
                y += line_height + self.spacing()
                line_height = 0
            if apply:
                item.setGeometry(
                    QRect(rect.x() + x, rect.y() + y, width, size.height())
                )
            x += width + self.spacing()
            line_height = max(line_height, size.height())
        return y + line_height


class MediaFilterRow(QWidget):
    """One editable field/value criterion in the media filter builder."""

    changed = Signal()
    removeRequested = Signal()
    valuesOpening = Signal()

    def __init__(self, options: FilterOptions, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._options = options
        self._value_colors: FilterColors = {}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        self.and_label = QLabel("AND", self)
        self.and_label.hide()
        layout.addWidget(self.and_label)
        flow = _FilterFlowLayout()
        layout.addLayout(flow)
        field_group = QWidget(self)
        field_layout = QHBoxLayout(field_group)
        field_layout.setContentsMargins(0, 0, 0, 0)
        field_layout.setSpacing(4)
        field_layout.addWidget(QLabel("Where", field_group))
        self.field_combo = _FilterCombo(field_group)
        self.field_combo.setAccessibleName("Filter field")
        self.field_combo.addItem("Select field...", None)
        for field, label in _FIELD_LABELS.items():
            self.field_combo.addItem(label, field.value)
        field_layout.addWidget(self.field_combo)
        flow.addWidget(field_group)
        value_group = QWidget(self)
        value_layout = QHBoxLayout(value_group)
        value_layout.setContentsMargins(0, 0, 0, 0)
        value_layout.setSpacing(4)
        value_layout.addWidget(QLabel("=", value_group))
        self.value_combo = _FilterValueCombo(value_group)
        self.value_combo.setAccessibleName("Filter value")
        value_layout.addWidget(self.value_combo)
        self.remove_button = QToolButton(value_group)
        self.remove_button.setIcon(
            load_themed_icon(
                ":/icons/x.svg",
                QApplication.palette().color(QPalette.ColorRole.ButtonText),
            )
        )
        self.remove_button.setIconSize(QSize(18, 18))
        self.remove_button.setAutoRaise(True)
        self.remove_button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.remove_button.setStyleSheet(
            "QToolButton:enabled { color: palette(button-text); }"
        )
        self.remove_button.setFixedWidth(24)
        self.remove_button.setAccessibleName("Remove filter")
        self.remove_button.setToolTip("Remove filter")
        value_layout.addWidget(self.remove_button)
        flow.addWidget(value_group)
        self.field_combo.currentIndexChanged.connect(self._field_changed)
        self.value_combo.currentIndexChanged.connect(self.changed)
        self.value_combo.currentTextChanged.connect(self._update_tooltips)
        self.value_combo.opening.connect(self.valuesOpening)
        self.remove_button.clicked.connect(self.removeRequested)
        self._populate_values(None)

    def _update_tooltips(self) -> None:
        self._update_value_outline()
        self.field_combo.updateGeometry()
        self.value_combo.updateGeometry()
        self.field_combo.setToolTip(self.field_combo.currentText())
        self.value_combo.setToolTip(
            self.value_combo.currentText()
            if self.value is not None
            else "Select a value to apply this filter."
        )

    @property
    def field(self) -> FilterField | None:
        value = self.field_combo.currentData()
        return FilterField(value) if value is not None else None

    @property
    def value(self) -> FilterValue | None:
        return self.value_combo.currentData()

    def set_criterion(
        self, field: FilterField | None, value: FilterValue | None
    ) -> None:
        with QSignalBlocker(self.field_combo):
            self.field_combo.setCurrentIndex(
                self.field_combo.findData(field.value if field is not None else None)
            )
        self._populate_values(value)

    def set_options(self, options: FilterOptions) -> None:
        value = self.value
        self._options = options
        self._populate_values(value)

    def _field_changed(self) -> None:
        self._populate_values(None)
        self.changed.emit()

    def _populate_values(self, value: FilterValue | None) -> None:
        field = self.field
        with QSignalBlocker(self.value_combo):
            self.value_combo.clear()
            self.value_combo.addItem("Select value...", None)
            for label, item in (
                self._options.get(field, []) if field is not None else []
            ):
                self.value_combo.addItem(label, item)
            if value is not None and self.value_combo.findData(value) < 0:
                self.value_combo.addItem("Unavailable", value)
            self.value_combo.setCurrentIndex(self.value_combo.findData(value))
            self.value_combo.setEnabled(field is not None)
        self._update_tooltips()

    def set_value_colors(self, colors: FilterColors) -> None:
        """Set the outlines associated with class and tag values."""
        self._value_colors = colors
        self._update_value_outline()

    def _update_value_outline(self) -> None:
        field, value = self.field, self.value
        color = (
            self._value_colors.get((field, value))
            if field is not None and value is not None
            else None
        )
        stylesheet = (
            f"QComboBox:enabled {{ border: 1px solid {color}; }}" if color else ""
        )
        if self.value_combo.styleSheet() != stylesheet:
            self.value_combo.setStyleSheet(stylesheet)
