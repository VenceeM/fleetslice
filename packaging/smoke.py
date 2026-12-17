"""Check a built package: its own engines slice, and its window starts and slices.

`python smoke.py <fleetslice-gui program or AppImage>` starts the package with --smoke-test,
which runs `run` below inside it. Nothing here contacts a printer.
"""

import os
import struct
import subprocess
import sys
import tempfile
import time
import traceback
from pathlib import Path

TIMEOUT = 600  # seconds; a first start on a busy CI runner is slow


def write_cube(path: Path, size: float = 10.0) -> None:
    corners = [(x * size, y * size, z * size) for x in (0, 1) for y in (0, 1) for z in (0, 1)]
    faces = [
        (0, 1, 3), (0, 3, 2), (4, 6, 7), (4, 7, 5), (0, 4, 5), (0, 5, 1),
        (2, 3, 7), (2, 7, 6), (0, 2, 6), (0, 6, 4), (1, 5, 7), (1, 7, 3),
    ]  # fmt: skip
    data = bytearray(80) + struct.pack("<I", len(faces))
    for face in faces:
        a, b, c = (corners[corner] for corner in face)
        u, v = [b[i] - a[i] for i in range(3)], [c[i] - a[i] for i in range(3)]
        normal = [u[i - 2] * v[i - 1] - u[i - 1] * v[i - 2] for i in range(3)]
        # Real normals matter: Orca takes a file with no byte above 127 for a text STL.
        data += struct.pack("<3f", *(value / size**2 for value in normal))
        for corner in face:
            data += struct.pack("<3f", *corners[corner])
        data += struct.pack("<H", 0)
    path.write_bytes(bytes(data))


def check_gcode(path: Path) -> None:
    text = path.read_text(encoding="utf-8", errors="replace")
    if text.count("\nG1 ") < 100:
        raise RuntimeError(f"{path.name} has hardly any moves")


def check_package(path: Path) -> None:
    from fleetslice import package

    inside = path.with_name("inside.gcode")
    package.extract_gcode(path, inside)
    check_gcode(inside)
    if not str(package.printer_model(path)).startswith("Bambu Lab"):
        raise RuntimeError(f"{path.name} was not sliced for a Bambu Lab printer")


def run(report: Path) -> int:
    """Runs inside the package. Writes what happened to report, as a window has no console."""
    lines: list[str] = []

    def say(line: str) -> None:
        lines.append(line)
        report.write_text("\n".join(lines) + "\n", encoding="utf-8")

    try:
        from PySide6.QtWidgets import QApplication

        from fleetslice import automation, engine
        from fleetslice.gui.window import Window

        program = engine.find_executable()
        say(f"engine: {program}")
        if not program.resolve().is_relative_to(Path(sys.executable).resolve().parents[1]):
            raise RuntimeError("the engine found is not the bundled one")

        with tempfile.TemporaryDirectory() as folder:
            model = Path(folder) / "cube.stl"
            write_cube(model)
            [result] = automation.slice_models([model], Path(folder) / "out")
            if result.error:
                raise RuntimeError(f"command-line slice: {result.error}")
            check_gcode(result.outputs[0])
            say("command-line slice: ok")

            bambu = engine.find_bambu_executable()
            say(f"Bambu Lab engine: {bambu}")
            if not (bambu and bambu.resolve().is_relative_to(Path(sys.executable).resolve()
                                                             .parents[1])):
                raise RuntimeError("the bundled OrcaSlicer was not found")
            for printer in engine.BAMBU_MODELS:
                settings = automation.SliceSettings(machine=f"{printer} 0.4 nozzle")
                [result] = automation.slice_models([model], Path(folder) / printer, settings)
                if result.error:
                    raise RuntimeError(f"{printer}: {result.error}")
                check_package(result.outputs[0])
                say(f"{printer}: ok")

            application = QApplication([sys.argv[0]])
            application.setStyle("Fusion")
            window = Window()
            window.show()
            if window.executable is None:
                raise RuntimeError("the window did not find the engine")
            failures: list[str] = []
            window.slicer.failed.connect(failures.append)
            window.open_paths([model])
            window.slice()
            end = time.monotonic() + TIMEOUT / 2
            while window.result is None and not failures and time.monotonic() < end:
                application.processEvents()
                time.sleep(0.05)
            if window.result is None:
                raise RuntimeError(f"window slice: {failures or 'did not finish'}")
            check_gcode(window.result.gcode)
            say(f"window slice on {application.platformName()}: ok")
            window.set_result(None)
    except BaseException:
        say(traceback.format_exc())
        return 1
    say("SMOKE OK")
    return 0


def main() -> int:
    target = str(Path(sys.argv[1]).resolve())
    with tempfile.TemporaryDirectory() as folder:
        report = Path(folder) / "report.txt"
        environment = dict(os.environ)
        environment.pop("FLEETSLICE_ORCA", None)
        environment.pop("FLEETSLICE_BAMBU_ORCA", None)
        # CI runners and containers often cannot mount an AppImage.
        environment["APPIMAGE_EXTRACT_AND_RUN"] = "1"
        # Settings and printers of whoever runs this must not be touched.
        environment["XDG_CONFIG_HOME"] = str(Path(folder) / "config")
        environment["FLEETSLICE_CONFIG"] = str(Path(folder) / "printers.json")
        try:
            code = subprocess.run(
                [target, "--smoke-test", str(report)],
                cwd=folder,
                env=environment,
                timeout=TIMEOUT,
            ).returncode
        except subprocess.TimeoutExpired:
            code = "timed out"
        said = report.read_text(encoding="utf-8") if report.is_file() else ""
    print(said)
    if code == 0 and "SMOKE OK" in said:
        return 0
    print(f"smoke test failed ({code})", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
