from __future__ import annotations
import logging

from enum import Enum
from functools import partial
from math import ceil
from threading import Lock
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Callable
from uuid import uuid4

from PySide6.QtCore import (
    QElapsedTimer,
    QEvent,
    QMutex,
    QMutexLocker,
    QObject,
    QRunnable,
    QThreadPool,
    Qt,
    QTimer,
    QWaitCondition,
    Signal,
    Slot,
)
from PySide6.QtGui import QPalette, QTextOption
from PySide6.QtWidgets import QMainWindow
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QTextEdit,
    QToolButton,
    QVBoxLayout,
)

if TYPE_CHECKING:
    from visverity.sam.sam_controller import SamController

_logger = logging.getLogger(__name__)


@dataclass(slots=True)
class AnnotationCacheRuntime:
    """Runtime state for annotation cache work that should not live on QMainWindow."""

    bridge: QObject | None = None
    request_id: int = 0
    bridge_connected: bool = False
    cache_job_id: str | None = None


@dataclass(slots=True)
class ProgressDialogConfig:
    """User-facing progress dialog configuration for queued jobs."""

    window: QMainWindow
    title: str
    preparing_message: str
    canceling_message: str
    show_output_panel: bool = False
    output_toggle_text: str = "Show details"
    output_hide_text: str = "Hide details"
    cancelable: bool = True


