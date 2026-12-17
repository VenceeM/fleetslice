"""Build the all-in-one installer for the system this runs on.

    uv run python packaging/build.py [--version 1.2.3] [--work DIR]

Downloads Snapmaker Orca, and OrcaSlicer for Bambu Lab printers (both pinned in engine.json),
freezes Fleetslice with PyInstaller, puts them together with the licences, and leaves the
installer in <work>/out. The finished package
folder to smoke-test is printed last.
"""

import argparse
import hashlib
import importlib.metadata
import json
import os
import platform
import shutil
import subprocess
import sys
import tomllib
import urllib.request
import zipfile
from pathlib import Path

from packaging.requirements import Requirement  # comes with PyInstaller

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
PINS = json.loads((HERE / "engine.json").read_text(encoding="utf-8"))
SYSTEM = {"linux": "linux", "darwin": "macos", "win32": "windows"}[sys.platform]
# Folder in the package, its pins and the program's name on Windows and Linux.
ENGINES = (
    ("engine", PINS, "snapmaker-orca"),
    ("engine-bambu", PINS["bambu"], "orca-slicer"),
)
# Linux libraries every desktop has and that must match its graphics drivers and C library.
# Follows https://github.com/AppImageCommunity/pkg2appimage/blob/master/excludelist
HOST_LIBRARIES = (
    "ld-linux", "libc.so", "libm.so", "libdl.so", "libpthread.so", "librt.so",
    "libresolv.so", "libutil.so", "libanl.so", "libnsl.so", "libstdc++.so", "libgcc_s.so",
    "libGL.so", "libGLX.so", "libGLdispatch.so", "libOpenGL.so", "libEGL.so", "libdrm.so",
    "libgbm.so", "libX11.so", "libX11-xcb.so", "libxcb.so", "libxcb-dri", "libwayland-",
    "libfontconfig.so", "libfreetype.so", "libharfbuzz.so", "libfribidi.so", "libexpat.so",
    "libz.so", "libasound.so", "libcom_err.so", "libgpg-error.so", "libICE.so", "libSM.so",
    "libusb-1.0.so", "libuuid.so",
)  # fmt: skip


def run(*command: object, **options) -> str:
    print("+", *command, flush=True)
    return subprocess.run([str(part) for part in command], check=True, **options).stdout


def fetch(url: str, sha256: str, target: Path) -> Path:
    """Download url to target unless it is there, and insist on the pinned contents."""
    if not target.is_file():
        print(f"downloading {url}", flush=True)
        partial = target.with_name(target.name + ".part")
        with urllib.request.urlopen(url) as response, partial.open("wb") as file:
            shutil.copyfileobj(response, file, 1 << 20)
        partial.replace(target)
    with target.open("rb") as file:
        found = hashlib.file_digest(file, "sha256").hexdigest()
    if found != sha256:
        target.unlink()
        raise SystemExit(f"{target.name}: SHA-256 is {found}, expected {sha256}")
    return target


def fetch_engine(cache: Path, pins: dict) -> Path:
    asset = pins["assets"][SYSTEM]
    return fetch(pins["base_url"] + asset["name"], asset["sha256"], cache / asset["name"])


# Engine


def unpack_engine(archive: Path, target: Path, scratch: Path, name: str) -> None:
    if SYSTEM == "windows":
        with zipfile.ZipFile(archive) as packed:
            packed.extractall(scratch)
        [program] = scratch.rglob(f"{name}.exe")
        shutil.move(program.parent, target)
    elif SYSTEM == "macos":
        mount = scratch / "mount"
        mount.mkdir()
        run("hdiutil", "attach", "-nobrowse", "-readonly", "-mountpoint", mount, archive,
            input="y\n", text=True)
        try:
            [app] = mount.glob("*.app")
            target.mkdir()
            run("ditto", app, target / app.name)  # keeps the signature and symlinks
        finally:
            run("hdiutil", "detach", mount)
    else:
        archive.chmod(0o755)
        run(archive.resolve(), "--appimage-extract", cwd=scratch, stdout=subprocess.DEVNULL)
        shutil.move(scratch / "squashfs-root", target)
        target.chmod(0o755)  # extraction leaves folders readable by their owner only
        for folder in target.rglob("*"):
            if folder.is_dir() and not folder.is_symlink():
                folder.chmod(0o755)
        bundle_libraries(target, name)


def linked_libraries(program: Path, search: Path | str) -> dict[str, Path]:
    listing = run("ldd", program, capture_output=True, text=True,
                  env=os.environ | {"LD_LIBRARY_PATH": str(search)})
    found, missing = {}, []
    for line in listing.splitlines():
        name, arrow, rest = line.strip().partition(" => ")
        if not arrow:
            continue
        if rest.startswith("not found"):
            missing.append(name)
        else:
            found[name] = Path(rest.split(" (")[0])
    if missing:
        raise SystemExit(f"install these on the build machine first: {', '.join(missing)}")
    return found


