from __future__ import annotations

import threading
from types import SimpleNamespace

from PySide6.QtCore import QObject, Signal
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


def test_a_burst_of_notifications_emits_once() -> None:
    monitor, emitted = _monitor()

    for _ in range(1000):
        monitor.notify()
    QTest.qWait(INTERVAL_MS * 4)

    assert len(emitted) == 1


def test_separate_bursts_emit_separately() -> None:
    monitor, emitted = _monitor()

    monitor.notify()
    QTest.qWait(INTERVAL_MS * 4)
    monitor.notify()
    QTest.qWait(INTERVAL_MS * 4)

    assert len(emitted) == 2


def test_steady_notifications_still_emit_periodically() -> None:
    monitor, emitted = _monitor()

    for _ in range(30):
        monitor.notify()
        QTest.qWait(5)
    QTest.qWait(INTERVAL_MS * 2)

    assert len(emitted) >= 2


def test_notifications_from_worker_threads_collapse_to_one() -> None:
    monitor, emitted = _monitor()

    threads = [
        threading.Thread(target=lambda: [monitor.notify() for _ in range(250)])
        for _ in range(4)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    QTest.qWait(INTERVAL_MS * 4)

    assert len(emitted) == 1


def test_hold_suppresses_until_released_then_emits_once() -> None:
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
    QTest.qWait(INTERVAL_MS * 3)
    assert len(emitted) == 1


def test_release_without_a_hold_and_without_changes_is_quiet() -> None:
    monitor, emitted = _monitor()

    monitor.release()
    monitor.hold()
    monitor.release()
    QTest.qWait(INTERVAL_MS * 3)

    assert emitted == []


def test_bulk_context_holds_for_its_duration() -> None:
    monitor, emitted = _monitor()

    with monitor.bulk():
        monitor.notify()
        QTest.qWait(INTERVAL_MS * 3)
        assert emitted == []
    QTest.qWait(INTERVAL_MS * 3)

    assert len(emitted) == 1


class _Wizard(QObject):
    importStarted = Signal()
    importCompleted = Signal(object)
    importFailed = Signal(str)


class _View(QObject):
    writeCompleted = Signal()


def _wired_main_window(monitor: WorkingTreeMonitor):
    undo_stack = QUndoStack()
    wizard = _Wizard()
    view = _View()
    fake = SimpleNamespace(
        _app_state=SimpleNamespace(workspace_dataset_view=view),
        _require_import_wizard=lambda: wizard,
        _end_import_hold=MainWindowController._end_import_hold,
    )
    services = SimpleNamespace(
        working_tree_monitor=monitor,
        undo_manager=SimpleNamespace(undo_stack=undo_stack),
    )
    MainWindowController._wire_working_tree_monitor(fake, services)
    return undo_stack, wizard, view


def test_undo_commands_and_dataset_writes_notify_the_monitor() -> None:
    monitor, emitted = _monitor()
    undo_stack, _wizard, view = _wired_main_window(monitor)

    undo_stack.push(QUndoCommand("edit"))
    QTest.qWait(INTERVAL_MS * 4)
    view.writeCompleted.emit()
    QTest.qWait(INTERVAL_MS * 4)

    assert len(emitted) == 2


def test_an_import_produces_a_single_signal_however_many_writes_happen() -> None:
    monitor, emitted = _monitor()
    undo_stack, wizard, view = _wired_main_window(monitor)

    wizard.importStarted.emit()
    for _ in range(200):
        view.writeCompleted.emit()
        undo_stack.push(QUndoCommand("write"))
    QTest.qWait(INTERVAL_MS * 4)
    assert emitted == []

    wizard.importCompleted.emit({})
    QTest.qWait(INTERVAL_MS * 4)

    assert len(emitted) == 1


def test_a_failed_import_also_releases_the_hold() -> None:
    monitor, emitted = _monitor()
    _undo_stack, wizard, _view = _wired_main_window(monitor)

    wizard.importStarted.emit()
    wizard.importFailed.emit("boom")
    QTest.qWait(INTERVAL_MS * 4)
    monitor.notify()
    QTest.qWait(INTERVAL_MS * 4)

    assert len(emitted) >= 1
    assert monitor._holds == 0