class _RuntimeJobProgressDialog(QDialog):
    """Lightweight progress dialog with optional collapsible output panel."""

    canceled = Signal()

    def __init__(self, config: ProgressDialogConfig, parent: QMainWindow) -> None:
        super().__init__(parent)
        self.setWindowTitle(config.title)
        self.setWindowModality(Qt.WindowModality.WindowModal)
        available_width = self.screen().availableGeometry().width() - 48
        self.setMinimumWidth(min(500, available_width))
        self.setMaximumWidth(min(720, available_width))
        self._cancelable = config.cancelable
        self._active = True
        self._close_requested = False
        if not self._cancelable:
            self.setWindowFlag(Qt.WindowType.WindowCloseButtonHint, False)
            parent.installEventFilter(self)

        self._cancel_button_text = "Cancel"
        self._output_toggle_text = config.output_toggle_text
        self._output_hide_text = config.output_hide_text

        root_layout = QVBoxLayout(self)
        root_layout.setContentsMargins(16, 16, 16, 16)
        root_layout.setSpacing(10)

        self._label = QTextEdit(self)
        self._label.setReadOnly(True)
        self._label.setAcceptRichText(False)
        self._label.setFrameShape(QFrame.Shape.NoFrame)
        self._label.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._label.setWordWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        self._label.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._label.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self._label.document().setDocumentMargin(0)
        palette = self._label.palette()
        palette.setColor(
            QPalette.ColorRole.Base, palette.color(QPalette.ColorRole.Window)
        )
        self._label.setPalette(palette)
        self._label.setPlainText(config.preparing_message)
        root_layout.addWidget(self._label)

        self._progress_bar = QProgressBar(self)
        self._progress_bar.setRange(0, 0)
        self._progress_bar.setValue(0)
        root_layout.addWidget(self._progress_bar)

        footer_layout = QHBoxLayout()
        self._elapsed_label = QLabel("Elapsed: 00:00", self)
        self._elapsed_label.setSizePolicy(
            QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed
        )
        footer_layout.addWidget(self._elapsed_label)
        footer_layout.addStretch(1)
        root_layout.addLayout(footer_layout)
        self._elapsed_clock = QElapsedTimer()
        self._elapsed_clock.start()
        self._elapsed_timer = QTimer(self)
        self._elapsed_timer.setInterval(1000)
        self._elapsed_timer.timeout.connect(self._update_elapsed)
        self._elapsed_timer.start()

        self._toggle_button: QToolButton | None = None
        self._output_panel: QPlainTextEdit | None = None
        if config.show_output_panel:
            self._toggle_button = QToolButton(self)
            self._toggle_button.setCheckable(True)
            self._toggle_button.setText(self._output_toggle_text)
            self._toggle_button.toggled.connect(self._on_toggle_output)
            footer_layout.addWidget(self._toggle_button)

            self._output_panel = QPlainTextEdit(self)
            self._output_panel.setReadOnly(True)
            self._output_panel.setMaximumBlockCount(2000)
            self._output_panel.setVisible(False)
            self._output_panel.setMinimumHeight(180)
            root_layout.addWidget(self._output_panel, 1)

        button_layout = QHBoxLayout()
        button_layout.addStretch(1)
        self._cancel_button = QPushButton(self._cancel_button_text, self)
        self._cancel_button.clicked.connect(self.canceled.emit)
        self._cancel_button.setVisible(self._cancelable)
        button_layout.addWidget(self._cancel_button)
        if self._cancelable:
            root_layout.addLayout(button_layout)

    def reject(self) -> None:
        if self._cancelable or not self._active:
            super().reject()

    def closeEvent(self, event) -> None:
        if self._active and not self._cancelable:
            event.ignore()
            return
        super().closeEvent(event)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if (
            watched is self.parent()
            and event.type() == QEvent.Type.Close
            and self._active
            and not self._cancelable
        ):
            self._close_requested = True
            event.ignore()
            return True
        return super().eventFilter(watched, event)

    def complete(self, *, succeeded: bool) -> None:
        self._active = False
        self._elapsed_timer.stop()
        parent = self.parent()
        if parent is not None:
            parent.removeEventFilter(self)
        self.close()
        if self._close_requested and succeeded and isinstance(parent, QMainWindow):
            QTimer.singleShot(0, parent.close)

    def _on_toggle_output(self, checked: bool) -> None:
        output_panel = self._output_panel
        toggle_button = self._toggle_button
        if output_panel is None or toggle_button is None:
            return
        output_panel.setVisible(checked)
        toggle_button.setText(
            self._output_hide_text if checked else self._output_toggle_text
        )
        self.adjustSize()

    def setRange(self, minimum: int, maximum: int) -> None:
        self._progress_bar.setRange(minimum, maximum)

    def setValue(self, value: int) -> None:
        self._progress_bar.setValue(value)

    def maximum(self) -> int:
        return self._progress_bar.maximum()

    def setLabelText(self, text: str) -> None:
        previous_height = self._label.minimumHeight()
        self._label.setPlainText(text)
        self._fit_status_text()
        if self._label.minimumHeight() != previous_height:
            self.adjustSize()

    def _update_elapsed(self) -> None:
        seconds = self._elapsed_clock.elapsed() // 1000
        hours, remainder = divmod(seconds, 3600)
        minutes, seconds = divmod(remainder, 60)
        duration = f"{minutes:02d}:{seconds:02d}"
        if hours:
            duration = f"{hours:02d}:{duration}"
        self._elapsed_label.setText(f"Elapsed: {duration}")

    def _fit_status_text(self) -> None:
        layout = self.layout()
        if layout is None:
            return
        margins = layout.contentsMargins()
        horizontal_padding = self._label.width() - self._label.viewport().width()
        vertical_padding = self._label.height() - self._label.viewport().height()
        width = max(
            1, self.width() - margins.left() - margins.right() - horizontal_padding
        )
        document = self._label.document()
        document.setTextWidth(width)
        text_height = max(
            ceil(document.size().height()), 3 * self._label.fontMetrics().lineSpacing()
        )
        self._label.setFixedHeight(text_height + vertical_padding)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._fit_status_text()

    def setCancelButtonText(self, text: str) -> None:
        self._cancel_button_text = text
        self._cancel_button.setText(text)

    def append_output_line(self, stream: str, line: str) -> None:
        output_panel = self._output_panel
        if output_panel is None:
            return

        cleaned_line = str(line).rstrip("\n")
        if not cleaned_line:
            return
        stream_prefix = (
            "stderr" if str(stream).strip().lower() == "stderr" else "stdout"
        )
        output_panel.appendPlainText(f"[{stream_prefix}] {cleaned_line}")


