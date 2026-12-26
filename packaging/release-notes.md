**Pre-release of early software.** Fleetslice has never printed on, or been tried with, a real
printer. Printer features were tested only against simulated printers. Check every preview, and
stay with your printer for the first prints.

New in 0.4.0:

- **Plates:** several plates in one window, each keeping its own slice, with **Slice all plates**.
  Orca and Bambu projects keep their plates, part colours and painted supports.
- **Business:** orders, quotes totalled over all plates, and named items made from a list.
- **Simulate:** watch a sliced print being built on a model of your printer.

Each download includes Fleetslice, Python, Qt, Snapmaker Orca 2.4.2 and, for Bambu Lab printers,
OrcaSlicer 2.4.2, with their printer profiles. There is nothing else to install.

| System | Download |
|---|---|
| Windows 10 or 11, 64-bit | `...-windows-x64-setup.exe` |
| macOS 13 or later, Apple silicon | `...-macos-arm64.dmg` |
| macOS 13 or later, Intel | `...-macos-x86_64.dmg` |
| Linux x86_64, glibc 2.39 or later (such as Ubuntu 24.04) | `...-linux-x86_64.AppImage` |

The builds are checked automatically by slicing a test cube and starting the window on a CI
machine. Nobody has tried these installers by hand on Windows or macOS.

## The files are not signed

Your system cannot tell who made them, so it will warn you. Go on only if you downloaded the file
from this page and its checksum matches `SHA256SUMS.txt`.

- **Windows:** in "Windows protected your PC", click **More info**, then **Run anyway**.
- **macOS:** drag Fleetslice to Applications and open it. When macOS refuses, open
  **System Settings, Privacy & Security**, and click **Open Anyway**. If it still refuses, or says
  the app is damaged, or slicing fails to start, run this in Terminal:
  `xattr -dr com.apple.quarantine /Applications/Fleetslice.app`
- **Linux:** `chmod +x Fleetslice-*.AppImage`, then run it. If it says it cannot mount the
  AppImage, run it with `--appimage-extract-and-run`. Slicing for Bambu Lab printers also needs
  the system's `libOpenGL.so.0` (on Ubuntu: `sudo apt install libopengl0`).

Check a download with `sha256sum <file>` (Linux), `shasum -a 256 <file>` (macOS) or
`certutil -hashfile <file> SHA256` (Windows).

The command line is `Fleetslice.AppImage cli ...` on Linux, `fleetslice.exe` in the install folder
on Windows, and `Fleetslice.app/Contents/MacOS/fleetslice` on macOS.

## Licences and source

Snapmaker Orca is an unmodified official build under AGPL-3.0; its source is at
<https://github.com/Snapmaker/OrcaSlicer/tree/v2.4.2>
([archive](https://github.com/Snapmaker/OrcaSlicer/archive/refs/tags/v2.4.2.tar.gz)).
OrcaSlicer is an unmodified official build under AGPL-3.0; its source is at
<https://github.com/OrcaSlicer/OrcaSlicer/tree/v2.4.2>
([archive](https://github.com/OrcaSlicer/OrcaSlicer/archive/refs/tags/v2.4.2.tar.gz)).
Qt and PySide6 are under LGPL-3.0. Every download has a `licenses` folder with the licence texts
and a `NOTICE.txt` with the source of each component.

Fleetslice is an independent project, not made or endorsed by Snapmaker or the OrcaSlicer team.