def engine_search(engine: Path) -> str:
    """Where an engine looks for its own libraries."""
    return f"{engine}/bin:{engine}/lib:{engine}/lib/orca-runtime"


def bundle_libraries(engine: Path, name: str) -> None:
    """Orca's AppImage expects GTK, WebKit and more from the system; ship them instead."""
    libraries = engine / "lib"
    search = engine_search(engine)  # before the libraries are copied in
    libraries.mkdir(exist_ok=True)
    for library, path in linked_libraries(engine / "bin" / name, search).items():
        # orca-runtime is Orca's fallback folder, which its launcher does not always search,
        # so what is found there is copied like a system library.
        own = path.is_relative_to(engine) and "orca-runtime" not in path.parts
        if own or library.startswith(HOST_LIBRARIES):
            continue
        shutil.copy2(path.resolve(), libraries / library)
    (engine / "AppRun").rename(engine / "AppRun.orca")
    shutil.copy(HERE / "linux/engine-AppRun", engine / "AppRun")
    (engine / "AppRun").chmod(0o755)


def check_self_contained(app: Path) -> None:
    """Fail if anything needs a library that is neither packaged nor on every desktop."""
    inside = app / "_internal"
    engines = [(app / folder, name) for folder, _, name in ENGINES]
    groups = (
        *(
            (engine_search(engine),
             [engine / "bin" / name, *(f for f in engine.glob("lib/**/*") if f.is_file())])
            for engine, name in engines
        ),
        (f"{inside}:{inside}/PySide6:{inside}/shiboken6:{inside}/PySide6/Qt/lib",
         [app / "fleetslice-gui", *inside.rglob("*.so*")]),
    )  # fmt: skip
    problems = set()
    for search, files in groups:
        for file in files:
            for name, path in linked_libraries(file, search).items():
                if not (path.resolve().is_relative_to(app) or name.startswith(HOST_LIBRARIES)):
                    problems.add(f"{name} (needed by {file.name})")
    if problems:
        raise SystemExit("not packaged: " + ", ".join(sorted(problems)))


# Licences


def python_licence() -> Path:
    base = Path(sys.base_prefix)
    version = f"python{sys.version_info.major}.{sys.version_info.minor}"
    for candidate in (base / "LICENSE.txt", base / "lib" / version / "LICENSE.txt"):
        if candidate.is_file():
            return candidate
    raise SystemExit("cannot find Python's licence")


def system_copyrights(names: list[str], target: Path) -> list[str]:
    """Copy the Debian/Ubuntu copyright of each bundled system library; list their sources."""
    cache = run("ldconfig" if shutil.which("ldconfig") else "/sbin/ldconfig", "-p",
                capture_output=True, text=True)
    known = {}
    for line in cache.splitlines():
        name, arrow, path = line.strip().partition(" => ")
        if arrow and "x86-64" in name:
            known[name.split()[0]] = Path(path)
    sources = {}
    for name in names:
        if name not in known:
            continue  # came from a Python package, whose licence is copied separately
        real = known[name].resolve()
        owner = subprocess.run(["dpkg", "-S", f"*/{real.name}"], capture_output=True, text=True)
        if owner.returncode != 0:
            raise SystemExit(f"no package owns {real}, so its licence is unknown")
        package = owner.stdout.split(":")[0].split(",")[0]
        copyright_file = Path("/usr/share/doc") / package / "copyright"
        target.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(copyright_file, target / f"{package}.txt")
        source, version = run("dpkg-query", "-W", "-f=${source:Package}\t${source:Version}",
                              f"{package}:amd64", capture_output=True, text=True).split("\t")
        sources[source] = version
    # The copyright files refer to these instead of repeating them.
    common = Path("/usr/share/common-licenses")
    if sources and common.is_dir():
        shutil.copytree(common, target / "common-licenses", dirs_exist_ok=True)
    return [f"{s} {v}: https://launchpad.net/ubuntu/+source/{s}/{v}"
            for s, v in sorted(sources.items())]


def shipped_packages() -> list[str]:
    """Everything Fleetslice needs to run here, and PyInstaller, whose loader is in the package."""
    found, waiting = ["pyinstaller"], ["fleetslice"]
    while waiting:
        for line in importlib.metadata.requires(waiting.pop()) or []:
            needed = Requirement(line)
            if needed.marker and not needed.marker.evaluate({"extra": ""}):
                continue
            if needed.name not in found:
                found.append(needed.name)
                waiting.append(needed.name)
    return found