class JobState(Enum):
    """Represents runtime lifecycle for queued jobs."""

    PENDING = "pending"
    RUNNING = "running"
    PAUSED = "paused"
    CANCELLING = "cancelling"
    FINISHED = "finished"
    FAILED = "failed"


@dataclass(slots=True)
class JobDescriptor:
    """Mutable runtime metadata for a submitted background job."""

    job_id: str
    category: str
    worker: BaseWorker
    progress_callback: Callable[..., Any] | None = None
    output_callback: Callable[..., Any] | None = None
    finished_callback: Callable[..., Any] | None = None
    failed_callback: Callable[..., Any] | None = None
    local_drained_callback: Callable[..., Any] | None = None
    state: JobState = JobState.PENDING
    progress_value: int = 0
    progress_total: int = 0
    progress_message: str = ""
    result_payload: dict[str, Any] | None = None
    failure_message: str | None = None
    execution_returned: bool = True


class BaseWorker(QObject):
    """Shared worker protocol with explicit cancellation/pause hooks."""

    progress = Signal(int, int, str)
    output = Signal(str, str)
    finished = Signal(dict)
    failed = Signal(str)

    def __init__(
        self,
        *,
        cancelable: bool = True,
        task: Callable[[Callable[[int, int, str], None]], dict] | None = None,
    ) -> None:
        super().__init__()
        self._task = task
        self.log_fields: dict[str, str] = {}
        self.cancelable = cancelable
        self._is_cancelled = False
        self._is_paused = False
        self._pause_mutex = QMutex()
        self._pause_condition = QWaitCondition()

    @Slot()
    def run(self) -> None:
        if self._task is None:
            raise NotImplementedError
        self.finished.emit(self._task(self.progress.emit))

    @Slot()
    def request_cancel(self) -> None:
        if not self.cancelable:
            return
        self._is_cancelled = True
        self._pause_condition.wakeAll()

    @Slot()
    def request_pause(self) -> None:
        if not self.cancelable:
            return
        locker = QMutexLocker(self._pause_mutex)
        try:
            self._is_paused = True
        finally:
            del locker

    @Slot()
    def request_resume(self) -> None:
        locker = QMutexLocker(self._pause_mutex)
        try:
            self._is_paused = False
            self._pause_condition.wakeAll()
        finally:
            del locker

    def check_interruption_points(self) -> None:
        if self._is_cancelled:
            raise InterruptedError("Job canceled by user.")

        locker = QMutexLocker(self._pause_mutex)
        try:
            while self._is_paused:
                self._pause_condition.wait(self._pause_mutex)
                if self._is_cancelled:
                    raise InterruptedError("Job canceled by user.")
        finally:
            del locker


