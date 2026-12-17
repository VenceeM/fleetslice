# printbridge

Send sliced files to 3D printers from Linux, Windows or macOS. Slice in
Snapmaker Orca or OrcaSlicer, then use this to move the file to a printer.

Supported: Klipper printers running Moonraker (including the Snapmaker U1).

## Slicer window

    uv run printbridge-gui

Open or drop an STL, set printer, plate, filaments and process, slice, check the
layer preview, and export the G-code. Defaults are for the Snapmaker U1.
It needs an installed [Snapmaker Orca](https://github.com/Snapmaker/OrcaSlicer/releases)
for the slicing itself; use "Locate Orca…" if it is not found. Nothing is sent to a printer.

## Command line

Install [uv](https://docs.astral.sh/uv/), then from this folder:

    uv run printbridge add u1 192.168.1.50
    uv run printbridge status u1
    uv run printbridge upload u1 model.gcode

`upload` stores the file and does not start a print. Printers are reached over
your local network without a password, so do not expose them to the internet.

## Develop

    uv run pytest
    uv run ruff check

A new printer brand is one module in `src/printbridge/connectors/` that
implements `Connector`, plus an entry in `CONNECTORS`.
