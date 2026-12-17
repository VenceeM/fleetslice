# PyInstaller recipe, run by build.py. The engine is copied in afterwards, untouched.
import os
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

here = Path(SPECPATH)
sys.path.insert(0, str(here))
from build import HOST_LIBRARIES  # noqa: E402
version = os.environ["FLEETSLICE_VERSION"]
icon = os.environ.get("FLEETSLICE_ICON") or None

analysis = Analysis(
    [str(here / "launcher.py")],
    pathex=[str(here), str(here.parent / "src")],
    hiddenimports=["smoke", *collect_submodules("fleetslice")],
    datas=collect_data_files("fleetslice"),
    excludes=["tkinter", "pytest"],
)

def shipped(name: str) -> bool:
    # The GTK theme plugin would drag the build machine's whole GTK into the package.
    if any(part in name for part in ("libqgtk3", "libgtk-3", "libgdk-3")):
        return False
    # An old copy of libstdc++ or libX11 here would break the system's graphics drivers.
    return not (sys.platform == "linux" and Path(name).name.startswith(HOST_LIBRARIES))


analysis.binaries = [entry for entry in analysis.binaries if shipped(entry[0])]
archive = PYZ(analysis.pure)
programs = [
    EXE(
        archive,
        analysis.scripts,
        [],
        exclude_binaries=True,
        name=name,
        console=console,
        icon=icon,
        upx=False,
    )
    for name, console in (("fleetslice-gui", False), ("fleetslice", True))
]
folder = COLLECT(*programs, analysis.binaries, analysis.datas, name="fleetslice", upx=False)
if sys.platform == "darwin":
    BUNDLE(
        folder,
        name="Fleetslice.app",
        icon=icon,
        bundle_identifier="io.github.venceem.fleetslice",
        version=version,
        info_plist={
            # PyInstaller takes these two from the last program, the command line, otherwise:
            # the window would get no Dock icon.
            "CFBundleExecutable": "fleetslice-gui",
            "LSBackgroundOnly": False,
            "NSHighResolutionCapable": True,
            "LSMinimumSystemVersion": "13.0",
        },
    )