class SignalWorker(BaseWorker):
    """A job whose run method starts work completed later through Qt signals."""

    runs_on_gui_thread = True
    _local_returned = Signal()
    _local_implicit_failure = Signal(str)
    _local_drained = Signal()

    def __init__(self, *, cancelable: bool = True) -> None:
        super().__init__(cancelable=cancelable)
        self._local_worker: BaseWorker | None = None
        self._local_success: Callable[[dict], None] | None = None
        self._local_error: Callable[[str], None] | None = None
        self._local_result: dict | None = None
        self._local_failure: str | None = None
        self._local_execution_returned = False
        self._local_returned.connect(
            self._on_local_returned, Qt.ConnectionType.QueuedConnection
        )
        self._local_implicit_failure.connect(
            self._local_failed, Qt.ConnectionType.QueuedConnection
        )

    def run_local(
        self,
        worker: BaseWorker,
        *,
        on_finished: Callable[[dict], None],
        on_failed: Callable[[str], None],
    ) -> None:
        """Run one local phase in the pool while this logical job stays active."""
        if self._local_worker is not None:
            raise RuntimeError("A local phase is already running.")
        self._local_worker = worker
        worker.log_fields = dict(self.log_fields)
        self._local_success = on_finished
        self._local_error = on_failed
        self._local_result = None
        self._local_failure = None
        self._local_execution_returned = False
        worker.progress.connect(self.progress)
        worker.output.connect(self.output)
        worker.finished.connect(self._local_finished)
        worker.failed.connect(self._local_failed)
        QThreadPool.globalInstance().start(
            WorkerRunnable(
                worker=worker,
                on_started=lambda: None,
                on_implicit_failure=self._local_implicit_failure.emit,
                on_returned=self._local_returned.emit,
            )
        )

    def _release_local(self) -> None:
        if self._local_worker is not None:
            self._local_worker.deleteLater()
        self._local_worker = None
        self._local_success = None
        self._local_error = None

    @Slot(dict)
    def _local_finished(self, payload: dict) -> None:
        if self._local_result is None and self._local_failure is None:
            self._local_result = dict(payload)
        self._complete_local()

    @Slot(str)
    def _local_failed(self, message: str) -> None:
        if self._local_result is None and self._local_failure is None:
            self._local_failure = message
        self._complete_local()

    @Slot()
    def _on_local_returned(self) -> None:
        self._local_execution_returned = True
        self._complete_local()

    def _complete_local(self) -> None:
        if not self._local_execution_returned:
            return
        payload, message = self._local_result, self._local_failure
        if payload is None and message is None:
            return
        success, error = self._local_success, self._local_error
        self._release_local()
        try:
            if message is not None:
                if error is not None:
                    error(message)
            elif success is not None and payload is not None:
                try:
                    success(payload)
                except Exception as exc:
                    _logger.exception(
                        "Background job completion callback failed",
                        extra={"fields": self.log_fields},
                    )
                    if error is not None:
                        error(str(exc))
        finally:
            self._local_drained.emit()

    @Slot()
    def run(self) -> None:
        raise NotImplementedError


class WorkerRunnable(QRunnable):
    """Executes a worker on QThreadPool while preserving manager hooks."""

    def __init__(
        self,
        *,
        worker: BaseWorker,
        on_started: Callable[[], None],
        on_implicit_failure: Callable[[str], None],
        on_returned: Callable[[], None] | None = None,
    ) -> None:
        super().__init__()
        self.setAutoDelete(True)
        self._worker: BaseWorker | None = worker
        self._on_started = on_started
        self._on_implicit_failure = on_implicit_failure
        self._on_returned = on_returned

    @Slot()
    def run(self) -> None:
        worker = self._worker
        if worker is None:
            raise RuntimeError("Worker runnable has already run.")
        run_method = None
        try:
            self._on_started()
            run_method = getattr(worker, "run", None)
            if not callable(run_method):
                self._on_implicit_failure("Worker is missing callable run().")
                return
            try:
                run_method()
            except InterruptedError as exc:
                _logger.info(
                    "Background worker canceled", extra={"fields": worker.log_fields}
                )
                worker.failed.emit(str(exc))
            except Exception as exc:
                _logger.exception(
                    "Background worker failed",
                    extra={
                        "fields": worker.log_fields | {"worker": type(worker).__name__}
                    },
                )
                worker.failed.emit(str(exc))
        finally:
            # The owning thread retains the worker until all pool-thread references go.
            self._worker = None
            run_method = None
            worker = None
            if self._on_returned is not None:
                self._on_returned()


