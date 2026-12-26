"""The Simulate window: a sliced plate being printed on an animated model of a printer."""

from collections.abc import Callable
from pathlib import Path

import numpy as np
import pyqtgraph.opengl as gl
from PySide6.QtCore import QElapsedTimer, Qt, QTimer
from PySide6.QtGui import QColor, QVector3D
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from fleetslice import config, gcode, package, printer_models, simulation
from fleetslice.gui import beads, theme
from fleetslice.gui.preview import duration
from fleetslice.gui.widgets import button, combo, hint
from fleetslice.gui.workers import Workers

SPEEDS = (1, 10, 60, 300, 1000, 5000)  # times real time
_CHUNK = 20_000  # segments per finished piece of the drawing
_BIG = 600_000  # segments above which finished layers are drawn without their insides
_INSIDE = ("Sparse infill", "Internal solid infill", "Inner wall", "Gap infill")
_STEPS = 10_000  # positions of the time slider
_TICK = 33  # ms
_DEFAULT_COLOURS = ("#2E9E4F", "#8E24AA", "#FDD835", "#FFFFFF")

# Lights fixed to the world: one from the front left and above, a weaker one from the right.
_KEY = np.array((-0.45, -0.65, 0.62))
_FILL = np.array((0.80, -0.20, 0.30))


def _shaded(triangles: np.ndarray, colour: tuple, alpha: float = 1.0) -> np.ndarray:
    normals = np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
    normals /= np.maximum(np.linalg.norm(normals, axis=1, keepdims=True), 1e-9)
    light = 0.42 + 0.50 * np.clip(normals @ (_KEY / np.linalg.norm(_KEY)), 0, None)
    light += 0.22 * np.clip(normals @ (_FILL / np.linalg.norm(_FILL)), 0, None)
    light += 0.10 * np.clip(normals[:, 2], 0, None)
    colours = np.full((len(triangles), 4), alpha, np.float32)
    colours[:, :3] = np.clip(np.outer(light, colour), 0, 1)
    return colours


def _mesh_data(triangles: np.ndarray, colour: tuple, alpha: float = 1.0) -> dict:
    return dict(
        vertexes=triangles.reshape(-1, 3),
        faces=np.arange(len(triangles) * 3).reshape(-1, 3),
        faceColors=_shaded(triangles, colour, alpha),
    )


