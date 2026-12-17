# Fleetslice guide

The full reference. For a quick start, see the [README](../README.md).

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
- Printer, plate, filament per toolhead and process preset.
- Cut (C): split the selected object at a height, or left/right or front/back, keeping both parts
  or one. The parts are closed solids, the step can be undone, and projects repeat the cut on the
  original model file. A mesh that is open where it is cut is refused. Painting inside a triangle
  that the cut goes through is lost, and you are told how much.

**Settings**

- Process settings are in Quality, Strength, Speed, Support and Others tabs. Search finds any of
  them by name or description; "Advanced" shows the rest. A changed setting is highlighted and has
  a button to return it to the preset's value. Click a number box before using the mouse wheel.
- Object settings (O, or the Objects tab): give one object its own walls, infill, speeds, layer
  height, supports and so on. Settings that the engine only applies to a whole plate are not
  offered. With a prime tower, every object needs the same layer height and raft.
- Filament settings (the gear beside a toolhead): nozzle and bed temperature, flow ratio,
  pressure advance, maximum volumetric speed and cooling. Nozzle temperature is held to the
  filament profile's range (170 to 300 °C where it gives none), bed to 20 to 110 °C, and a plate
  the filament forbids stays forbidden. Choosing another filament clears them.
- Speeds, accelerations, layer heights and line widths are held to the printer profile's limits.
  Only listed settings are accepted from presets, projects, objects and `slice --set`; custom
  G-code never is.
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

- Named setting presets, including filament changes; the last settings are restored on start.
- Projects (`.fleetslice`) keep the settings, layout, object settings and cuts. They refer to the model files rather than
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
- Only the listed settings can be edited. Each was checked to change the G-code of Snapmaker
  Orca 2.4.2 for the U1 0.4 mm profile, not to print well. There is no painting of where support
  or seams go, adaptive layer height, vase mode, mesh repair or cut connectors. Do those in Orca.
- A setting may need another one before it does anything (ironing speed needs ironing turned on).
  The engine does not check every combination the way Orca's own window does.
- Cutting a very detailed model pauses the window while it works.
- While support is on with an interface toolhead, gap settings you have not changed follow the
  materials rather than the number shown; the note under the settings says what is used.
- Slicing very large meshes pauses the window briefly while the plate is written out.
- The prime tower can be printed faster than a filament's maximum volumetric speed (seen: 20
  against 12 mm³/s for PLA). That is how the engine builds it.
- The U1 start G-code from Snapmaker feeds and calibrates all four toolheads, even for a
  one-colour print.
- Presets and projects keep only the listed settings; anything else in them is ignored.
- Closing the window stops an upload that is still running.

## Command line

    uv run fleetslice add u1 192.168.1.50
    uv run fleetslice list
    uv run fleetslice status u1
    uv run fleetslice upload u1 model.gcode
    uv run fleetslice watch u1 ~/gcode
    uv run fleetslice slice model.stl --out ~/gcode
    uv run fleetslice fleet
    uv run fleetslice queue list
    uv run fleetslice dispatch

`add` also takes `--kind octoprint` or `--kind prusalink`. Secrets are asked for, or read from
`FLEETSLICE_API_KEY` or `FLEETSLICE_PASSWORD`, never taken as arguments. They are stored in
your user config folder, readable only by you on Linux and macOS. Traffic to printers is plain
HTTP unless you give an `https://` address, so keep printers off the internet.

## Develop

    uv run pytest
    uv run ruff check

A new printer brand is one module in `src/fleetslice/connectors/` that implements `Connector`,
plus an entry in `CONNECTORS`. The window lives in `src/fleetslice/gui/`.