def write_licences(folder: Path, system_libraries: list[str], version: str) -> None:
    folder.mkdir(parents=True)
    for text in (HERE / "licenses").glob("*.txt"):
        shutil.copy(text, folder / text.name)
    shutil.copyfile(python_licence(), folder / "Python-LICENSE.txt")
    versions = {}
    for name in shipped_packages():
        package = importlib.metadata.distribution(name)
        versions[package.metadata["Name"]] = package.version
        for file in package.files or []:
            wanted = file.name.upper().startswith(("LICENSE", "LICENCE", "COPYING", "NOTICE"))
            wanted = wanted or "licenses" in file.parts
            if wanted and file.suffix not in (".py", ".pyc") and file.locate().is_file():
                flat = "_".join(p for p in file.parts if p not in ("..", "licenses"))
                (folder / "python-packages").mkdir(exist_ok=True)
                shutil.copyfile(file.locate(), folder / "python-packages" / flat)

    orca, qt = PINS["version"], versions["PySide6_Essentials"]
    bambu = PINS["bambu"]["version"]
    python = platform.python_version()
    lines = [
        f"Fleetslice {version}: what is in this package",
        "",
        "Fleetslice (https://github.com/VenceeM/fleetslice) carries no licence of its own at",
        "present. The other programs here keep their own licences, found in this folder.",
        "Fleetslice is an independent project, not made or endorsed by Snapmaker or OrcaSlicer.",
        "",
        f"Snapmaker Orca {orca}: GNU AGPL 3.0 (AGPL-3.0.txt)",
        "  An unmodified official build, run by Fleetslice as a separate program.",
        "  On Linux, system libraries and a start script are added beside it.",
        f"  Source: https://github.com/Snapmaker/OrcaSlicer/tree/v{orca}",
        f"  Source archive: https://github.com/Snapmaker/OrcaSlicer/archive/refs/tags/v{orca}.tar.gz",
        f"  Commit: {PINS['commit']}",
        f"  Official release: https://github.com/Snapmaker/OrcaSlicer/releases/tag/v{orca}",
        "",
        f"OrcaSlicer {bambu}, used for Bambu Lab printers: GNU AGPL 3.0 (AGPL-3.0.txt)",
        "  An unmodified official build, run by Fleetslice as a separate program.",
        "  On Linux, system libraries and a start script are added beside it.",
        f"  Source: https://github.com/OrcaSlicer/OrcaSlicer/tree/v{bambu}",
        "  Source archive: "
        f"https://github.com/OrcaSlicer/OrcaSlicer/archive/refs/tags/v{bambu}.tar.gz",
        f"  Official release: https://github.com/OrcaSlicer/OrcaSlicer/releases/tag/v{bambu}",
        "",
        f"Qt {qt}, PySide6 and Shiboken {qt}: GNU LGPL 3.0 (LGPL-3.0.txt, GPL-3.0.txt)",
        "  Shipped as separate library files, which you may replace with your own builds.",
        f"  Qt source: https://download.qt.io/official_releases/qt/{qt.rsplit('.', 1)[0]}/{qt}/",
        f"  PySide source: https://code.qt.io/cgit/pyside/pyside-setup.git/tag/?h=v{qt}",
        "",
        f"Python {python}: PSF licence (Python-LICENSE.txt)",
        f"  Source: https://www.python.org/ftp/python/{python}/",
        "  Build recipes: https://github.com/astral-sh/python-build-standalone",
        "",
        "Python packages (licences in python-packages/):",
        *(f"  {n} {v}: https://pypi.org/project/{n}/{v}/" for n, v in versions.items()),
        "  PyInstaller's licence lets the programs it builds be distributed under any terms.",
    ]
    if SYSTEM == "linux":
        sources = system_copyrights(system_libraries, folder / "system-libraries")
        lines += [
            "",
            "AppImage runtime: MIT licence, https://github.com/AppImage/type2-runtime",
            "",
            "Ubuntu libraries (copyright files in system-libraries/), with their sources:",
            *(f"  {line}" for line in sources),
        ]
    (folder / "NOTICE.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")


# Packages


def make_icon(work: Path) -> Path:
    """The icon in the form this system wants, drawn from icon.svg."""
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from PySide6.QtGui import QGuiApplication, QImage

    application = QGuiApplication.instance() or QGuiApplication([])
    image = QImage(str(HERE / "icon.svg"))
    assert application and not image.isNull(), "icon.svg could not be read"
    png = work / "fleetslice.png"
    assert image.save(str(png))
    if SYSTEM == "windows":
        icon = work / "fleetslice.ico"
        assert image.save(str(icon))
        return icon
    if SYSTEM == "macos":
        icon = work / "fleetslice.icns"
        run("sips", "-s", "format", "icns", png, "--out", icon)
        return icon
    return png


