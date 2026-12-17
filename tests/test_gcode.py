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
