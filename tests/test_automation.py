import os
import sys
import threading
from pathlib import Path

import pytest

from fleetslice import automation, engine
from fleetslice.connectors import FileOnPrinter, PrinterError, PrintStarted


class FakeConnector:
    def __init__(self, *failures):
        self.failures = list(failures)
        self.sent = []

    def upload(self, path, *, overwrite=False):
        assert not overwrite
        if self.failures:
            raise self.failures.pop(0)
        self.sent.append(path.read_bytes())
        return path.name


def watcher(tmp_path, connector, **options):
    folder = tmp_path / "out"
    folder.mkdir(exist_ok=True)
    return automation.Watcher(
        folder, "u1", connector, settle=5, state=tmp_path / "state.json", **options
    )


def test_waits_until_a_file_stops_changing(tmp_path):
    printer = FakeConnector()
    watch = watcher(tmp_path, printer)
    file = watch.folder / "a.gcode"
    (watch.folder / "notes.txt").write_text("x")
    file.write_text("G28\n")
    assert watch.poll(0) == []
    file.write_bytes(b"G28\nG1\n")
    assert watch.poll(4) == []
    assert watch.poll(8) == []
    assert [e.kind for e in watch.poll(9)] == ["uploaded"]
    assert watch.poll(100) == []
    assert printer.sent == [b"G28\nG1\n"]


def test_remembers_uploads_between_runs(tmp_path):
    printer = FakeConnector()
    first = watcher(tmp_path, printer)
    file = first.folder / "a.gcode"
    file.write_text("G28\n")
    first.poll(0)
    first.poll(10)
    again = watcher(tmp_path, printer, include_existing=True)
    os.utime(file, (1, 1))  # touched, same content
    again.poll(0)
    assert again.poll(10) == []
    assert len(printer.sent) == 1


def test_existing_files_are_left_alone(tmp_path):
    (tmp_path / "out").mkdir()
    (tmp_path / "out" / "old.gcode").write_text("G28\n")
    watch = watcher(tmp_path, FakeConnector())
    watch.poll(0)
    assert watch.poll(10) == []


def test_retries_failures_but_not_name_clashes(tmp_path):
    printer = FakeConnector(PrinterError("offline"), FileOnPrinter("there"))
    watch = watcher(tmp_path, printer)
    (watch.folder / "a.gcode").write_text("G28\n")
    watch.poll(0)
    assert [e.kind for e in watch.poll(5)] == ["failed"]
    assert watch.poll(6) == []
    assert [e.kind for e in watch.poll(40)] == ["skipped"]
    assert watch.poll(400) == []
    assert printer.sent == []


def test_watch_stops_if_a_print_started(tmp_path):
    watch = watcher(tmp_path, FakeConnector(PrintStarted("check it")))
    watch.settle = 0
    (watch.folder / "a.gcode").write_text("G28\n")
    events = []
    automation.watch(watch, events.append, interval=0, stop=threading.Event())
    assert [e.kind for e in events] == ["print-started"]


@pytest.fixture
def fake_engine(tmp_path, monkeypatch):
    """A stand-in for Orca that writes plate_1.gcode unless the model says "bad"."""
    if os.name != "posix":
        pytest.skip("needs a script that can be run directly")
    root = tmp_path / "orca"
    profiles = root / "resources/profiles/Snapmaker"
    for kind, name, extra in (
        ("machine", automation.U1_MACHINE, '"nozzle_diameter": ["0.4","0.4","0.4","0.4"]'),
        ("process", "0.20mm Standard @U1", None),
        ("filament", "Generic PLA @U1", None),
    ):
        (profiles / kind).mkdir(parents=True)
        fields = extra or f'"compatible_printers": ["{automation.U1_MACHINE}"]'
        (profiles / kind / "p.json").write_text(
            f'{{"name": "{name}", "instantiation": "true", {fields}}}'
        )
    program = root / "orca"
    program.write_text(
        f"#!{sys.executable}\n"
        "import pathlib, sys\n"
        "out = pathlib.Path(sys.argv[sys.argv.index('--outputdir') + 1])\n"
        "if pathlib.Path(sys.argv[-1]).read_text() == 'bad': sys.exit('no good')\n"
        "(out / 'plate_1.gcode').write_text('G28')\n"
    )
    program.chmod(0o755)
    return str(program)


def test_batch_slice(tmp_path, fake_engine):
    models = tmp_path / "models"
    models.mkdir()
    (models / "a.stl").write_text("ok")
    (models / "b.STL").write_text("bad")
    found = automation.find_models([models])
    out = tmp_path / "gcode"
    good, bad = automation.slice_models(found, out, orca=fake_engine)
    assert good.outputs == (out / "a.gcode",) and good.error is None
    assert "no good" in bad.error
    assert [p.name for p in out.iterdir()] == ["a.gcode"]
    assert "already exists" in automation.slice_models(found[:1], out, orca=fake_engine)[0].error


def test_unknown_profile_is_an_error(tmp_path, fake_engine):
    settings = automation.SliceSettings(process="9mm")
    with pytest.raises(engine.EngineError, match="no process profile"):
        automation.slice_models([Path("a.stl")], tmp_path, settings, orca=fake_engine)
