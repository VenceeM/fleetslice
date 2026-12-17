import numpy as np

from printbridge import gcode

SAMPLE = """\
G1 X0 Y0 Z0.2
G1 X50 E5 ; purge line, before the first layer
;LAYER_CHANGE
;TYPE:Outer wall
G1 X10 Y10 Z0.2
G1 X20 Y10 E1
G1 E-1
G1 X20 Y20
;LAYER_CHANGE
G1 Z0.4
;TYPE:Sparse infill
G3 X20 Y20 I-5 J0 E2
; filament used [g] = 0.00, 1.50, 2.00, 0.00
; estimated printing time (normal mode) = 3m 2s
"""


def test_only_extruding_moves_inside_layers():
    paths = gcode.parse(SAMPLE)
    assert paths.kinds[0] == "Outer wall"
    assert paths.layer_ends == [1, len(paths.kinds)]
    assert (paths.time, paths.grams) == ("3m 2s", 3.5)


def test_full_circle_arc_stays_on_its_radius():
    paths = gcode.parse(SAMPLE)
    arc = paths.points[2:]
    assert len(arc) == 2 * 36
    assert np.allclose(np.hypot(arc[:, 0] - 15, arc[:, 1] - 20), 5, atol=1e-4)
    assert np.allclose(arc[:, 2], 0.4)


TWO_TOOLS = """\
T0
;LAYER_CHANGE
;Z:0.25
;HEIGHT:0.25
;TYPE:Outer wall
G1 X0 Y0 Z0.25 F6000
G1 X60 E1
G91
G1 Z1.5 F600
G90
T1
G1 Z0.25
G1 X60 Y30 E1 F3000
;LAYER_CHANGE
;Z:0.45
;HEIGHT:0.2
;TYPE:Sparse infill
G1 Z0.45
G1 X0 Y30 E1 F6000
; filament used [g] = 1.00, 2.00
; estimated printing time (normal mode) = 1h 0m 10s
"""


def test_tools_speeds_and_layers():
    paths = gcode.parse(TWO_TOOLS)
    assert list(paths.tools) == [0, 1, 1]
    assert list(paths.speeds) == [100, 50, 100]
    assert (paths.tool_changes, paths.tool_grams) == (1, (1.0, 2.0))
    assert np.allclose(paths.layer_z, [0.25, 0.45])
    assert np.allclose(paths.layer_heights, [0.25, 0.2])
    assert paths.time_seconds == 3610
    assert np.isclose(paths.layer_times.sum(), 3610)
    assert np.allclose(paths.points[:, 2], [0.25] * 4 + [0.45] * 2)


def test_layer_ranges_and_categories():
    paths = gcode.parse(TWO_TOOLS)
    assert paths.segment_range(1) == (0, 2)
    assert paths.segment_range(2) == (2, 3)
    assert paths.segment_range(1, 99) == (0, 3)
    labels, codes = paths.categories("feature")
    assert [labels[code] for code in codes] == paths.kinds
    assert paths.categories("tool")[0] == ["Toolhead 1", "Toolhead 2"]


def test_empty_file():
    paths = gcode.parse("")
    assert paths.points.shape == (0, 3)
    assert paths.segment_range(1) == (0, 0)
    assert paths.layer_times is None
