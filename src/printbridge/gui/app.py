"""The slicer window: prepare a model, slice it, preview the layers, export."""

import shutil
import sys
import tempfile
from pathlib import Path

from PySide6.QtCore import QProcess, QSettings, Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QPushButton,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from printbridge import engine, gcode, mesh
from printbridge.gui import theme
from printbridge.gui.sidebar import Sidebar
from printbridge.gui.viewport import Viewport

PREPARE, PREVIEW = 0, 1


def button(text: str, action, name: str = "") -> QPushButton:
    widget = QPushButton(text)
    widget.setObjectName(name)
    widget.clicked.connect(lambda _=False: action())
    return widget


class Window(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("printbridge")
        self.setStyleSheet(theme.STYLE)
        self.resize(1280, 820)
        self.setAcceptDrops(True)
        self.settings = QSettings("printbridge", "printbridge")
        self.executable: Path | None = None
        self.profiles: engine.Profiles | None = None
        self.model: Path | None = None
        self.triangles = None  # as loaded, before being placed on the bed
        self.paths: gcode.Toolpaths | None = None
        self.work: tempfile.TemporaryDirectory | None = None

        self.process = QProcess(self)
        self.process.finished.connect(self.sliced)
        self.process.errorOccurred.connect(self.failed_to_start)

        self.sidebar = Sidebar()
        self.view = Viewport()
        self.sidebar.changed.connect(self.settings_changed)
        self.sidebar.printer_changed.connect(self.printer_changed)
        self.sidebar.look_changed.connect(self.place_model)

        top = QWidget(objectName="topbar")
        top.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        bar = QHBoxLayout(top)
        bar.setContentsMargins(8, 4, 8, 4)
        bar.addWidget(button("Open model", self.choose_model))
        bar.addStretch()
        self.tabs = QButtonGroup(self)
        for index, label in ((PREPARE, "Prepare"), (PREVIEW, "Preview")):
            tab = button(label, lambda i=index: self.show_tab(i), "tab")
            tab.setCheckable(True)
            self.tabs.addButton(tab, index)
            bar.addWidget(tab)
        bar.addStretch()
        self.slice_button = button("Slice plate", self.slice, "primary")
        self.save_button = button("Export G-code", self.save)
        bar.addWidget(self.slice_button)
        bar.addWidget(self.save_button)

        self.layer = QSlider(Qt.Orientation.Vertical)
        self.layer.valueChanged.connect(self.show_layer)
        self.layer_label = QLabel(alignment=Qt.AlignmentFlag.AlignCenter)
        self.layer_label.setFixedWidth(70)
        self.layer_panel = QWidget()
        column = QVBoxLayout(self.layer_panel)
        column.addWidget(self.layer, 1, Qt.AlignmentFlag.AlignHCenter)
        column.addWidget(self.layer_label)

        self.summary = QLabel()
        self.summary.setTextFormat(Qt.TextFormat.RichText)
        self.message = QLabel()
        self.message.setWordWrap(True)
        status = QHBoxLayout()
        status.setContentsMargins(10, 4, 10, 6)
        status.addWidget(self.message, 1)
        status.addWidget(button("Reset view", self.view.reset_camera))
        status.addWidget(button("Locate Orca…", self.choose_engine))

        stage = QVBoxLayout()
        stage.setSpacing(0)
        middle = QHBoxLayout()
        middle.addWidget(self.view, 1)
        middle.addWidget(self.layer_panel)
        stage.addLayout(middle, 1)
        stage.addWidget(self.summary)
        stage.addLayout(status)

        body = QHBoxLayout()
        body.setSpacing(0)
        body.addWidget(self.sidebar)
        body.addLayout(stage, 1)
        central = QWidget()
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(top)
        root.addLayout(body, 1)
        self.setCentralWidget(central)

        QShortcut(QKeySequence.StandardKey.Open, self, self.choose_model)
        QShortcut(QKeySequence("Ctrl+R"), self, lambda: self.slice_button.click())

        self.show_tab(PREPARE)
        self.load_engine(self.settings.value("orca"))

    # Engine

    def load_engine(self, chosen: str | None) -> None:
        try:
            executable = engine.find_executable(chosen)
            profiles = engine.Profiles(engine.find_profiles(executable))
            self.executable, self.profiles = executable, profiles
            self.sidebar.set_profiles(profiles)
            self.message.setText("Open or drop an STL file to begin.")
        except (engine.EngineError, OSError, ValueError, KeyError) as error:
            self.message.setText(f"{error}. Use “Locate Orca…” to choose it.")
        self.update_buttons()

    def choose_engine(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Snapmaker Orca program")
        if path:
            self.settings.setValue("orca", path)
            self.load_engine(path)

    # Model and settings

    def choose_model(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Open model", "", "STL (*.stl *.STL)")
        if path:
            self.open_model(Path(path))

    def dragEnterEvent(self, event) -> None:
        if any(url.toLocalFile().lower().endswith(".stl") for url in event.mimeData().urls()):
            event.acceptProposedAction()

    def dropEvent(self, event) -> None:
        for url in event.mimeData().urls():
            if url.toLocalFile().lower().endswith(".stl"):
                self.open_model(Path(url.toLocalFile()))
                return

    def open_model(self, path: Path) -> None:
        if self.slicing():
            return
        try:
            self.triangles = mesh.load_stl(path)
        except (mesh.MeshError, OSError) as error:
            self.message.setText(str(error))
            return
        self.model = path
        self.discard_result()
        self.place_model()
        self.show_tab(PREPARE)
        size = self.triangles.max(axis=(0, 1)) - self.triangles.min(axis=(0, 1))
        too_big = self.profiles and any(size > engine.bed_of(self.sidebar.machine()))
        warning = " It is larger than the print volume." if too_big else ""
        self.message.setText(
            f"{path.name}: {size[0]:.1f} × {size[1]:.1f} × {size[2]:.1f} mm.{warning}"
        )
        self.update_buttons()

    def place_model(self) -> None:
        if self.triangles is not None:
            placed = mesh.centred_on_bed(self.triangles, self.view.bed)
            self.view.show_model(placed, self.sidebar.model_colour())
            self.view.set_preview(self.tabs.checkedId() == PREVIEW)

    def printer_changed(self) -> None:
        width, depth, _ = engine.bed_of(self.sidebar.machine())
        self.view.set_bed(width, depth)
        self.place_model()

    def settings_changed(self) -> None:
        # G-code made with other settings must not be exported by mistake.
        if self.work and not self.slicing():
            self.discard_result()
            self.show_tab(PREPARE)
            self.message.setText("Settings changed. Slice again.")
        self.update_buttons()

    # Slicing

    def slicing(self) -> bool:
        return self.process.state() != QProcess.ProcessState.NotRunning

    def update_buttons(self) -> None:
        idle = not self.slicing()
        self.slice_button.setEnabled(idle and self.model is not None and self.sidebar.ready())
        self.save_button.setEnabled(idle and self.paths is not None)
        self.tabs.button(PREVIEW).setEnabled(self.paths is not None)
        self.sidebar.setEnabled(idle)

    def results(self) -> list[Path]:
        return sorted(Path(self.work.name).glob("*.gcode")) if self.work else []

    def discard_result(self) -> None:
        self.paths = None
        self.view.clear_toolpaths()
        if self.work:
            self.work.cleanup()
            self.work = None

    def slice(self) -> None:
        self.discard_result()
        self.show_tab(PREPARE)
        self.work = tempfile.TemporaryDirectory(prefix="printbridge-")
        try:
            arguments = engine.slice_arguments(
                self.profiles, self.sidebar.job(self.model), Path(self.work.name)
            )
        except (engine.EngineError, OSError) as error:
            self.discard_result()
            self.message.setText(str(error))
            return
        self.message.setText("Slicing…")
        self.process.start(str(self.executable), arguments)
        self.update_buttons()

    def sliced(self, code: int, status: QProcess.ExitStatus) -> None:
        ok = status == QProcess.ExitStatus.NormalExit and code == 0 and self.results()
        if ok:
            text = self.results()[0].read_text(encoding="utf-8", errors="replace")
            self.paths = gcode.parse(text)
            self.view.load_toolpaths(self.paths)
            self.layer.setRange(1, max(1, len(self.paths.layer_ends)))
            self.layer.setValue(self.layer.maximum())
            self.show_layer(self.layer.value())
            self.message.setText("Sliced. Check the preview before printing.")
        else:
            output = bytes(self.process.readAllStandardError() or b"")
            output += bytes(self.process.readAllStandardOutput() or b"")
            self.discard_result()
            self.message.setText(f"Slicing failed (exit {code}). {output.decode()[-400:]}")
        self.update_buttons()
        if ok:
            self.show_tab(PREVIEW)

    def failed_to_start(self, error: QProcess.ProcessError) -> None:
        if error == QProcess.ProcessError.FailedToStart:
            self.discard_result()
            self.message.setText(f"Could not start {self.executable}")
            self.update_buttons()

    # Preview and export

    def show_tab(self, index: int) -> None:
        self.tabs.button(index).setChecked(True)
        preview = index == PREVIEW
        self.view.set_preview(preview)
        self.layer_panel.setVisible(preview)
        self.summary.setVisible(preview)

    def show_layer(self, number: int) -> None:
        if not self.paths or not self.paths.layer_ends:
            return
        self.view.show_segments(self.paths.layer_ends[number - 1])
        self.layer_label.setText(f"Layer\n{number} / {len(self.paths.layer_ends)}")
        used = dict.fromkeys(self.paths.kinds)
        legend = "&nbsp;&nbsp; ".join(
            f'<span style="color:{theme.FEATURES.get(kind, theme.OTHER_FEATURE)}">■</span> {kind}'
            for kind in used
        )
        grams = f"{self.paths.grams:.1f} g" if self.paths.grams is not None else "?"
        self.summary.setText(
            f"<div style='margin:4px 10px'><b>Time</b> {self.paths.time or '?'}"
            f" &nbsp; <b>Filament</b> {grams}<br>{legend}</div>"
        )
        self.summary.setWordWrap(True)

    def save(self) -> None:
        result = self.results()[0]
        suggested = self.model.with_suffix(".gcode")
        path, _ = QFileDialog.getSaveFileName(self, "Export G-code", str(suggested), "*.gcode")
        if path:
            try:
                shutil.copyfile(result, path)
            except OSError as error:
                self.message.setText(str(error))
            else:
                self.message.setText(f"Saved {path}")

    def closeEvent(self, event) -> None:
        if self.slicing():
            self.process.finished.disconnect(self.sliced)
            self.process.kill()
            self.process.waitForFinished(3000)
        self.discard_result()
        super().closeEvent(event)


def main() -> int:
    application = QApplication(sys.argv)
    application.setStyle("Fusion")
    window = Window()
    window.show()
    if len(sys.argv) > 1:
        window.open_model(Path(sys.argv[1]))
    return application.exec()