def freeze(work: Path, version: str, icon: Path) -> Path:
    environment = os.environ | {"FLEETSLICE_VERSION": version}
    if SYSTEM != "linux":
        environment["FLEETSLICE_ICON"] = str(icon)
    run(sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean",
        "--distpath", work / "dist", "--workpath", work / "build", HERE / "fleetslice.spec",
        env=environment)
    return work / "dist" / ("Fleetslice.app" if SYSTEM == "macos" else "fleetslice")


def package_linux(app: Path, work: Path, out: Path, name: str) -> Path:
    appdir = work / "Fleetslice.AppDir"
    appdir.mkdir()
    shutil.move(app, appdir / "app")
    shutil.copy(HERE / "linux/AppRun", appdir / "AppRun")
    (appdir / "AppRun").chmod(0o755)
    shutil.copy(HERE / "linux/fleetslice.desktop", appdir)
    shutil.copy(HERE / "icon.svg", appdir / "fleetslice.svg")
    cache = work.parent / "cache"
    tool = fetch(PINS["appimagetool"]["url"], PINS["appimagetool"]["sha256"],
                 cache / "appimagetool")
    runtime = fetch(PINS["appimage_runtime"]["url"], PINS["appimage_runtime"]["sha256"],
                    cache / "appimage-runtime")
    tool.chmod(0o755)
    run(tool, "--appimage-extract-and-run", "--runtime-file", runtime, "--no-appstream",
        appdir, out / f"{name}.AppImage", env=os.environ | {"ARCH": "x86_64"})
    return appdir / "AppRun"


def package_macos(app: Path, work: Path, out: Path, name: str) -> Path:
    # Adding the engine broke the seal. Sign ad hoc, leaving Orca's own signature alone.
    run("codesign", "--force", "--sign", "-", app)
    run("codesign", "--verify", "--strict", app)
    staging = work / "dmg"
    staging.mkdir()
    run("ditto", app, staging / app.name)
    (staging / "Applications").symlink_to("/Applications")
    shutil.copy(app / "Contents/Resources/licenses/NOTICE.txt", staging / "NOTICE.txt")
    run("hdiutil", "create", "-volname", "Fleetslice", "-srcfolder", staging, "-format", "UDZO",
        "-ov", out / f"{name}.dmg")
    return app / "Contents/MacOS/fleetslice-gui"


def package_windows(app: Path, out: Path, name: str, version: str, icon: Path) -> Path:
    compiler = shutil.which("iscc") or r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe"
    run(compiler, f"/DAppVersion={version}", f"/DSource={app}", f"/DOutput={out}",
        f"/DName={name}-setup", f"/DIcon={icon}", HERE / "windows/installer.iss")
    return app / "fleetslice-gui.exe"


def main() -> None:
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    arguments = argparse.ArgumentParser(description=__doc__)
    arguments.add_argument("--version", default=project["version"])
    arguments.add_argument("--work", type=Path, default=ROOT / "dist/package")
    options = arguments.parse_args()

    base = options.work.resolve()
    cache, out, work = base / "cache", base / "out", base / "work"
    shutil.rmtree(work, ignore_errors=True)
    for folder in (cache, out, work):
        folder.mkdir(parents=True, exist_ok=True)
    machine = platform.machine().lower()
    machine = {"amd64": "x64" if SYSTEM == "windows" else "x86_64"}.get(machine, machine)
    name = f"Fleetslice-{options.version}-{SYSTEM}-{machine}"

    archives = [(folder, fetch_engine(cache, pins), name) for folder, pins, name in ENGINES]
    icon = make_icon(work)
    app = freeze(work, options.version, icon)
    inside = app / "Contents/Resources" if SYSTEM == "macos" else app
    for folder, archive, program_name in archives:
        scratch = work / "unpack"
        scratch.mkdir()
        unpack_engine(archive, inside / folder, scratch, program_name)
        if scratch.exists():  # on Windows the whole folder may have been moved
            shutil.rmtree(scratch)
    if SYSTEM == "linux":
        check_self_contained(app)

    system_libraries = []
    if SYSTEM == "linux":
        system_libraries = sorted(
            {p.name for folder, _, _ in ENGINES for p in (app / folder / "lib").iterdir()
             if p.is_file()}
        )
        system_libraries += [p.name for p in (app / "_internal").glob("*.so*")]
    write_licences(inside / "licenses", system_libraries, options.version)

    if SYSTEM == "linux":
        program = package_linux(app, work, out, name)
    elif SYSTEM == "macos":
        program = package_macos(app, work, out, name)
    else:
        program = package_windows(app, out, name, options.version, icon)
    for built in sorted(out.iterdir()):
        print(f"built {built} ({built.stat().st_size / 1e6:.0f} MB)")
    print(f"package program: {program}")


if __name__ == "__main__":
    main()
