# Fleetslice guide

The full reference. For a quick start, see the [README](../README.md).

## First start

On the first start a short setup asks for your printer, filament, simple mode and theme, and says
whether the slicing programs were found. Nothing is searched for or contacted. Open it again with
**Help ▸ Setup**; **Help ▸ Getting started** repeats the steps.

- **Simple mode** (View menu, Ctrl+M) shows layer height, walls, infill, support and brim only.
  Anything you have changed stays visible, so nothing hidden alters a print unnoticed.
- **Light theme** is in the View menu.
- **File ▸ Open recent**, and the empty plate, list files opened lately.
- Hold the pointer over a greyed-out button to see why. The bottom line says why the plate cannot
  be sliced, shows progress and Cancel while slicing, and offers **Details…** after an error.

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

- Repair (R, or the button beside the open-mesh warning): removes empty and duplicate faces, turns
  faces outwards and closes holes, then lists what it did. Very large holes, flat sheets and edges
  shared by more than two faces are left and reported. Undo brings the old shape back. A repaired
  model is kept as a new file in your config folder, which saved projects refer to.
- Auto-orient (T): turns the selected model for less support and more contact with the bed, and
  says what changed. It is an estimate from the shape; bridges and strength are not considered.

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
- Print files that ask for a picture get one, shown by printers that support it. It uses each
  object's toolhead colour, not painting. If it cannot be added you are told; the file still prints.

**Device**

- Save Moonraker (including the U1), OctoPrint, PrusaLink or Bambu Lab printers, each with its
  model, nozzle size and loaded filament. Saving a new or changed connection needs the printer to answer.
- A card per printer: state, progress, time left, temperatures, filament per toolhead, a camera
  picture on request, pause, resume and cancel.
- Upload the sliced G-code after a confirmation. **Uploading never starts a print.** An existing
  file is only replaced after a second confirmation.
- Watch a folder and upload new G-code from it until you stop.
- Nothing is contacted by opening the window or the tab. A printer is contacted when you press a
  button for it, and repeatedly only after you start monitoring, the dispatcher or a folder watch.

**Spools and statistics** (tabs on the Device page, also in the View menu)

- Add a spool with its material, weight and price, and say which printer and toolhead it is in.
  Finished queued prints take their estimated filament off; failed ones take nothing off.
- With "Hold queued prints a spool cannot finish" on (the default), the queue does not send a job
  to, or start it on, a printer whose loaded spool has too little, and says why. Toolheads without
  a spool are not checked.
- Statistics count the prints the queue has finished: outcomes, hours, grams and estimated cost.
  Prints started any other way are not counted.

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

## Slicing for Bambu Lab printers

