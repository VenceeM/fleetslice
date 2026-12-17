# printbridge

A slicer for the Snapmaker U1, with a dashboard and print queue for several printers. A print is
only ever started by the queue, and only under the rules below.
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
- Paint toolheads onto objects (P): brush with a chosen radius, flood fill up to sharp edges,
  height range, erase. Each stroke is one undo step, and projects keep the painting.
- Support: type, threshold angle, and the toolheads for the support body and its interface. An
  interface in a material the model does not use (say PETG under PLA) touches the model and is
  solid; otherwise a 0.2 mm gap is left so that it comes off. "Whichever is loaded" is replaced by
  the first model toolhead when the print uses more than one material, so support is not printed
  in a mix of them.
- Printer, plate, filament per toolhead, process preset, and the most used process settings.
  Changed settings are coloured.
- Warnings under the view: objects off the bed or overlapping, open meshes, overhangs without
  support, poor bed adhesion, and plate or material mismatches. Some offer a one-click fix.

**Preview**

- Colour by feature, toolhead or commanded speed; hide individual features or toolheads.
- Layer range slider, or one layer at a time, with its height and estimated time.
- Tool changes, grams per toolhead, and cost from prices you enter.

**Device**

- Save Moonraker (including the U1), OctoPrint or PrusaLink printers, each with its model, nozzle
  size and loaded filament. Saving a new or changed connection needs the printer to answer.
- A card per printer: state, progress, time left, temperatures, filament per toolhead, a camera
  picture on request, pause, resume and cancel.
- Upload the sliced G-code after a confirmation. **Uploading never starts a print.** An existing
  file is only replaced after a second confirmation.
- Watch a folder and upload new G-code from it until you stop.
- Nothing is contacted by opening the window or the tab. A printer is contacted when you press a
  button for it, and repeatedly only after you start monitoring, the dispatcher or a folder watch.

**Print queue**

Queue the sliced plate or G-code files with a number of copies and a priority. The dispatcher,
off when the window opens, uploads each copy to an idle printer whose model, nozzle and material
(optionally colour) match. The queue shows why a job is waiting, asks you about anything it cannot
tell, and keeps a history.

A queued print is **started** only if all of this holds:

1. You turned on "Auto-start" for that printer (off by default).
2. You pressed "Bed is clear…" for it after its last print. Each start uses this up.
3. The dispatcher is running, and the printer is idle when asked again just before starting.

A start whose outcome is unknown is never repeated. Changing a printer's address turns auto-start
off. A "Bed is clear" lapses after 12 hours. Everyone who can use this computer account can use
these controls.

Toolhead materials, nozzle and printer model come from the G-code. You can fill in what a file
leaves out, not override what it says.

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
- **No real printer has been contacted** by the tests. The connectors, dashboard and queue were
  tried only against stand-ins on this computer that follow the documented APIs. Starting, pausing,
  cancelling, the camera and the filament report have never met real hardware.
- The bed is never checked by the software. It relies on your "Bed is clear".
- A print made by other means after "Bed is clear" is noticed from what the printer says about
  its last print. PrusaLink, OctoPrint and Klipper without print history can end up saying the
  same as before (after a restart, or once the finished print is dismissed). Press "Bed is clear"
  only just before you expect to print, or keep auto-start off.
- Save each printer once. The same printer under two addresses (IP and host name, or two ports)
  is not recognised as one; it then relies on the printer refusing a start while it is printing.
- The queue checks material, nozzle and model names. It does not check temperatures or whether
  G-code given those names really suits the printer.
- The queue only follows prints while the dispatcher (window or command line) runs, and only one
  dispatcher can run at a time. Closing the window stops it.
- Painted G-code was checked by reading it, not printed. On meshes of a few hundred thousand
  triangles brush strokes lag, and a fast stroke can leave gaps.
- Only tried on Linux (Wayland) with Snapmaker Orca 2.4.2 and the U1 0.4 mm profiles. Windows
  and macOS run the automated tests in CI only; the window and engine lookup are untested there.
  Other printers and nozzle sizes offered in the list are untested.
- Print time, filament weight and cost are estimates. Layer times ignore acceleration and heating
  waits. Cost assumes the average power draw you enter.
- The prime tower area is an estimate of where the engine will build it.
- The overhang and adhesion warnings are simple geometric rules and can be wrong both ways.
- Only the process settings shown can be edited; there is no per-object process setting, painting
  of where support goes, cutting or mesh repair. Do those in Orca.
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
    uv run printbridge fleet
    uv run printbridge queue list
    uv run printbridge dispatch

`add` also takes `--kind octoprint` or `--kind prusalink`. Secrets are asked for, or read from
`PRINTBRIDGE_API_KEY` or `PRINTBRIDGE_PASSWORD`, never taken as arguments. They are stored in
your user config folder, readable only by you on Linux and macOS. Traffic to printers is plain
HTTP unless you give an `https://` address, so keep printers off the internet.

## Develop

    uv run pytest
    uv run ruff check

A new printer brand is one module in `src/printbridge/connectors/` that implements `Connector`,
plus an entry in `CONNECTORS`. The window lives in `src/printbridge/gui/`.
