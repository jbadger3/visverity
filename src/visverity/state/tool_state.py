"""Tool and editing preference state for Visverity."""

from __future__ import annotations

from PySide6.QtCore import QObject, Signal


class ToolState(QObject):
    """Reactive tool state with Qt signals for state changes."""

    currentToolModeChanged = Signal(str)
    brushSizeChanged = Signal(int)
    eraserSizeChanged = Signal(int)
    changed = Signal(str)

    def __init__(
        self,
        current_tool_mode: str = "pan_zoom",
        brush_size_px: int = 24,
        eraser_size_px: int = 24,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._current_tool_mode = str(current_tool_mode)
        self._brush_size_px = int(brush_size_px)
        self._eraser_size_px = int(eraser_size_px)
        

    @property
    def current_tool_mode(self) -> str:
        return self._current_tool_mode

    @current_tool_mode.setter
    def current_tool_mode(self, value: str) -> None:
        normalized = str(value)
        if normalized == self._current_tool_mode:
            return
        self._current_tool_mode = normalized
        self.currentToolModeChanged.emit(normalized)
        self.changed.emit("current_tool_mode")

    @property
    def brush_size_px(self) -> int:
        return self._brush_size_px

    @brush_size_px.setter
    def brush_size_px(self, value: int) -> None:
        normalized = int(value)
        if normalized == self._brush_size_px:
            return
        self._brush_size_px = normalized
        self.brushSizeChanged.emit(normalized)
        self.changed.emit("brush_size_px")

    @property
    def eraser_size_px(self) -> int:
        return self._eraser_size_px

    @eraser_size_px.setter
    def eraser_size_px(self, value: int) -> None:
        normalized = int(value)
        if normalized == self._eraser_size_px:
            return
        self._eraser_size_px = normalized
        self.eraserSizeChanged.emit(normalized)
        self.changed.emit("eraser_size_px")