The A1 mini, P1S and P2S (0.2, 0.4, 0.6 and 0.8 mm nozzles) are sliced with
[OrcaSlicer](https://github.com/OrcaSlicer/OrcaSlicer/releases/tag/v2.4.2) 2.4.2, because
Snapmaker Orca has no P2S profile and cannot slice for the A1 mini. The installers include it.
From source, install it, or point `FLEETSLICE_BAMBU_ORCA` at its program; with the Linux AppImage,
unpack it in `~/.local/share/fleetslice/engine-bambu` as for Snapmaker Orca. It also needs
`libopengl0` and `libglu1-mesa`. OrcaSlicer 2.5 is not supported yet.

Choosing one of these printers changes what the window offers:

- Its own bed size, plates, process and filament profiles. On the P1S the front left corner is
  kept clear.
- **One filament per print.** Painting, toolhead choices, support toolheads and the prime tower
  are hidden; colours saved on objects are ignored for these printers, not removed.
- No temperature tower.
- The sliced file is `name.gcode.3mf`, which **Export G-code** saves and the printer takes. It
  holds one plate, `Metadata/plate_1.gcode`.

## Bambu Lab printers (A1 mini, P1S, P2S)

On the printer:

1. Turn on **LAN Only** mode, then **Developer Mode** inside the same network settings.
2. Note the IP address, the access code shown there, and the serial number.
3. Insert the memory card (A1 mini, P1S) or USB drive (P2S). For the A1 mini and P1S camera,
   turn on LAN Only Liveview if your firmware has that switch.

Then choose **Add printer…**, kind `bambu`, or:

    uv run fleetslice add a1 192.168.1.60 --kind bambu --serial SERIAL --model "Bambu Lab A1 mini"

**What this changes on the printer.** LAN Only disconnects it from Bambu's cloud: Bambu Handy and
remote access stop working. Developer Mode lets any program on your network that has the access
code control the printer, without Bambu's authorization check. Use it only on a network you
trust, and turn both off to go back. Without Developer Mode, expect the status to be readable at
most; starting, pausing and cancelling are refused.

- Files must be `.gcode.3mf` with one plate, sliced for that model.
- **Toolhead 1 to 4 are AMS slots 1 to 4** (more for more AMS units); without an AMS, toolhead 1
  is the external spool. Filament 1 of a file prints from slot 1, and so on. With an AMS
  attached the external spool is not used. Fleetslice slices one filament for these printers, so
  its own slices print from slot 1: load the material there.
- The connection is encrypted, and the printer's certificate is remembered when you add it. If it
  later differs (another printer at that address, or perhaps after a firmware update), nothing is
  sent; check, then add the printer again or re-type the access code under "Edit…".
- A failed print that still shows an error is not idle. Clear the message on the printer.
- The P2S camera (a video stream) is not supported.
- Starting turns on bed levelling and flow and vibration calibration; timelapse is off.
- **None of this has been tried on a Bambu Lab printer.** Watch the first start.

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
- Only tried on Linux (Wayland), with Snapmaker Orca 2.4.2 for the U1 0.4 mm profiles and
  OrcaSlicer 2.4.2 for the three Bambu Lab printers. For those, each nozzle size was sliced with
  its default profiles and the G-code checked against them; none of it was printed. Windows
  and macOS run the automated tests in CI only; the window and engine lookup are untested there.
  Other Snapmaker printers and U1 nozzle sizes offered in the list are untested.
- Print time, filament weight and cost are estimates. Layer times ignore acceleration and heating
  waits. Cost assumes the average power draw you enter.
- The prime tower area is an estimate of where the engine will build it.
- The overhang and adhesion warnings are simple geometric rules and can be wrong both ways.
- Only the listed settings can be edited. Each was checked to change the G-code of Snapmaker
  Orca 2.4.2 for the U1 0.4 mm profile, not to print well. There is no painting of where support
  or seams go, adaptive layer height, vase mode or cut connectors. Do those in Orca. Mesh repair
  only fixes simple faults.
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

`add` also takes `--kind octoprint`, `--kind prusalink` or `--kind bambu`. Secrets are asked for,
or read from `FLEETSLICE_API_KEY`, `FLEETSLICE_PASSWORD` or `FLEETSLICE_ACCESS_CODE`, never
taken as arguments. They are stored in
your user config folder, readable only by you on Linux and macOS. Traffic to printers is plain
HTTP unless you give an `https://` address, so keep printers off the internet.

## Develop

    uv run pytest
    uv run ruff check

A new printer brand is one module in `src/fleetslice/connectors/` that implements `Connector`,
plus an entry in `CONNECTORS`. The window lives in `src/fleetslice/gui/`.

## Business window

Open it with **Business** in the top bar (Ctrl+B).

- **Orders:** customer, item, quantity, pieces printed, due date, status, price and payments.
  Overdue dates are red. Printed counts are entered by hand; the queue does not update them.
  Kept in `business.json` in the settings folder. Export to CSV for a spreadsheet.
- **Quote:** set your own rates, add the grams and time of each sliced plate, and save a PDF for
  the customer (it shows no costs or markup). The starting rates are examples.
- **Name batch:** pick a model with a flat top face and paste names. Each gets raised lettering,
  one piece colour to a plate, sized for the selected printer. On the U1 the lettering is painted
  with a second toolhead; on Bambu Lab printers it prints in the piece's colour. Open a plate in
  the main window, choose the filaments there as the plate list says, then slice.

```text
Color: purple
1) Maria
2) Jo
Ben - yellow, black x2
```

## Simulate window

Open it with **Simulate** in the top bar (Ctrl+I). It plays the sliced plate, or any G-code file
you open, on a moving model of a saved printer: the U1 with its four heads, the A1 mini with its
sliding bed. Choose the speed, pause, or drag the slider to any moment.

It is drawn from the file, not from the real printer, and the printer models are drawn after the
makers' pictures, not from their CAD. **Hide case** shows the inside.
Printed lines are drawn at their real width and layer height in the file's filament colours;
**Close-up** looks at the print itself.
Travel moves and heating are not shown. Very big jobs hide the infill of finished layers.

## Plates

The tabs above the 3D view are plates. **+ Add plate** starts another; each is sliced and
exported on its own. Adding an Orca or Bambu project with several plates keeps them apart, along
with its painted supports and part colours. Into an empty window it also brings the file's
filament colours and strength and support settings, and picks the Snapmaker U1 if the file
needs more than one colour.

Each plate keeps its own slice until that plate or the settings change. **Slice all plates**
does the ones that still need it. In **Business → Quote**, **Get grams and time from all plates**
slices them and totals them. Set the quantity yourself: it counts items, not plates.