class JobQueueManager(QObject):
    """Central queue manager mapping job IDs to tracked descriptors."""

    job_submitted = Signal(str)
    job_state_changed = Signal(str, str)
    job_progress = Signal(str, int, int, str)
    job_output = Signal(str, str, str)
    job_finished = Signal(str, dict)
    job_failed = Signal(str, str)
    _worker_returned = Signal(str)
    _implicit_failure = Signal(str, str)

    def __init__(self, thread_pool: QThreadPool | None = None) -> None:
        super().__init__()
        self._thread_pool = thread_pool or QThreadPool.globalInstance()
        self._jobs: dict[str, JobDescriptor] = {}
        self._lock = Lock()
        self._worker_returned.connect(
            self._on_worker_returned, Qt.ConnectionType.QueuedConnection
        )
        self._implicit_failure.connect(
            self._on_worker_failed, Qt.ConnectionType.QueuedConnection
        )

    def register_job(self, *, worker: BaseWorker, category: str) -> str:
        job_id = str(uuid4())
        worker.log_fields = {"job_id": job_id, "category": category}
        descriptor = JobDescriptor(job_id=job_id, category=category, worker=worker)

        progress_callback = partial(self._on_worker_progress, job_id)
        output_callback = partial(self._on_worker_output, job_id)
        finished_callback = partial(self._on_worker_finished, job_id)
        failed_callback = partial(self._on_worker_failed, job_id)

        descriptor.progress_callback = progress_callback
        descriptor.output_callback = output_callback
        descriptor.finished_callback = finished_callback
        descriptor.failed_callback = failed_callback

        with self._lock:
            self._jobs[job_id] = descriptor

        worker.progress.connect(progress_callback)
        worker.output.connect(output_callback)
        worker.finished.connect(finished_callback)
        worker.failed.connect(failed_callback)
        if isinstance(worker, SignalWorker):
            descriptor.local_drained_callback = partial(self._on_local_drained, job_id)
            worker._local_drained.connect(descriptor.local_drained_callback)

        self.job_submitted.emit(job_id)
        return job_id

    def submit_job(self, *, worker: BaseWorker, category: str) -> str:
        job_id = self.register_job(worker=worker, category=category)
        runs_on_gui = isinstance(worker, SignalWorker) and worker.runs_on_gui_thread
        descriptor = self.job_descriptor(job_id)
        if descriptor is not None:
            descriptor.execution_returned = runs_on_gui
        runnable = WorkerRunnable(
            worker=worker,
            on_started=partial(self._set_state, job_id, JobState.RUNNING),
            on_implicit_failure=partial(self._implicit_failure.emit, job_id),
            on_returned=None
            if runs_on_gui
            else partial(self._worker_returned.emit, job_id),
        )

        if runs_on_gui:
            QTimer.singleShot(0, runnable.run)
        else:
            self._thread_pool.start(runnable)
        return job_id

    def job_descriptor(self, job_id: str) -> JobDescriptor | None:
        with self._lock:
            return self._jobs.get(job_id)

    def active_jobs(self) -> list[JobDescriptor]:
        with self._lock:
            return [
                descriptor
                for descriptor in self._jobs.values()
                if descriptor.state
                in {
                    JobState.PENDING,
                    JobState.RUNNING,
                    JobState.PAUSED,
                    JobState.CANCELLING,
                }
            ]

    def cancel_job(self, job_id: str) -> bool:
        descriptor = self.job_descriptor(job_id)
        if descriptor is None:
            return False
        if not descriptor.worker.cancelable:
            return False
        if descriptor.state in {JobState.FINISHED, JobState.FAILED}:
            return False
        descriptor.worker.request_cancel()
        self._set_state(job_id, JobState.CANCELLING)
        return True

    def pause_job(self, job_id: str) -> bool:
        descriptor = self.job_descriptor(job_id)
        if descriptor is None or descriptor.state != JobState.RUNNING:
            return False
        if not descriptor.worker.cancelable:
            return False
        descriptor.worker.request_pause()
        self._set_state(job_id, JobState.PAUSED)
        return True

    def resume_job(self, job_id: str) -> bool:
        descriptor = self.job_descriptor(job_id)
        if descriptor is None or descriptor.state != JobState.PAUSED:
            return False
        descriptor.worker.request_resume()
        self._set_state(job_id, JobState.RUNNING)
        return True

    def cancel_all(self) -> None:
        for descriptor in list(self.active_jobs()):
            self.cancel_job(descriptor.job_id)

    def wait_for_non_cancelable_jobs(self) -> None:
        if any(not descriptor.worker.cancelable for descriptor in self.active_jobs()):
            self._thread_pool.waitForDone()

    @Slot(str, int, int, str)
    def _on_worker_progress(
        self, job_id: str, value: int, total: int, message: str
    ) -> None:
        descriptor = self.job_descriptor(job_id)
        if descriptor is None:
            return
        descriptor.progress_value = int(value)
        descriptor.progress_total = int(total)
        descriptor.progress_message = str(message)
        self.job_progress.emit(job_id, int(value), int(total), str(message))

    @Slot(str, str, str)
    def _on_worker_output(self, job_id: str, stream: str, line: str) -> None:
        descriptor = self.job_descriptor(job_id)
        if descriptor is None:
            return
        if descriptor.state in {JobState.FINISHED, JobState.FAILED}:
            return
        _logger.debug(
            "%s",
            line.rstrip(),
            extra={
                "fields": {
                    "job_id": job_id,
                    "category": descriptor.category,
                    "stream": stream,
                }
            },
        )
        self.job_output.emit(job_id, str(stream), str(line))

    @Slot(str, dict)
    def _on_worker_finished(self, job_id: str, payload: dict[str, Any]) -> None:
        descriptor = self.job_descriptor(job_id)
        if descriptor is None:
            return
        if descriptor.result_payload is None and descriptor.failure_message is None:
            descriptor.result_payload = dict(payload)
        self._complete_job(job_id, descriptor)

    @Slot(str, str)
    def _on_worker_failed(self, job_id: str, message: str) -> None:
        descriptor = self.job_descriptor(job_id)
        if descriptor is None:
            return
        if descriptor.result_payload is None and descriptor.failure_message is None:
            descriptor.failure_message = str(message)
        self._complete_job(job_id, descriptor)

    @Slot(str)
    def _on_worker_returned(self, job_id: str) -> None:
        descriptor = self.job_descriptor(job_id)
        if descriptor is None:
            return
        descriptor.execution_returned = True
        self._complete_job(job_id, descriptor)

    @Slot(str)
    def _on_local_drained(self, job_id: str) -> None:
        descriptor = self.job_descriptor(job_id)
        if descriptor is not None:
            self._complete_job(job_id, descriptor)

    def _complete_job(self, job_id: str, descriptor: JobDescriptor) -> None:
        if not descriptor.execution_returned or descriptor.state in {
            JobState.FINISHED,
            JobState.FAILED,
        }:
            return
        if (
            isinstance(descriptor.worker, SignalWorker)
            and descriptor.worker._local_worker is not None
        ):
            return
        if descriptor.failure_message is not None:
            self._set_state(job_id, JobState.FAILED)
            self.job_failed.emit(job_id, descriptor.failure_message)
        elif descriptor.result_payload is not None:
            self._set_state(job_id, JobState.FINISHED)
            self.job_finished.emit(job_id, descriptor.result_payload)
        else:
            return
        self._drop_job(job_id)

    def _set_state(self, job_id: str, state: JobState) -> None:
        descriptor = self.job_descriptor(job_id)
        if descriptor is None:
            return
        if descriptor.state == state:
            return
        descriptor.state = state
        _logger.info(
            "Background job state changed",
            extra={
                "fields": {
                    "job_id": job_id,
                    "category": descriptor.category,
                    "state": state.value,
                }
            },
        )
        self.job_state_changed.emit(job_id, state.value)

    def _drop_job(self, job_id: str) -> None:
        with self._lock:
            descriptor = self._jobs.pop(job_id, None)

        if descriptor is None:
            return

        worker = descriptor.worker
        if descriptor.progress_callback is not None:
            worker.progress.disconnect(descriptor.progress_callback)
        if descriptor.output_callback is not None:
            worker.output.disconnect(descriptor.output_callback)
        if descriptor.finished_callback is not None:
            worker.finished.disconnect(descriptor.finished_callback)
        if descriptor.failed_callback is not None:
            worker.failed.disconnect(descriptor.failed_callback)
        if isinstance(worker, SignalWorker) and descriptor.local_drained_callback:
            worker._local_drained.disconnect(descriptor.local_drained_callback)