class Scene(gl.GLViewWidget):
    """A printer, and the part of the print made so far."""

    def __init__(self) -> None:
        super().__init__()
        smooth = self.format()
        smooth.setSamples(4)  # soft edges
        self.setFormat(smooth)
        self.setBackgroundColor(theme.VIEW)
        self.see_inside = False
        self._hoses: list[gl.GLMeshItem] = []
        self.setMinimumSize(480, 360)
        self.machine = simulation.machine_for("Snapmaker U1")
        self.timeline: simulation.Timeline | None = None
        self.colours = _DEFAULT_COLOURS
        self._parts: list[tuple[str, object]] = []
        self._chunks: list[beads.Beads] = []  # the finished layers
        self._shown = 0  # entries of _kept drawn in the chunks
        self._kept = np.empty(0, np.intp)  # segments that a finished layer shows
        self._layer: beads.Beads | None = None  # the layer being printed, in full
        self._heights = np.empty(0, np.float32)
        self._rgb = np.empty((16, 3), np.float32)
        self.close_up = False
        self.seconds = 0.0

    def load(self, machine, timeline, colours) -> None:
        self.machine, self.timeline = machine, timeline
        sliced_with = timeline.paths.colours if timeline else ()
        self.colours = tuple(colours) or sliced_with or _DEFAULT_COLOURS
        if self.isValid():  # free the old print from the graphics card
            self.makeCurrent()
            for item in (*self._chunks, self._layer):
                if item:
                    item.release()
        self.clear()
        self._parts, self._chunks, self._shown, self._layer = [], [], 0, None
        # One mesh per assembly, so that moving them stays cheap.
        groups: dict[tuple[str, bool], list] = {}
        for part in machine.parts([self._filament(i) for i in range(4)]):
            if part.group == printer_models.TEXTURE:
                self._add_texture(part)
                continue
            groups.setdefault((part.group, part.alpha < 1), []).append(part)
        # See-through parts go last, so that what is behind them is already drawn.
        for (group, clear), parts in sorted(groups.items(), key=lambda item: item[0][1]):
            data = [_mesh_data(p.triangles, p.colour, p.alpha) for p in parts]
            triangles = sum(len(d["faces"]) for d in data)
            item = gl.GLMeshItem(
                vertexes=np.concatenate([d["vertexes"] for d in data]),
                faces=np.arange(triangles * 3).reshape(-1, 3),
                faceColors=np.concatenate([d["faceColors"] for d in data]),
                smooth=False, glOptions="translucent" if clear else "opaque",
            )
            self.addItem(item)
            self._parts.append((group, item))
        self._hoses = []
        if timeline:
            self._rgb = np.array([self._filament(i) for i in range(16)], np.float32)
            self._heights = timeline.paths.heights()
            kinds = timeline.paths.kinds
            self._kept = np.arange(len(kinds))
            if len(kinds) > _BIG:
                self._kept = self._kept[~np.isin(np.array(kinds), _INSIDE)]
            self._layer = self._beads()
        self.aim()
        self.seek(0.0)

    def aim(self) -> None:
        """Point the camera at the whole printer, or closely at the print."""
        machine = self.machine
        open_frame = machine.motion == "bedslinger"
        middle = machine.height * 0.3 if open_frame else -machine.height * 0.24
        self.opts["center"] = QVector3D(machine.width / 2, machine.depth / 2, middle)
        self.setCameraPosition(
            distance=max(machine.width, machine.depth) * (5.0 if open_frame else 4.9),
            elevation=22, azimuth=-70 if open_frame else -108,
        )
        if self.close_up and self.timeline and len(self.timeline.paths.points):
            points = self.timeline.paths.points
            low, high = points.min(axis=0), points.max(axis=0)
            self._print_middle = (low + high) / 2
            self.setCameraPosition(distance=float(max(high[:2] - low[:2])) * 0.9 + 40,
                                   elevation=38, azimuth=-90)

    def _add_texture(self, part) -> None:
        colours = _shaded(part.triangles, part.colour)
        speckle = np.random.default_rng(7).uniform(0.91, 1.09, len(colours) // 2)
        colours[:, :3] = np.clip(colours[:, :3] * speckle.repeat(2)[:, None], 0, 1)
        item = gl.GLMeshItem(
            vertexes=part.triangles.reshape(-1, 3),
            faces=np.arange(len(part.triangles) * 3).reshape(-1, 3),
            faceColors=colours, smooth=False,
        )
        self.addItem(item)
        self._parts.append(("bed", item))

    def _filament(self, index: int) -> tuple[float, float, float]:
        return QColor(self.colours[index % len(self.colours)]).getRgbF()[:3]

    def seek(self, seconds: float) -> simulation.Moment | None:
        self.seconds = seconds
        if self.timeline:
            moment = self.timeline.at(seconds)
        else:  # no print: show the printer at rest
            moment = simulation.Moment(0, np.zeros(3), 0, 0)
        x, y, z = (float(v) for v in moment.nozzle)
        offsets = self.machine.offsets(x, y, z)
        for group, item in self._parts:
            item.resetTransform()
            if group.startswith("dock"):  # the head in use has left its dock
                item.setVisible(int(group[4:]) != moment.tool)
            elif group == "shell":
                item.setVisible(not self.see_inside)
            else:
                item.setVisible(not (self.close_up and group == "gantry"))  # it hides the print
                item.translate(*offsets[group])
        for index, (triangles, colour) in enumerate(self.machine.hoses((x, y, z), moment.tool)):
            if index == len(self._hoses):
                self._hoses.append(gl.GLMeshItem(smooth=False))
                self.addItem(self._hoses[-1])
            self._hoses[index].setMeshData(**_mesh_data(triangles, colour))
        if self.close_up and self.timeline:  # keep the print in the middle as it moves
            middle = self._print_middle + np.array(offsets["bed"])
            self.opts["center"] = QVector3D(*(float(v) for v in middle))
        self._draw_print(moment, offsets["bed"])
        return moment if self.timeline else None

    def _beads(self) -> beads.Beads:
        item = beads.Beads()
        self.addItem(item)
        return item

    def _rows(self, segments: np.ndarray) -> np.ndarray:
        paths = self.timeline.paths
        vertices = (segments[:, None] * 2 + (0, 1)).ravel()
        return beads.instances(paths.points[vertices], paths.widths[segments],
                               self._heights[segments], self._rgb[paths.tools[segments]])

    def _draw_print(self, moment: simulation.Moment, offset: tuple) -> None:
        if not (self.timeline and self._layer and moment.layer):
            return
        paths = self.timeline.paths
        # Below the current layer: fixed pieces, only the last of which ever changes.
        below = paths.layer_ends[moment.layer - 2] if moment.layer > 1 else 0
        count = int(np.searchsorted(self._kept, below))
        needed = -(-count // _CHUNK)
        while len(self._chunks) < needed:
            self._chunks.append(self._beads())
        if count != self._shown:
            first = min(self._shown, count) // _CHUNK
            for index in range(first, needed):
                part = self._kept[index * _CHUNK : min((index + 1) * _CHUNK, count)]
                self._chunks[index].set_rows(self._rows(part))
            self._shown = count
        for index, item in enumerate(self._chunks):
            item.setVisible(index < needed)  # kept for when time is moved forward again
        # The current layer, its last line reaching as far as the nozzle.
        drawing = moment.done < len(self.timeline.ends)
        current = np.arange(below, moment.done + drawing)
        rows = self._rows(current)
        if drawing and len(rows):
            rows[-1, 3:6] = moment.nozzle
        self._layer.set_rows(rows)
        for item in (*self._chunks, self._layer):
            item.resetTransform()
            item.translate(*offset)


class SimulateWindow(QDialog):
    def __init__(
        self,
        sliced: Callable[[], tuple[gcode.Toolpaths, tuple[str, ...], str] | None],
        selected: Callable[[], str],
        parent: QWidget | None = None,
    ) -> None:
        """sliced gives the last slice's paths, filament colours and file name."""
        super().__init__(parent)
        self.setWindowTitle("Simulate printing")
        self.resize(1000, 720)
        self.sliced, self.selected = sliced, selected
        self.print: tuple | None = None
        self.workers = Workers(self)
        layout = QVBoxLayout(self)

        top = QHBoxLayout()
        self.printer = combo()
        self.printer.setMinimumContentsLength(28)
        top.addWidget(QLabel("Printer"))
        top.addWidget(self.printer)
        top.addWidget(button("Use the sliced plate", self.use_sliced))
        top.addWidget(button("Open G-code…", self.choose))
        top.addStretch()
        layout.addLayout(top)
        self.scene = Scene()
        layout.addWidget(self.scene, 1)

        controls = QHBoxLayout()
        self.play_button = button("▶ Play", self.toggle, "primary")
        self.speed = combo(tuple(f"{speed}×" for speed in SPEEDS))
        self.speed.setCurrentIndex(SPEEDS.index(300))
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(0, _STEPS)
        self.slider.sliderMoved.connect(self._slid)
        self.follow = QCheckBox("Turn view")
        self.inside = QCheckBox("Hide case")
        self.inside.toggled.connect(self._hide_case)
        self.close = QCheckBox("Close-up")
        self.close.toggled.connect(self._close_up)
        controls.addWidget(self.play_button)
        controls.addWidget(self.speed)
        controls.addWidget(self.slider, 1)
        controls.addWidget(self.follow)
        controls.addWidget(self.inside)
        controls.addWidget(self.close)
        layout.addLayout(controls)
        self.info = QLabel()
        layout.addWidget(self.info)
        layout.addWidget(hint(
            "A simulation from the sliced file, on a model drawn after the printer. It is not a "
            "live view of the printer; travel moves and heating are not shown, and big jobs hide "
            "the infill of finished layers."
        ))

        self.timer = QTimer(self, interval=_TICK)
        self.timer.timeout.connect(self._tick)
        self.clock = QElapsedTimer()
        self.printer.currentIndexChanged.connect(lambda _: self._show())

    # What is shown

    def refresh(self) -> None:
        """Called on opening: list the saved printers and take the newest slice."""
        try:
            saved = config.load()
        except (OSError, ValueError, TypeError, KeyError):
            saved = {}
        self.printer.blockSignals(True)
        self.printer.clear()
        for name, printer in saved.items():
            model = simulation.machine_for(printer.model).model if printer.model else "?"
            self.printer.addItem(f"{name} — {model}", printer.model)
        have = {simulation.machine_for(p.model).model for p in saved.values()}
        for model in simulation.MODELS:
            if model not in have:
                self.printer.addItem(model, model)
        wanted = simulation.machine_for(self.selected()).model
        for index in range(self.printer.count()):
            if simulation.machine_for(self.printer.itemData(index)).model == wanted:
                self.printer.setCurrentIndex(index)
                break
        self.printer.blockSignals(False)
        if found := self.sliced():
            self.set_print(*found)
        else:
            self._show()

    def use_sliced(self) -> None:
        if found := self.sliced():
            self.set_print(*found)
        else:
            self.info.setText("Slice a plate first, or open a G-code file.")

    def choose(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Simulate a sliced file", "", "Sliced files (*.gcode *.gcode.3mf)"
        )
        if path:
            self.open(Path(path))

    def open(self, path: Path) -> None:
        self.info.setText(f"Reading {path.name}…")

        def read() -> gcode.Toolpaths:
            if not package.is_package(path):
                return gcode.parse(path.read_text(encoding="utf-8", errors="replace"))
            import tempfile

            with tempfile.TemporaryDirectory() as folder:
                inside = Path(folder) / "plate.gcode"
                package.extract_gcode(path, inside)
                return gcode.parse(inside.read_text(encoding="utf-8", errors="replace"))

        self.workers.run(
            read,
            lambda paths: self.set_print(paths, (), path.name),
            lambda error: self.info.setText(f"Could not read {path.name}: {error}"),
        )

    def set_print(self, paths: gcode.Toolpaths, colours: tuple, name: str) -> None:
        # Worked out once: going through millions of points each frame would stall playing.
        self.extent = paths.points.max(axis=0) if len(paths.points) else np.zeros(3)
        self.last_tool = int(paths.tools.max()) if len(paths.tools) else 0
        self.print = simulation.timeline(paths), colours, name
        self._show()

    def _show(self) -> None:
        self.pause()
        machine = simulation.machine_for(self.printer.currentData())
        timeline, colours = (self.print[0], self.print[1]) if self.print else (None, ())
        self.inside.setEnabled(machine.motion != "bedslinger")  # only those have a case
        self.scene.load(machine, timeline, colours)
        self.slider.setValue(0)
        self._describe(timeline.at(0) if timeline else None)

    def _describe(self, moment: simulation.Moment | None) -> None:
        if not moment:
            self.info.setText("Slice a plate, or open a G-code file, to watch it print.")
            return
        timeline, _, name = self.print
        machine = self.scene.machine
        parts = [
            name,
            f"layer {moment.layer} of {len(timeline.paths.layer_ends)}",
            f"height {moment.nozzle[2]:.2f} mm",
            f"toolhead {moment.tool + 1}",
            f"{duration(self.scene.seconds)} of {duration(timeline.total)}",
        ]
        text = " · ".join(parts)
        x, y, z = self.extent
        if x > machine.width + 1 or y > machine.depth + 1 or z > machine.height + 1:
            text += f"\nThis print is too big for the {machine.model}."
        elif self.last_tool >= machine.heads:
            text += f"\nThis print uses more filaments than the {machine.model} view has."
        self.info.setText(text)

    def _close_up(self, close: bool) -> None:
        self.scene.close_up = close
        self.scene.aim()
        self.scene.seek(self.scene.seconds)

    def _hide_case(self, hidden: bool) -> None:
        self.scene.see_inside = hidden
        self.scene.seek(self.scene.seconds)

    # Playing

    def toggle(self) -> None:
        if self.timer.isActive():
            self.pause()
        elif self.print:
            if self.scene.seconds >= self.print[0].total:
                self.scene.seek(0)
            self.clock.start()
            self.timer.start()
            self.play_button.setText("❚❚ Pause")

    def pause(self) -> None:
        self.timer.stop()
        self.play_button.setText("▶ Play")

    def _tick(self) -> None:
        passed = self.clock.restart() / 1000
        self.advance(passed * SPEEDS[self.speed.currentIndex()])

    def advance(self, seconds: float) -> None:
        total = self.print[0].total
        moment = self.scene.seek(min(self.scene.seconds + seconds, total))
        if self.follow.isChecked():
            self.scene.orbit(0.3, 0)
        self.slider.setValue(round(self.scene.seconds / total * _STEPS) if total else 0)
        self._describe(moment)
        if self.scene.seconds >= total:
            self.pause()

    def _slid(self, value: int) -> None:
        if self.print:
            self._describe(self.scene.seek(value / _STEPS * self.print[0].total))

    def hideEvent(self, event) -> None:
        self.pause()
        super().hideEvent(event)
