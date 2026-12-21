from __future__ import annotations

import threading
from types import SimpleNamespace

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtGui import QUndoCommand, QUndoStack
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from visverity.services.working_tree_monitor import WorkingTreeMonitor
from visverity.ui.main_window.main_window_controller import MainWindowController

INTERVAL_MS = 20


def _monitor() -> tuple[WorkingTreeMonitor, list[int]]:
    QApplication.instance() or QApplication([])
    monitor = WorkingTreeMonitor(interval_ms=INTERVAL_MS)
    emitted: list[int] = []
    monitor.workingTreeChanged.connect(lambda: emitted.append(1))
    return monitor, emitted


def test_a_burst_of_notifications_emits_once(qtbot) -> None:
    monitor, emitted = _monitor()

    for _ in range(1000):
        monitor.notify()
    qtbot.waitUntil(lambda: len(emitted) >= 1, timeout=1000)
    QTest.qWait(INTERVAL_MS * 2)

    assert len(emitted) == 1


def test_separate_bursts_emit_separately(qtbot) -> None:
    monitor, emitted = _monitor()

    monitor.notify()
    qtbot.waitUntil(lambda: len(emitted) >= 1, timeout=1000)
    monitor.notify()
    qtbot.waitUntil(lambda: len(emitted) >= 2, timeout=1000)

    assert len(emitted) == 2


def test_steady_notifications_still_emit_periodically(qtbot) -> None:
    monitor, emitted = _monitor()

    timer = QTimer()
    timer.timeout.connect(monitor.notify)
    timer.start(5)
    try:
        qtbot.waitUntil(lambda: len(emitted) >= 2, timeout=1000)
    finally:
        timer.stop()

    assert len(emitted) >= 2


def test_notifications_from_worker_threads_collapse_to_one(qtbot) -> None:
    monitor, emitted = _monitor()

    threads = [
        threading.Thread(target=lambda: [monitor.notify() for _ in range(250)])
        for _ in range(4)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    qtbot.waitUntil(lambda: len(emitted) >= 1, timeout=1000)
    QTest.qWait(INTERVAL_MS * 2)

    assert len(emitted) == 1


def test_hold_suppresses_until_released_then_emits_once(qtbot) -> None:
    monitor, emitted = _monitor()

    monitor.hold()
    monitor.hold()
    for _ in range(100):
        monitor.notify()
    QTest.qWait(INTERVAL_MS * 3)
    assert emitted == []

    monitor.release()
    QTest.qWait(INTERVAL_MS * 3)
    assert emitted == []  # still one hold left

    monitor.release()
    qtbot.waitUntil(lambda: len(emitted) >= 1, timeout=1000)
    QTest.qWait(INTERVAL_MS * 2)
    assert len(emitted) == 1


def test_release_without_a_hold_and_without_changes_is_quiet() -> None:
    monitor, emitted = _monitor()

    monitor.release()
    monitor.hold()
    monitor.release()
    QTest.qWait(INTERVAL_MS * 3)

    assert emitted == []


def test_bulk_context_holds_for_its_duration(qtbot) -> None:
    monitor, emitted = _monitor()

    with monitor.bulk():
        monitor.notify()
        QTest.qWait(INTERVAL_MS * 3)
        assert emitted == []
    qtbot.waitUntil(lambda: len(emitted) >= 1, timeout=1000)
    QTest.qWait(INTERVAL_MS * 2)

    assert len(emitted) == 1


class _Wizard(QObject):
    importStarted = Signal()
    importCompleted = Signal(object)
    importFailed = Signal(str)


class _View(QObject):
    writeCompleted = Signal()


def _wired_main_window(monitor: WorkingTreeMonitor):
    from visverity.state.dataset_state import DatasetState

    undo_stack = QUndoStack()
    wizard = _Wizard()
    view = _View()
    dataset = DatasetState()
    fake = SimpleNamespace(
        _app_state=SimpleNamespace(workspace_dataset_view=view, dataset=dataset),
        _require_import_wizard=lambda: wizard,
        _end_import_hold=MainWindowController._end_import_hold,
    )
    services = SimpleNamespace(
        working_tree_monitor=monitor,
        undo_manager=SimpleNamespace(undo_stack=undo_stack),
    )
    MainWindowController._wire_working_tree_monitor(fake, services)
    return undo_stack, wizard, view, dataset


def test_undo_commands_and_dataset_writes_notify_the_monitor(qtbot) -> None:
    monitor, emitted = _monitor()
    undo_stack, _wizard, view, dataset = _wired_main_window(monitor)

    undo_stack.push(QUndoCommand("edit"))
    qtbot.waitUntil(lambda: len(emitted) >= 1, timeout=1000)
    view.writeCompleted.emit()
    qtbot.waitUntil(lambda: len(emitted) >= 2, timeout=1000)

    dataset.classes = [{"id": 1, "name": "Cat"}]
    qtbot.waitUntil(lambda: len(emitted) >= 3, timeout=1000)

    assert len(emitted) == 3


def test_an_import_produces_a_single_signal_however_many_writes_happen(qtbot) -> None:
    monitor, emitted = _monitor()
    undo_stack, wizard, view, _dataset = _wired_main_window(monitor)

    wizard.importStarted.emit()
    for _ in range(200):
        view.writeCompleted.emit()
        undo_stack.push(QUndoCommand("write"))
    QTest.qWait(INTERVAL_MS * 4)
    assert emitted == []

    wizard.importCompleted.emit({})
    qtbot.waitUntil(lambda: len(emitted) >= 1, timeout=1000)
    QTest.qWait(INTERVAL_MS * 2)

    assert len(emitted) == 1


def test_a_failed_import_also_releases_the_hold(qtbot) -> None:
    monitor, emitted = _monitor()
    _undo_stack, wizard, _view, _dataset = _wired_main_window(monitor)

    wizard.importStarted.emit()
    wizard.importFailed.emit("boom")
    qtbot.waitUntil(lambda: len(emitted) >= 1, timeout=1000)
    monitor.notify()
    qtbot.waitUntil(lambda: len(emitted) >= 2, timeout=1000)

    assert len(emitted) == 2
    assert monitor._holds == 0