class JobProgressUiManager(QObject):
    """Tracks QProgressDialog instances independently from worker lifecycle."""

    def __init__(self, queue_manager: JobQueueManager) -> None:
        super().__init__()
        self._queue_manager = queue_manager
        self._dialogs: dict[str, _RuntimeJobProgressDialog] = {}
        self._canceling_messages: dict[str, str] = {}
        queue_manager.job_progress.connect(self._on_job_progress)
        queue_manager.job_output.connect(self._on_job_output)
        queue_manager.job_state_changed.connect(self._on_job_state_changed)
        queue_manager.job_finished.connect(self._on_job_terminal)
        queue_manager.job_failed.connect(self._on_job_terminal)

    def bind_progress_dialog(self, job_id: str, config: ProgressDialogConfig) -> None:
        progress_dialog = _RuntimeJobProgressDialog(config, config.window)
        progress_dialog.setRange(0, 0)
        progress_dialog.setValue(0)
        progress_dialog.canceled.connect(partial(self._on_cancel_requested, job_id))
        progress_dialog.show()
        self._dialogs[job_id] = progress_dialog
        self._canceling_messages[job_id] = config.canceling_message

    @Slot(str, int, int, str)
    def _on_job_progress(
        self, job_id: str, value: int, total: int, message: str
    ) -> None:
        progress_dialog = self._dialogs.get(job_id)
        if progress_dialog is None:
            return
        if total > 0:
            if progress_dialog.maximum() != total:
                progress_dialog.setRange(0, total)
            progress_dialog.setValue(max(0, min(value, total)))
        else:
            progress_dialog.setRange(0, 0)
        progress_dialog.setLabelText(message)

    @Slot(str, str, str)
    def _on_job_output(self, job_id: str, stream: str, line: str) -> None:
        progress_dialog = self._dialogs.get(job_id)
        if progress_dialog is None:
            return
        progress_dialog.append_output_line(stream, line)

    @Slot(str, str)
    def _on_job_state_changed(self, job_id: str, state_value: str) -> None:
        progress_dialog = self._dialogs.get(job_id)
        if progress_dialog is None:
            return
        if state_value == JobState.CANCELLING.value:
            progress_dialog.setLabelText(
                self._canceling_messages.get(job_id, "Canceling...")
            )
            progress_dialog.setCancelButtonText("Canceling...")

    @Slot(str)
    def _on_cancel_requested(self, job_id: str) -> None:
        self._queue_manager.cancel_job(job_id)

    @Slot(str, object)
    def _on_job_terminal(self, job_id: str, _payload: object) -> None:
        progress_dialog = self._dialogs.pop(job_id, None)
        self._canceling_messages.pop(job_id, None)
        if progress_dialog is None:
            return
        progress_dialog.complete(succeeded=isinstance(_payload, dict))
        progress_dialog.deleteLater()


