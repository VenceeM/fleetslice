import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6 import QtWidgets  # noqa: E402

from fleetslice import gcode, simulation  # noqa: E402
from fleetslice.gui import beads  # noqa: E402
from fleetslice.gui.simulate import SimulateWindow  # noqa: E402

GCODE = """;LAYER_CHANGE
;Z:0.2
G1 X10 Y10 Z0.2 F600
G1 X20 Y10 E1
;LAYER_CHANGE
;Z:0.4
G1 Z0.4
T1
G1 X20 Y30 E1 F1200
; estimated printing time (normal mode) = 4s
"""


@pytest.fixture(scope="module")
def app():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def test_the_nozzle_follows_the_lines_in_time():
    timeline = simulation.timeline(gcode.parse(GCODE))
    assert timeline.total == pytest.approx(4)
    halfway = timeline.at(1)  # the two lines take equal time: 10 mm at 10, 20 mm at 20 mm/s
    assert (halfway.done, halfway.layer, halfway.tool) == (0, 1, 0)
    assert halfway.nozzle[:2] == pytest.approx((15, 10))
    later = timeline.at(3)
    assert (later.done, later.layer, later.tool) == (1, 2, 1)
    assert later.nozzle == pytest.approx((20, 20, 0.4), abs=1e-5)
    assert timeline.at(99).done == 2


def test_each_printer_moves_its_own_way():
    mini = simulation.machine_for("Bambu Lab A1 mini 0.4 nozzle")
    u1 = simulation.machine_for("Snapmaker U1 (0.4 nozzle)")
    assert (mini.model, mini.motion, u1.heads) == ("Bambu Lab A1 mini", "bedslinger", 4)
    assert simulation.machine_for("Bambu Lab A1").model == "Bambu Lab A1"
    assert mini.offsets(10, 20, 5)["bed"] == (0, 70, 0)  # the bed brings y under the head
    assert mini.offsets(10, 20, 5)["head"] == (10, 0, 5)
    assert u1.offsets(10, 20, 5)["bed"] == (0, 0, -5)
    assert u1.offsets(10, 20, 5)["head"] == (10, 20, 0)
    for model in simulation.MODELS:
        machine = simulation.machine_for(model)
        parts = machine.parts([(1.0, 0.0, 0.0)] * 4)
        assert {part.group for part in parts} >= {"static", "bed", "gantry", "head"}
        assert all(part.triangles.shape[1:] == (3, 3) for part in parts)
        assert len(machine.hoses((10, 20, 5), 0)) == 1


def test_the_window_plays_on_every_printer(app, tmp_path, monkeypatch):
    monkeypatch.setenv("FLEETSLICE_CONFIG", str(tmp_path / "printers.json"))
    window = SimulateWindow(lambda: (gcode.parse(GCODE), ("#FF0000", "#00FF00"), "x.gcode"),
                            lambda: "Snapmaker U1 (0.4 nozzle)")
    window.refresh()
    for index in range(window.printer.count()):
        window.printer.setCurrentIndex(index)
        window.advance(1.5)
        window.advance(100)
        window._slid(0)
        assert "layer 1 of 2" in window.info.text()
    window.toggle()
    assert window.timer.isActive()
    window.pause()


def test_beads_take_their_width_height_and_colour_from_the_file():
    text = GCODE.replace(";Z:0.2\n", ";Z:0.2\n;HEIGHT:0.2\n;WIDTH:0.5\n")
    paths = gcode.parse(text + "; filament_colour = #112233;#FFFFFF\n")
    assert paths.colours == ("#112233", "#FFFFFF")
    assert paths.widths.tolist() == [0.5, 0.5]
    assert paths.heights().tolist() == pytest.approx([0.2, 0.2])
    rows = beads.instances(paths.points, paths.widths, paths.heights(), [(1, 0, 0)] * 2)
    assert rows.shape == (2, beads.FIELDS)
    assert rows[0, :8].tolist() == pytest.approx([10, 10, 0.2, 20, 10, 0.2, 0.5, 0.2])
