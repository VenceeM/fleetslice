"""Entry point of the packaged app: point Fleetslice at the bundled slicing engines.

The same script becomes `fleetslice-gui` (the window) and `fleetslice` (the command line).
"""

import os
import plistlib
import sys
from pathlib import Path


def bundled_engine(folder: str = "engine", windows: str = "snapmaker-orca.exe") -> Path | None:
    """The Orca program shipped inside this package in folder, if there is one."""
    here = Path(sys.executable).resolve().parent
    if sys.platform == "darwin":
        for app in sorted((here.parent / "Resources" / folder).glob("*.app")):
            with (app / "Contents/Info.plist").open("rb") as file:
                program = app / "Contents/MacOS" / plistlib.load(file)["CFBundleExecutable"]
            if program.is_file():
                return program
        return None
    program = here / folder / (windows if os.name == "nt" else "AppRun")
    return program if program.is_file() else None


def clean_environment() -> None:
    """Undo what the freezer did to the environment, so that Orca does not inherit it.

    Call this after Qt and numpy are imported. Their libraries are already found by then:
    the Linux loader read LD_LIBRARY_PATH when this process started.
    """
    bundle = Path(sys._MEIPASS).resolve()
    if sys.platform.startswith("linux"):
        original = os.environ.pop("LD_LIBRARY_PATH_ORIG", None)
        if original:
            os.environ["LD_LIBRARY_PATH"] = original
        else:
            os.environ.pop("LD_LIBRARY_PATH", None)
    elif os.name == "nt":
        import ctypes

        # The freezer's DLL folder is otherwise inherited by every program started from here.
        ctypes.windll.kernel32.SetDllDirectoryW(None)
        os.environ["PATH"] = os.pathsep.join(
            entry
            for entry in os.environ.get("PATH", "").split(os.pathsep)
            if entry and not Path(entry).resolve().is_relative_to(bundle)
        )


def main() -> int:
    command_line = Path(sys.executable).stem == "fleetslice"
    smoke = sys.argv[1:2] == ["--smoke-test"]
    if smoke:
        os.environ["QT_QPA_PLATFORM"] = os.environ.get("FLEETSLICE_SMOKE_QPA", "offscreen")
        os.environ.pop("FLEETSLICE_ORCA", None)  # the bundled engines are what is being tested
        os.environ.pop("FLEETSLICE_BAMBU_ORCA", None)
    if command_line:
        from fleetslice.cli import main as run
    else:
        from fleetslice.gui.app import main as run

    if getattr(sys, "frozen", False):
        clean_environment()
        engine = bundled_engine()
        if engine and not os.environ.get("FLEETSLICE_ORCA"):
            os.environ["FLEETSLICE_ORCA"] = str(engine)
        bambu = bundled_engine("engine-bambu", "orca-slicer.exe")
        if bambu and not os.environ.get("FLEETSLICE_BAMBU_ORCA"):
            os.environ["FLEETSLICE_BAMBU_ORCA"] = str(bambu)
    if smoke:
        import smoke as smoke_test

        return smoke_test.run(Path(sys.argv[2]))
    return run()


if __name__ == "__main__":
    raise SystemExit(main())