@dataclass(slots=True)
class RuntimeDependencies:
    """Aggregates runtime handles that were previously stored on QMainWindow."""

    sam_controller: SamController | None = None
    sam_controller_loading: bool = False
    cache: AnnotationCacheRuntime = field(default_factory=AnnotationCacheRuntime)


class RuntimeJobsService:
    """Facade for runtime job lifecycle operations."""

    def __init__(self) -> None:
        self._queue_manager = JobQueueManager()
        self._progress_ui_manager: JobProgressUiManager | None = None

    def _ensure_progress_ui_manager(self) -> JobProgressUiManager:
        if self._progress_ui_manager is None:
            self._progress_ui_manager = JobProgressUiManager(self._queue_manager)
        return self._progress_ui_manager

    def cancel_all(self) -> None:
        self._queue_manager.cancel_all()

    def wait_for_non_cancelable_jobs(self) -> None:
        self._queue_manager.wait_for_non_cancelable_jobs()

    def cancel_job(self, job_id: str) -> bool:
        return self._queue_manager.cancel_job(job_id)

    def pause_job(self, job_id: str) -> bool:
        return self._queue_manager.pause_job(job_id)

    def resume_job(self, job_id: str) -> bool:
        return self._queue_manager.resume_job(job_id)

    def active_jobs(self) -> list[JobDescriptor]:
        return self._queue_manager.active_jobs()

    def job_descriptor(self, job_id: str) -> JobDescriptor | None:
        return self._queue_manager.job_descriptor(job_id)

    def begin_operation(
        self,
        *,
        window: QMainWindow,
        category: str,
        title: str,
        on_finished: Callable[[dict[str, Any]], None],
        on_failed: Callable[[str], None],
    ) -> SignalWorker:
        """Track callback-driven work without dispatching a workflow worker."""
        operation = SignalWorker(cancelable=False)
        job_id = self._queue_manager.register_job(worker=operation, category=category)
        try:
            self._ensure_progress_ui_manager().bind_progress_dialog(
                job_id,
                ProgressDialogConfig(
                    window=window,
                    title=title,
                    preparing_message="Preparing...",
                    canceling_message="",
                    cancelable=False,
                    show_output_panel=True,
                ),
            )
            self._connect_job_callbacks(
                job_id=job_id, on_finished=on_finished, on_failed=on_failed
            )
            self._queue_manager._set_state(job_id, JobState.RUNNING)
        except Exception:
            self._queue_manager._drop_job(job_id)
            raise
        return operation

    def submit_worker_with_progress(
        self,
        *,
        window: QMainWindow,
        worker: BaseWorker,
        category: str,
        on_finished: Callable[[dict[str, Any]], None],
        on_failed: Callable[[str], None],
        title: str,
        preparing_message: str,
        canceling_message: str,
        show_output_panel: bool = False,
        output_toggle_text: str = "Show details",
        output_hide_text: str = "Hide details",
    ) -> str:
        queue_manager = self._queue_manager
        ui_manager = self._ensure_progress_ui_manager()
        job_id = queue_manager.submit_job(worker=worker, category=category)

        ui_manager.bind_progress_dialog(
            job_id,
            ProgressDialogConfig(
                window=window,
                title=title,
                preparing_message=preparing_message,
                canceling_message=canceling_message,
                show_output_panel=show_output_panel,
                output_toggle_text=output_toggle_text,
                output_hide_text=output_hide_text,
                cancelable=worker.cancelable,
            ),
        )

        self._connect_job_callbacks(
            job_id=job_id,
            on_finished=on_finished,
            on_failed=on_failed,
        )
        return job_id

    def submit_worker(
        self,
        *,
        worker: BaseWorker,
        category: str,
        on_finished: Callable[[dict[str, Any]], None],
        on_failed: Callable[[str], None],
    ) -> str:
        job_id = self._queue_manager.submit_job(worker=worker, category=category)
        self._connect_job_callbacks(
            job_id=job_id,
            on_finished=on_finished,
            on_failed=on_failed,
        )
        return job_id

    def _connect_job_callbacks(
        self,
        *,
        job_id: str,
        on_finished: Callable[[dict[str, Any]], None],
        on_failed: Callable[[str], None],
    ) -> None:
        queue_manager = self._queue_manager

        def _on_job_finished(emitted_job_id: str, payload: dict[str, Any]) -> None:
            if emitted_job_id != job_id:
                return
            queue_manager.job_finished.disconnect(_on_job_finished)
            queue_manager.job_failed.disconnect(_on_job_failed)
            on_finished(payload)

        def _on_job_failed(emitted_job_id: str, message: str) -> None:
            if emitted_job_id != job_id:
                return
            queue_manager.job_finished.disconnect(_on_job_finished)
            queue_manager.job_failed.disconnect(_on_job_failed)
            on_failed(message)

        queue_manager.job_finished.connect(_on_job_finished)
        queue_manager.job_failed.connect(_on_job_failed)


def run_tracked_worker_with_progress(
    *,
    window: QMainWindow,
    runtime_jobs: RuntimeJobsService,
    worker: BaseWorker,
    category: str,
    on_finished: Callable[[dict[str, Any]], None],
    on_failed: Callable[[str], None],
    title: str,
    preparing_message: str,
    canceling_message: str,
    show_output_panel: bool = False,
    output_toggle_text: str = "Show details",
    output_hide_text: str = "Hide details",
) -> str:
    """Submit a worker to the centralized queue and attach optional progress UI."""
    return runtime_jobs.submit_worker_with_progress(
        window=window,
        worker=worker,
        category=category,
        on_finished=on_finished,
        on_failed=on_failed,
        title=title,
        preparing_message=preparing_message,
        canceling_message=canceling_message,
        show_output_panel=show_output_panel,
        output_toggle_text=output_toggle_text,
        output_hide_text=output_hide_text,
    )
