import json

import pytest

from printbridge import costs, presets

PRESET = presets.Preset(
    printer="U1",
    process="fine",
    plate="Textured PEI Plate",
    filaments=("PLA", "PETG"),
    colours=("#FF0000", "#00FF00"),
    toolhead=2,
    overrides={"wall_loops": "3"},
)


@pytest.fixture(autouse=True)
def config_folder(tmp_path, monkeypatch):
    monkeypatch.setenv("PRINTBRIDGE_CONFIG", str(tmp_path / "config" / "printers.json"))


def test_cost():
    prices = costs.Prices(per_kg=(20, 30), per_kwh=0.5, watts=200)
    cost = costs.estimate((100, 100, 100), 3600, prices)
    assert cost.filament == (2, 3, 3)
    assert (cost.kwh, cost.electricity, cost.total) == (0.2, 0.1, 8.1)
    assert costs.estimate((), None, prices).total == 0


def test_presets_round_trip():
    assert presets.load_presets() == {}
    presets.save_preset("mine", PRESET)
    assert presets.load_presets() == {"mine": PRESET}
    presets.delete_preset("mine")
    assert presets.load_presets() == {}
    assert not list(presets.presets_file().parent.glob("*.tmp"))


@pytest.mark.parametrize("content", [b"{half", b"[1]", b"\xff\xfe"])
def test_corrupt_presets_are_kept_aside(content):
    path = presets.presets_file()
    path.parent.mkdir(parents=True)
    path.write_bytes(content)
    assert presets.load_presets() == {}
    presets.save_preset("new", PRESET)
    assert path.with_suffix(".corrupt").read_bytes() == content
    assert list(presets.load_presets()) == ["new"]


def test_one_bad_entry_does_not_hide_the_rest():
    presets.save_preset("good", PRESET)
    path = presets.presets_file()
    data = json.loads(path.read_text())
    data["bad"] = {"printer": "U1"}
    data["worse"] = data["good"] | {"toolhead": 9}
    path.write_text(json.dumps(data))
    assert list(presets.load_presets()) == ["good"]


def test_project_moves_with_its_folder(tmp_path):
    folder = tmp_path / "a"
    folder.mkdir()
    outside = tmp_path / "other.stl"
    project = presets.Project(PRESET, (folder / "model.stl", outside))
    presets.save_project(folder / "p.json", project)
    moved = folder.rename(tmp_path / "b")
    loaded = presets.load_project(moved / "p.json")
    assert loaded == presets.Project(PRESET, (moved / "model.stl", outside))


@pytest.mark.parametrize("content", ["nope", "{}", '{"settings": 1, "models": []}'])
def test_damaged_project(tmp_path, content):
    path = tmp_path / "p.json"
    path.write_text(content)
    with pytest.raises(presets.PresetError):
        presets.load_project(path)


def test_prices():
    assert presets.load_prices() == costs.Prices()
    prices = costs.Prices((25.0, 40.0), 0.3, 120.0)
    presets.save_prices(prices)
    assert presets.load_prices() == prices
