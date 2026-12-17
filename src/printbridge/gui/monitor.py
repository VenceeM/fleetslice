"""Talking to all saved printers from threads: status polling and the queue dispatcher.

Nothing is contacted until the user starts one of the two. Results reach the window
through signals.
"""

import contextlib
import threading

from PySide6.QtCore import QObject, QTimer, Signal

from printbridge import automation, config, fleet, print_queue
from printbridge.gui.workers import Workers

POLL_SECONDS = 5.0


def redact_all(text: str) -> str:
    """Hide every saved API key and password."""
    try:
        printers = config.load().values()
    except (OSError, ValueError, TypeError):
        return text
    for printer in printers:
        if printer.secret:
            text = text.replace(printer.secret, "•••")
    return text


class Monitor(QObject):
    snapshots = Signal(object)  # {name: fleet.Snapshot}
    event = Signal(str)  # for the activity log
    queue_changed = Signal()
    state_changed = Signal()  # monitoring or the dispatcher was started or stopped
    _ended = Signal()  # the dispatcher thread is over

    def __init__(self, parent: QObject | None = None, interval: float = POLL_SECONDS) -> None:
        super().__init__(parent)
        self.interval = interval
        self.connect_printer: fleet.Connect = automation.create_connector
        self.fleet = fleet.Fleet(lambda printer: self.connect_printer(printer))
        self.workers = Workers(self)
        self.monitoring = False
        self._polling = False
        self._timer = QTimer(self, interval=int(interval * 1000))
        self._timer.timeout.connect(self.poll)
        self._stop: threading.Event | None = None
        self._thread: threading.Thread | None = None
        self._ended.connect(self._dispatcher_ended)

    # Monitoring

    def set_monitoring(self, on: bool) -> None:
        self.monitoring = on
        if on:
            self._timer.start()
            self.poll()
        else:
            self._timer.stop()
        self.state_changed.emit()

    def poll(self) -> None:
        # While the dispatcher runs it reports what it sees; asking twice is no use.
        if self._polling or self._thread:
            return
        self._polling = True

        def done(found: object) -> None:
            self._polling = False
            if self.monitoring:
                self.snapshots.emit(found)

        def failed(error: Exception) -> None:
            self._polling = False
            self.event.emit(f"Cannot check the printers: {redact_all(str(error))}")

        self.workers.run(lambda: self.fleet.poll(timeout=self.interval), done, failed)

    # Dispatcher

    @property
    def dispatching(self) -> bool:
        return self._thread is not None

    @property
    def stopping(self) -> bool:
        return self._stop is not None and self._stop.is_set()

    def start_dispatcher(self) -> None:
        if self._thread:
            return
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._dispatch, args=(self._stop,), daemon=True)
        self._thread.start()
        self.state_changed.emit()

    def stop_dispatcher(self) -> None:
        """Ask it to stop. It finishes transfers under way first."""
        if self._stop and not self._stop.is_set():
            self._stop.set()
            self.state_changed.emit()

    def _emit(self, signal, *values) -> None:
        # The window may have closed meanwhile.
        with contextlib.suppress(RuntimeError):
            signal.emit(*values)

    def _dispatch(self, stop: threading.Event) -> None:
        def report(message: str) -> None:
            self._emit(self.event, redact_all(message))
            self._emit(self.queue_changed)

        try:
            with print_queue.Dispatcher(
                connect=self.connect_printer, on_event=report
            ) as dispatcher:
                report("Dispatcher started.")
                while not stop.is_set():
                    try:
                        found = dispatcher.tick()
                    except (OSError, ValueError, TypeError, print_queue.QueueError) as error:
                        report(f"dispatcher: {error}")
                    else:
                        self._emit(self.snapshots, found)
                        self._emit(self.queue_changed)
                    stop.wait(self.interval)
        except print_queue.QueueBusy:
            report("Another dispatcher is already working on this queue.")
        except Exception as error:  # shown instead of the thread ending silently
            report(f"The dispatcher stopped: {error}")
        finally:
            self._emit(self._ended)

    def _dispatcher_ended(self) -> None:
        self._thread = self._stop = None
        self.event.emit("Dispatcher stopped.")
        self.queue_changed.emit()
        self.state_changed.emit()

    def shutdown(self) -> None:
        self._timer.stop()
        self.monitoring = False
        if self._stop:
            self._stop.set()
        if self._thread:
            self._thread.join(2)
