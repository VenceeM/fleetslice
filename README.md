# printbridge

A slicer for the Snapmaker U1, plus a way to send files to your printer without starting them.
Written in Python with PySide6. The slicing itself is done by an installed
[Snapmaker Orca](https://github.com/Snapmaker/OrcaSlicer/releases); printbridge is the window
around it.

    uv run printbridge-gui [model or project files]

Install [uv](https://docs.astral.sh/uv/) first. If Orca is not found, use "Locate Orca…" or set
`PRINTBRIDGE_ORCA` to its program.

## What the window does

**Prepare**

- Add or drop STL, OBJ and 3MF files. Every slice is a whole plate, even with one object.
- Click to select, drag to move. Arrow keys nudge 1 mm (Shift: 10 mm).
- Type position, rotation and scale; mirror; lay flat by clicking a face; duplicate, delete,
  arrange; undo and redo.
- Choose a toolhead for each object. A reserved prime tower area is shown when needed.
- Printer, plate, filament per toolhead, process preset, and the most used process settings.
  Changed settings are coloured.
- Warnings under the view: objects off the bed or overlapping, open meshes, overhangs without
  support, poor bed adhesion, and plate or material mismatches. Some offer a one-click fix.

**Preview**

- Colour by feature, toolhead or commanded speed; hide individual features or toolheads.
- Layer range slider, or one layer at a time, with its height and estimated time.
- Tool changes, grams per toolhead, and cost from prices you enter.

**Device**

- Save Moonraker (including the U1), OctoPrint or PrusaLink printers.
- Ask for status, or upload the sliced G-code after a confirmation. **Uploading never starts a
  print.** An existing file is only replaced after a second confirmation.
- Watch a folder and upload new G-code from it until you stop.
- A printer is contacted only when you press a button, and by a folder watch you started.

**Also**

- Named setting presets; the last settings are restored on start.
- Projects (`.pbproj`) keep the settings and layout. They refer to the model files rather than
  containing them, so keep those files.
- Closing with unsaved changes to the plate asks whether to save them.
- Slicing is refused if a material's bed temperature is 0 °C on the chosen plate.
- Calibration menu: a temperature tower (150 to 300 °C). It is sliced on its own plate; your objects are left
  alone, and what you preview, export and upload is the G-code with the temperatures set.

Press F1 in the window for the keyboard and mouse controls.

Defaults are the U1 with 0.4 mm nozzles: 0.20mm Standard, Generic PLA, Textured PEI Plate.

## Limits and what has not been checked

- **No G-code from this program has been printed.** Check the preview and watch the first layer.
- **No real printer has been contacted** by the tests. The connectors are tested against stand-in
  servers that follow the documented APIs.
- Only tried on Linux (Wayland) with Snapmaker Orca 2.4.2 and the U1 0.4 mm profiles. Windows
  and macOS run the automated tests in CI only; the window and engine lookup are untested there.
  Other printers and nozzle sizes offered in the list are untested.
- Print time, filament weight and cost are estimates. Layer times ignore acceleration and heating
  waits. Cost assumes the average power draw you enter.
- The prime tower area is an estimate of where the engine will build it.
- The overhang and adhesion warnings are simple geometric rules and can be wrong both ways.
- Only the process settings shown can be edited; there is no per-object process setting, support
  painting, cutting or mesh repair. Do those in Orca.
- Slicing very large meshes pauses the window briefly while the plate is written out.
- The prime tower can be printed faster than a filament's maximum volumetric speed (seen: 20
  against 12 mm³/s for PLA). That is how the engine builds it.
- The U1 start G-code from Snapmaker feeds and calibrates all four toolheads, even for a
  one-colour print.
- Presets and projects keep only the settings the window can change.
- Closing the window stops an upload that is still running.

## Command line

    uv run printbridge add u1 192.168.1.50
    uv run printbridge list
    uv run printbridge status u1
    uv run printbridge upload u1 model.gcode
    uv run printbridge watch u1 ~/gcode
    uv run printbridge slice model.stl --out ~/gcode

`add` also takes `--kind octoprint` or `--kind prusalink`. Secrets are asked for, or read from
`PRINTBRIDGE_API_KEY` or `PRINTBRIDGE_PASSWORD`, never taken as arguments. They are stored in
your user config folder, readable only by you on Linux and macOS. Traffic to printers is plain
HTTP unless you give an `https://` address, so keep printers off the internet.

## Develop

    uv run pytest
    uv run ruff check

A new printer brand is one module in `src/printbridge/connectors/` that implements `Connector`,
plus an entry in `CONNECTORS`. The window lives in `src/printbridge/gui/`.
