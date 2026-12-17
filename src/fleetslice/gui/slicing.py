"""Run the engine in the background and read its G-code off the UI thread."""

import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QObject, QProcess, Signal

from fleetslice import engine, gcode, package
from fleetslice.gui.workers import Workers


@dataclass
class Result:
    """A finished slice. `gcode` is what gets previewed, exported and uploaded."""

    gcode: Path
    paths: gcode.Toolpaths
    name: str  # suggested file name
    filaments: tuple[str, ...]  # colours, one per toolhead
    work: tempfile.TemporaryDirectory

    def discard(self) -> None:
        self.work.cleanup()


def read_result(raw: Path, process: Callable[[str], str] | None) -> tuple[Path, gcode.Toolpaths]:
    """Post-process the engine's file if asked, so the engine's own version is never used.

    For a Bambu Lab package the whole package is kept and the G-code inside is previewed.
    """
    if package.is_package(raw):
        if process:
            raise ValueError("a .gcode.3mf cannot be post-processed")
        inside = raw.with_name("preview.gcode")
        package.extract_gcode(raw, inside)
        text = inside.read_text(encoding="utf-8", errors="replace")
        inside.unlink()
        final = raw.with_name("result" + package.SUFFIX)
        raw.replace(final)
        return final, gcode.parse(text)
    text = raw.read_text(encoding="utf-8", errors="replace")
    final = raw.with_name("result.gcode")
    if process:
        text = process(text)
        final.write_text(text, encoding="utf-8", newline="\n")
        raw.unlink()
    else:
        raw.replace(final)
    return final, gcode.parse(text)


class Slicer(QObject):
    finished = Signal(object)  # Result
    failed = Signal(str)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.process = QProcess(self)
        self.process.finished.connect(self._exited)
        self.process.errorOccurred.connect(self._error)
        self.workers = Workers(self)
        self.busy = False
        self._run = 0  # results of cancelled runs are ignored
        self._work: tempfile.TemporaryDirectory | None = None

    def start(
        self,
        executable: Path,
        profiles: engine.Profiles,
        job: engine.Job,
        name: str,
        postprocess: Callable[[str], str] | None = None,
    ) -> None:
        """Raises engine.EngineError or OSError if the job cannot be prepared."""
        work = tempfile.TemporaryDirectory(prefix="fleetslice-")
        try:
            arguments = engine.slice_arguments(profiles, job, Path(work.name))
        except Exception:
            work.cleanup()
            raise
        self._work, self._name, self._post = work, name, postprocess
        self._colours = job.colours
        self.busy = True
        self.process.setWorkingDirectory(work.name)
        self.process.start(str(executable), arguments)

    def cancel(self) -> None:
        self._run += 1
        self.busy = False  # the exit of a killed engine is not a failure
        if self.process.state() != QProcess.ProcessState.NotRunning:
            self.process.kill()
            self.process.waitForFinished(3000)
        self._release()

    def _release(self) -> None:
        if self._work:
            self._work.cleanup()
            self._work = None

    def _fail(self, message: str) -> None:
        self.busy = False
        self._release()
        self.failed.emit(message)

    def _error(self, error: QProcess.ProcessError) -> None:
        if error == QProcess.ProcessError.FailedToStart and self.busy:
            self._fail(f"Could not start {self.process.program()}")

    def _exited(self, code: int, status: QProcess.ExitStatus) -> None:
        if not (self.busy and self._work):
            return
        work = Path(self._work.name)
        made = engine.output_file(work)
        if status != QProcess.ExitStatus.NormalExit or code != 0 or not made:
            output = bytes(self.process.readAllStandardError().data())
            output += bytes(self.process.readAllStandardOutput().data())
            reason = engine.failure_reason(work) or output.decode(errors="replace")[-400:]
            self._fail(f"Slicing failed: {reason or f'exit {code}'}")
            return
        run, folder, post = self._run, self._work, self._post
        # The thread owns the folder now; cancelling must not delete it under the reader.
        self._work = None
        name, colours = self._name, self._colours
        if package.is_package(made):
            name = name.removesuffix(".gcode") + package.SUFFIX

        def done(value: object) -> None:
            if run != self._run:
                folder.cleanup()
                return
            self.busy = False
            final, paths = value
            self.finished.emit(Result(final, paths, name, colours, folder))

        def failed(error: Exception) -> None:
            folder.cleanup()
            if run == self._run:
                self._fail(f"Could not use the sliced file: {error}")

        self.workers.run(lambda: read_result(made, post), done, failed)
