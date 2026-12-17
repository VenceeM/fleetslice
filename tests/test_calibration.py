import pytest

from printbridge import calibration, mesh


def sliced(levels, extra=""):
    lines = ["T0", "M104 T0 S220"]
    for number in range(levels * 2):
        lines += [";LAYER_CHANGE", f";Z:{(number + 1) * 5}", ";HEIGHT:5", "M104 S220 T0"]
    return "\n".join([*lines, extra, "M104 S0 T0"])


def test_temperatures_include_both_ends():
    assert calibration.temperatures(230, 200, 10) == [230, 220, 210, 200]
    assert calibration.temperatures(200, 210, 5) == [200, 205, 210]


def test_each_level_gets_its_temperature():
    lines = calibration.set_temperatures(sliced(2), [230, 200]).splitlines()
    assert lines[1] == "M104 T0 S220"  # start-up is left alone
    heating = [line.split(";")[0].strip() for line in lines[2:] if line.startswith("M10")]
    assert heating == [
        "M109 S230 T0", "M104 S230 T0", "M104 S230 T0",
        "M104 S200 T0", "M104 S200 T0", "M104 S200 T0",
        "M104 S0 T0",
    ]


def test_wrong_gcode_is_refused():
    with pytest.raises(calibration.CalibrationError):
        calibration.set_temperatures(sliced(2), [230, 220, 210])
    with pytest.raises(calibration.CalibrationError):
        calibration.set_temperatures(sliced(2, "T1"), [230, 200])
    with pytest.raises(calibration.CalibrationError):
        calibration.set_temperatures(sliced(1), [900])


def test_tower_file_loads(tmp_path):
    path = tmp_path / "tower.stl"
    calibration.write_tower(path, 3)
    triangles = mesh.load_stl(path)
    assert (triangles == calibration.tower(3)).all()
