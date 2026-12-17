"""Run slow work on a thread and hand the outcome back to the UI thread."""

import contextlib
import threading
from collections.abc import Callable

from PySide6.QtCore import QObject, Signal


class Workers(QObject):
    _finished = Signal(object, object)  # callback, argument

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._finished.connect(self._deliver)

    def run(
        self,
        work: Callable[[], object],
        done: Callable[[object], object],
        failed: Callable[[Exception], object],
    ) -> None:
        def body() -> None:
            try:
                callback, value = done, work()
            except Exception as error:  # reported to the user by `failed`
                callback, value = failed, error
            # The window may have closed meanwhile.
            with contextlib.suppress(RuntimeError):
                self._finished.emit(callback, value)

        threading.Thread(target=body, daemon=True).start()

    def _deliver(self, callback: Callable[[object], object], value: object) -> None:
        callback(value)
