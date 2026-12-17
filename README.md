# Fleetslice

**Slice for the Snapmaker U1 or a Bambu Lab A1 mini, P1S or P2S, then run your printers from one
place.**

Fleetslice is a desktop slicer with a multi-printer dashboard and print queue. It uses
[Snapmaker Orca](https://github.com/Snapmaker/OrcaSlicer) as its slicing engine, so the slicing
is Orca's. For Bambu Lab printers it uses [OrcaSlicer](https://github.com/OrcaSlicer/OrcaSlicer),
with one filament per print. What Fleetslice adds is what happens around it.

> [!WARNING]
> **Early software.** It has not been printed with or tried on a real printer. All printer features
> were tested only against simulated printers. Check every preview, and stay with your printer for
> the first prints.

![Layer preview coloured by toolhead](docs/images/preview.png)

## Why Fleetslice

| | What it does for you |
|---|---|
| **One queue, many printers** | Add a job with copies and priority. It goes to a free printer with a matching model, nozzle and filament. |
| **Mixed brands** | Moonraker/Klipper (including the U1), OctoPrint and PrusaLink on the same dashboard. |
| **Guarded auto-start** | A queued print starts only after you confirm the bed is clear, so it does not print onto a finished part. |
| **Hands-off files** | Watch a folder and upload new G-code, or batch-slice STL files from the command line. |
| **U1 ready** | Opens with U1 profiles selected, with all four toolheads in view. |

### What makes Fleetslice different

Fleetslice slices with Snapmaker Orca's engine and adds what you need to run several printers: a
job queue that matches each print to a suitable printer, guarded auto-start and folder automation.

**Not available yet:** painted supports and seams, adaptive layer height, vase mode, cut
connectors, custom G-code and Full Spectrum colour mixing.

## Features

**Prepare**
- STL, OBJ and 3MF files, several objects per plate
- Move, rotate, scale, mirror, lay flat, duplicate, auto-arrange, undo and redo
- Cut a model at any height or side-to-side plane into closed parts
- Repair simple mesh faults and auto-orient a model, both undoable
- Paint colours with a brush, fill or height range
- Normal or tree supports, with a separate toolhead for the contact layer
- Warnings for overhangs, poor bed grip, open meshes and material mismatches

**Settings**
- About 180 process settings in Quality, Strength, Speed, Support and Others tabs, with search, a
  simple/advanced switch, changed values highlighted and one-click reset
- Own settings for a single object
- Per toolhead: temperatures, flow ratio, pressure advance, volumetric limit and fans
- Values are held to the printer's and filament's limits; no custom G-code is accepted

![The settings editor](docs/images/settings.png)

![Painting a model with the brush](docs/images/paint.png)

**Preview**
- Layer by layer, coloured by feature, toolhead or speed
- Estimated time, filament per toolhead and cost

**Printers**
- Progress, temperatures, loaded filament and camera where the printer provides them
- Pause, resume and cancel
- Uploading never starts a print
- Filament spools with estimated weight left, and print statistics

![Dashboard with three simulated printers](docs/images/dashboard.png)

**Also:** saved presets and projects, and a temperature tower for tuning filament.

## Install

Download the installer for your system from
**[Releases](https://github.com/VenceeM/fleetslice/releases)**. Snapmaker Orca and OrcaSlicer are
included.

| System | File |
|---|---|
| Windows 10/11, 64-bit | `...-windows-x64-setup.exe` |
| macOS 13+, Apple silicon | `...-macos-arm64.dmg` |
| macOS 13+, Intel | `...-macos-x86_64.dmg` |
| Linux x86_64 (Ubuntu 24.04 or newer) | `...-linux-x86_64.AppImage` |

The installers are not signed, so your system will warn you. The release page explains how to
open them.

### Run from source

You need [Git](https://git-scm.com/), [uv](https://docs.astral.sh/uv/) and
[Snapmaker Orca](https://github.com/Snapmaker/OrcaSlicer/releases) (tested with 2.4.2).

```bash
git clone https://github.com/VenceeM/fleetslice.git
cd fleetslice
uv run fleetslice-gui
```

For Bambu Lab printers you also need
[OrcaSlicer 2.4.2](https://github.com/OrcaSlicer/OrcaSlicer/releases/tag/v2.4.2); see the
[guide](docs/GUIDE.md#slicing-for-bambu-lab-printers).

If Fleetslice does not find Orca, click **Locate Orca…**. With the Linux AppImage of Orca, unpack
it first:

```bash
mkdir -p ~/.local/share/fleetslice/engine && cd ~/.local/share/fleetslice/engine
/path/to/Snapmaker_Orca.AppImage --appimage-extract
```

## Your first slice

1. **Add** a model, or drag it onto the window.
2. Pick the filament for each toolhead. The U1 is already selected.
3. Click **Slice plate** and check the **Preview**.
4. Click **Export G-code**, or open **Device** to send it to a printer.

## Auto-start safety

A queued print starts only when **all** of these are true:

1. Auto-start is on for that printer (it is off by default).
2. You pressed **Bed is clear** after its last print. It expires after 12 hours.
3. The dispatcher is running and the printer reports that it is idle.

Fleetslice cannot see your bed, so that confirmation is yours to get right. Keep printers on your
local network; use a VPN for access from elsewhere.

## Status

| Platform | State |
|---|---|
| Linux (Wayland) | Window and slicing tried |
| Windows, macOS | Untested; CI runs the automated tests only |
| Real printers | Untested |

See the **[full guide](docs/GUIDE.md)** for every feature, the command line and all known limits.

## Develop

```bash
uv run pytest
uv run ruff check
```

To add a printer brand, write a module in `src/fleetslice/connectors/` and register it in
`CONNECTORS`.

Fleetslice is an independent project, not made or endorsed by Snapmaker or the OrcaSlicer team.
