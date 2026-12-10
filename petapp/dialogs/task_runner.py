"""Unified cancellable background task runner for Qt dialogs."""

from __future__ import annotations

import logging
from typing import Any, Callable

from PyQt6.QtCore import QThread, pyqtSignal

log = logging.getLogger(__name__)


class BackgroundTask(QThread):
    """QThread running a callable with optional progress reporting and cooperative cancellation."""

    progress = pyqtSignal(str)
    completed = pyqtSignal(bool, object, str)

    def __init__(
        self,
        fn: Callable[[Callable[[str], None], Callable[[], bool]], Any],
    ) -> None:
        # Deliberately parent=None so closing a dialog cannot trigger Qt's fatal
        # "QThread: Destroyed while thread is still running" abort if a network
        # socket takes longer than wait_ms to unwind.
        super().__init__(None)
        self._fn = fn

    def run(self) -> None:
        try:
            result = self._fn(
                lambda msg: self.progress.emit(str(msg)),
                self.isInterruptionRequested,
            )
            if not self.isInterruptionRequested():
                self.completed.emit(True, result, "")
        except Exception as exc:
            if not self.isInterruptionRequested():
                self.completed.emit(False, None, str(exc))


class TaskManager:
    """Tracks live QThreads owned by a dialog and tears them down cleanly on close."""

    def __init__(self) -> None:
        self._tasks: set[QThread] = set()
        self._cancelled = False

    @property
    def cancelled(self) -> bool:
        return self._cancelled

    @property
    def active_count(self) -> int:
        return len(self._tasks)

    def register(self, worker: QThread) -> QThread:
        """Track a custom QThread and detach it before Qt schedules deleteLater."""

        self._tasks.add(worker)

        def _cleanup(w: QThread = worker) -> None:
            self._tasks.discard(w)
            w.deleteLater()

        worker.finished.connect(_cleanup)
        return worker

    def run(
        self,
        fn: Callable[[Callable[[str], None], Callable[[], bool]], Any],
        *,
        on_progress: Callable[[str], None] | None = None,
        on_done: Callable[[bool, Any, str], None] | None = None,
    ) -> BackgroundTask:
        """Launch ``fn`` on a managed worker thread."""

        task = BackgroundTask(fn)
        self.register(task)

        if on_progress is not None:

            def _deliver_progress(text: str) -> None:
                if not self._cancelled:
                    on_progress(text)

            task.progress.connect(_deliver_progress)

        if on_done is not None:

            def _deliver_done(ok: bool, result: object, err: str) -> None:
                if not self._cancelled:
                    on_done(ok, result, err)

            task.completed.connect(_deliver_done)

        task.start()
        return task

    def cancel(self, worker: QThread | None, *, wait_ms: int = 0) -> None:
        """Request interruption on a single worker without raising on deleted wrappers."""

        if worker is None:
            return
        try:
            worker.requestInterruption()
            if wait_ms > 0 and worker.isRunning():
                worker.wait(wait_ms)
        except RuntimeError:
            self._tasks.discard(worker)

    def cancel_all(self, *, wait_ms: int = 3000) -> None:
        """Interrupt every active worker and wait for cooperative termination."""

        self._cancelled = True
        active = list(self._tasks)
        for worker in active:
            try:
                worker.requestInterruption()
            except RuntimeError:
                self._tasks.discard(worker)
        for worker in active:
            try:
                if worker.isRunning():
                    worker.wait(wait_ms)
            except RuntimeError:
                pass
            finally:
                self._tasks.discard(worker)
