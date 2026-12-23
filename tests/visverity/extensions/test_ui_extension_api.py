from __future__ import annotations

from visverity.extensions.api import ui as api_module
from PySide6.QtWidgets import QMainWindow, QMenu


def test_qt_ui_extension_api_explicitly_inherits_protocol() -> None:
    assert api_module.UIExtensionAPI in api_module.QtUIExtensionAPI.__mro__


def test_add_top_level_menu_before_existing_menu(qapp) -> None:
    window = QMainWindow()
    oxen = window.menuBar().addMenu("Oxen")
    oxen.setObjectName("menuOxen")
    tools = window.menuBar().addMenu("Tools")
    tools.setObjectName("menuTools")
    api = api_module.QtUIExtensionAPI(window)

    api.add_menu(
        menu_object_name="menuInference",
        text="Inference",
        before_menu_object_name="menuTools",
    )

    assert [action.text() for action in window.menuBar().actions()] == [
        "Oxen",
        "Inference",
        "Tools",
    ]
    assert window.findChild(QMenu, "menuInference") is not None
    window.deleteLater()


class _FakeSignal:
    def __init__(self) -> None:
        self._callbacks: list[object] = []

    def connect(self, callback: object) -> None:
        self._callbacks.append(callback)

    def disconnect(self) -> None:
        self._callbacks = []

    def emit(self, checked: bool = False) -> None:
        for callback in list(self._callbacks):
            callback(checked)


class _FakeAction:
    def __init__(self, text: str, _parent: object = None) -> None:
        self._object_name = ""
        self._text = text
        self._enabled = True
        self._visible = True
        self.triggered = _FakeSignal()

    def setObjectName(self, name: str) -> None:
        self._object_name = name

    def objectName(self) -> str:
        return self._object_name

    def setEnabled(self, enabled: bool) -> None:
        self._enabled = bool(enabled)

    def setVisible(self, visible: bool) -> None:
        self._visible = bool(visible)

    def setText(self, text: str) -> None:
        self._text = str(text)

    def text(self) -> str:
        return self._text


class _FakeMenu:
    def __init__(self) -> None:
        self.actions: list[_FakeAction] = []

    def addAction(self, action: _FakeAction) -> None:
        self.actions.append(action)


class _FakeWindow:
    def __init__(self, menu: _FakeMenu, action: _FakeAction | None = None) -> None:
        self.menu = menu
        self.action = action

    def findChild(self, widget_type: object, object_name: str):
        if widget_type is _FakeMenu and object_name == "menuTools":
            return self.menu
        if widget_type is _FakeAction:
            if self.action is not None and object_name == self.action.objectName():
                return self.action
            for existing in self.menu.actions:
                if object_name == existing.objectName():
                    return existing
        return None


def test_add_menu_action_registers_new_action(monkeypatch) -> None:
    monkeypatch.setattr(api_module, "QAction", _FakeAction)
    monkeypatch.setattr(api_module, "QMenu", _FakeMenu)

    menu = _FakeMenu()
    window = _FakeWindow(menu)
    api = api_module.QtUIExtensionAPI(window)
    calls: list[str] = []

    api.add_menu_action(
        menu_object_name="menuTools",
        action_object_name="actionCustomFeature",
        text="Custom Feature",
        on_triggered=lambda: calls.append("triggered"),
        enabled=False,
    )

    assert len(menu.actions) == 1
    action = menu.actions[0]
    assert action.objectName() == "actionCustomFeature"
    assert action.text() == "Custom Feature"
    action.triggered.emit()
    assert calls == ["triggered"]


def test_override_menu_action_rebinds_existing_action(monkeypatch) -> None:
    monkeypatch.setattr(api_module, "QAction", _FakeAction)
    monkeypatch.setattr(api_module, "QMenu", _FakeMenu)

    menu = _FakeMenu()
    action = _FakeAction("Run Custom Tool")
    action.setObjectName("actionCustomTool")
    previous_calls: list[str] = []
    action.triggered.connect(lambda _checked=False: previous_calls.append("old"))
    window = _FakeWindow(menu, action=action)
    api = api_module.QtUIExtensionAPI(window)
    new_calls: list[str] = []

    api.override_menu_action(
        action_object_name="actionCustomTool",
        on_triggered=lambda: new_calls.append("new"),
        text="Run Custom Tool",
        enabled=True,
        visible=True,
    )

    action.triggered.emit()
    assert previous_calls == []
    assert new_calls == ["new"]
    assert action.text() == "Run Custom Tool"
