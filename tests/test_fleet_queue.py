"""The queue's safety rules, against fake printers."""

import subprocess
import sys
import threading

import pytest

from printbridge import cli, config, fleet, print_queue
from printbridge.connectors import (
    Filament,
    NotSent,
    PrinterError,
    PrintStarted,
    Status,
    Unconfirmed,
)
from printbridge.print_queue import Dispatcher, PrintQueue, QueueBusy, QueueError

PLA = Filament("PLA", "#FFFFFF")


class Fake:
    """One simulated printer."""

    def __init__(self):
        self.state = "standby"
        self.filename = None
        self.history = 0
        self.files = []
        self.starts = []
        self.start_error = None
        self.upload_error = None
        self.status_error = None
        self.reported = None
        self.hang = None
        self.next_states = []  # states reported by the following status calls

    def status(self):
        if self.hang:
            self.hang.wait(30)
        if self.status_error:
            raise self.status_error
        if self.next_states:
            self.state = self.next_states.pop(0)
        return Status(self.state, self.filename, 0.0, ())

    def filaments(self):
        return self.reported

    def print_marker(self, status):
        return f"{status.state}|{status.filename}|{self.history}"

    def upload(self, path, *, overwrite=False):
        assert not overwrite
        if self.upload_error:
            raise self.upload_error
        self.files.append(path.name)
        return path.name

    def start(self, name):
        self.starts.append(name)
        if self.start_error:
            raise self.start_error
        self.state, self.filename = "printing", name
        self.history += 1

    def complete(self):
        self.state = "complete"


class Rig:
    def __init__(self, tmp_path):
        self.tmp = tmp_path
        self.fakes = {}
        self.now = 1000.0
        self.events = []
        self.queue = PrintQueue(tmp_path / "queue")

    def add_printer(self, name="u1", auto=True, **settings):
        fields = {"model": "Snapmaker U1", "nozzles": (0.4,), "filaments": (PLA,)} | settings
        printer = config.Printer("moonraker", f"http://{name}", auto_start=auto, **fields)
        config.save(config.load() | {name: printer})
        fake = self.fakes[f"http://{name}"] = Fake()
        return fake

    def connect(self, printer):
        return self.fakes[printer.url]

    def clear(self, name="u1"):
        self.queue.mark_bed_clear(name, self.connect)

    def job(self, material="PLA", model="Snapmaker U1", **options):
        source = self.tmp / "cube.gcode"
        source.write_text(gcode(material=material, model=model))
        return self.queue.add(source, **options)

    def dispatcher(self):
        return Dispatcher(
            self.queue, connect=self.connect, on_event=self.events.append, clock=lambda: self.now
        )

    def ticks(self, dispatcher, count=2):
        for _ in range(count):
            dispatcher.tick()
            dispatcher.wait()

    def run(self, count=2):
        with self.dispatcher() as dispatcher:
            self.ticks(dispatcher, count)
        return self.queue.read()


def gcode(material="PLA", model="Snapmaker U1", used="100.0, 0.00"):
    return (
        "; HEADER_BLOCK_START\nG28\nT0\n"
        f"; filament used [mm] = {used}\n"
        "; CONFIG_BLOCK_START\n"
        f"; filament_type = {material};PETG\n"
        "; filament_colour = #FFFFFF;#FF0000\n"
        "; nozzle_diameter = 0.4,0.4\n"
        f"; printer_model = {model}\n"
    )


@pytest.fixture
def rig(tmp_path, monkeypatch):
    monkeypatch.setenv("PRINTBRIDGE_CONFIG", str(tmp_path / "printers.json"))
    return Rig(tmp_path)


def test_requirements_come_from_the_file(tmp_path):
    path = tmp_path / "a.gcode"
    path.write_text(gcode(used="0.00, 5.0"))
    needs = print_queue.read_requirements(path)
    assert needs.model == "Snapmaker U1"
    assert needs.nozzles == (0.4, 0.4)
    assert needs.tools == (print_queue.Tool(1, "PETG", "#FF0000"),)


def test_add_refuses_a_file_that_does_not_say_what_it_needs(rig, tmp_path):
    source = tmp_path / "bare.gcode"
    source.write_text("G28\n")
    with pytest.raises(QueueError, match="model, nozzle, material"):
        rig.queue.add(source)
    assert list(rig.queue.files.iterdir()) == []
    job = rig.queue.add(source, model="X", nozzle=0.4, materials={0: "PLA"})
    assert job.tools == (print_queue.Tool(0, "PLA"),)


def test_without_auto_start_a_job_is_only_staged(rig):
    printer = rig.add_printer(auto=False)
    rig.job()
    rig.clear()
    state = rig.run(3)
    assert [r.state for r in state.runs] == ["staged"]
    assert len(printer.files) == 1 and printer.starts == []


def test_without_a_clear_bed_a_job_is_only_staged(rig):
    printer = rig.add_printer()
    rig.job()
    assert [r.state for r in rig.run(3).runs] == ["staged"]
    assert printer.starts == []
    rig.clear()
    assert [r.state for r in rig.run().runs] == ["printing"]
    assert printer.starts == printer.files


def test_each_start_uses_up_the_mark(rig):
    printer = rig.add_printer()
    rig.job(copies=2)
    rig.clear()
    with rig.dispatcher() as dispatcher:
        rig.ticks(dispatcher)
        assert rig.queue.read().beds == {}
        printer.complete()
        rig.ticks(dispatcher, 4)
        state = rig.queue.read()
        assert len(printer.starts) == 1
        assert [r.state for r in state.runs] == ["staged"]
        assert [r.state for r in state.history] == ["done"]
        rig.clear()
        rig.ticks(dispatcher)
        printer.complete()
        rig.ticks(dispatcher)
    state = rig.queue.read()
    assert len(set(printer.starts)) == 2
    assert state.jobs == {} and [r.state for r in state.history] == ["done", "done"]


@pytest.mark.parametrize("state", ["printing", "paused", "error", "busy", "attention", "unknown"])
def test_nothing_happens_to_a_printer_that_is_not_idle(rig, state):
    printer = rig.add_printer()
    rig.job()
    rig.clear()
    printer.state = state
    assert rig.run().runs == []
    assert printer.files == [] and printer.starts == []
    with pytest.raises(QueueError, match="not idle"):
        rig.clear()
    # The old mark is void once the printer has been seen doing something.
    printer.state = "standby"
    rig.run()
    assert printer.starts == []


def test_unreachable_printer_is_left_alone(rig):
    printer = rig.add_printer()
    rig.job()
    rig.clear()
    printer.status_error = PrinterError("offline")
    assert rig.run().runs == []
    assert printer.files == []


@pytest.mark.parametrize("state", ["printing", "error"])
def test_state_is_checked_again_just_before_starting(rig, state):
    printer = rig.add_printer()
    rig.job()
    with rig.dispatcher() as dispatcher:
        rig.ticks(dispatcher, 1)
        rig.clear()
        printer.next_states = ["standby", state]  # idle when polled, not when re-checked
        rig.ticks(dispatcher, 1)
    assert printer.starts == []
    assert [r.state for r in rig.queue.read().runs] == ["staged"]


def test_a_print_done_behind_our_back_voids_the_mark(rig):
    printer = rig.add_printer()
    rig.job()
    rig.clear()
    printer.history += 1  # printed something and returned to idle, unseen
    rig.run()
    assert printer.starts == []
    assert rig.queue.read().beds == {}


def test_turning_auto_start_off_stops_a_staged_job(rig):
    printer = rig.add_printer()
    rig.job()
    rig.clear()
    with rig.dispatcher() as dispatcher:
        rig.ticks(dispatcher, 1)
        config.update("u1", auto_start=False)
        rig.ticks(dispatcher)
    assert printer.starts == []


@pytest.mark.parametrize("error", [Unconfirmed("timed out"), PrinterError("409"), RuntimeError()])
def test_a_failed_start_is_never_repeated(rig, error):
    printer = rig.add_printer()
    job = rig.job(copies=2)
    rig.clear()
    printer.start_error = error
    state = rig.run()
    assert [r.state for r in state.runs] == ["attention"]
    assert state.jobs[job.id].held
    printer.start_error = None
    rig.clear()  # even with a clear bed again
    rig.now += 1000
    rig.run(4)
    assert len(printer.starts) == 1
    with pytest.raises(QueueError):
        rig.queue.retry(job.id)


def test_an_unconfirmed_start_that_did_happen_is_recognised(rig):
    printer = rig.add_printer()
    job = rig.job()
    rig.clear()
    printer.start_error = Unconfirmed("timed out")
    rig.run()
    printer.state, printer.filename = "printing", printer.starts[0]
    state = rig.run(1)
    assert [r.state for r in state.runs] == ["printing"]
    assert state.jobs[job.id].held is None


def test_unreached_printer_needs_a_new_mark(rig):
    printer = rig.add_printer()
    rig.job()
    rig.clear()
    printer.start_error = NotSent("refused")
    assert [r.state for r in rig.run().runs] == ["staged"]
    printer.start_error = None
    rig.run(3)
    assert len(printer.starts) == 1
    rig.clear()
    rig.run()
    assert len(printer.starts) == 2


def test_a_dispatcher_that_died_while_starting_does_not_start_again(rig):
    printer = rig.add_printer()
    rig.job()
    rig.run(1)
    with rig.queue.edit() as state:
        state.runs[0].state = "starting"
    rig.clear()
    assert [r.state for r in rig.run(3).runs] == ["attention"]
    assert printer.starts == []


def test_only_one_dispatcher_per_queue(rig):
    rig.add_printer()
    with rig.dispatcher():
        with pytest.raises(QueueBusy):
            rig.dispatcher().__enter__()
        code = (
            "import sys; from pathlib import Path; from printbridge import print_queue as q\n"
            "try:\n"
            "    q.Dispatcher(q.PrintQueue(Path(sys.argv[1]))).__enter__()\n"
            "except q.QueueBusy:\n"
            "    sys.exit(7)\n"
        )
        run = subprocess.run([sys.executable, "-c", code, str(rig.queue.folder)])
        assert run.returncode == 7
    with rig.dispatcher():
        pass


def test_one_printer_saved_twice_gets_one_job(rig):
    printer = rig.add_printer("a")
    config.save(config.load() | {"b": config.load()["a"]})
    rig.job(copies=2)
    rig.clear("a")
    rig.clear("b")
    state = rig.run(3)
    assert len(state.runs) == 1 and len(printer.starts) == 1


@pytest.mark.parametrize(
    "settings",
    [
        {"model": None},
        {"model": "MK4"},
        {"nozzles": (0.6,)},
        {"nozzles": ()},
        {"filaments": ()},
        {"filaments": (Filament("PETG"),)},
    ],
)
def test_incompatible_printers_get_nothing(rig, settings):
    printer = rig.add_printer(**settings)
    rig.job()
    rig.clear()
    assert rig.run().runs == []
    assert printer.files == []


def test_printer_report_beats_what_was_typed(rig):
    printer = rig.add_printer()
    printer.reported = (Filament(),)  # the toolhead is empty
    rig.job()
    assert rig.run().runs == []
    printer.reported = (None,)  # the printer does not know: use what was entered
    assert len(rig.run().runs) == 1
    printer.reported = (Filament("ABS"),)
    assert rig.run(1).runs == []  # a staged job is taken back


def test_colour_can_be_required(rig):
    rig.add_printer(filaments=(Filament("PLA", "#000000"),))
    rig.job(match_colour=True)
    assert rig.run().runs == []


def test_priority_and_compatible_printer(rig):
    mk4 = rig.add_printer("mk4", model="MK4")
    u1 = rig.add_printer()
    rig.job()
    urgent = rig.job(priority=5)
    state = rig.run(1)
    assert [r.job_id for r in state.runs] == [urgent.id]
    assert u1.files and not mk4.files


def test_failed_print_holds_the_job(rig):
    printer = rig.add_printer()
    job = rig.job(copies=2)
    rig.clear()
    with rig.dispatcher() as dispatcher:
        rig.ticks(dispatcher)
        printer.state = "cancelled"
        rig.ticks(dispatcher)
    state = rig.queue.read()
    assert state.runs == [] and [r.state for r in state.history] == ["failed"]
    assert state.jobs[job.id].held
    rig.queue.retry(job.id)
    assert len(rig.run(1).runs) == 1


def test_lost_print_needs_attention_after_a_grace_period(rig):
    printer = rig.add_printer()
    rig.job()
    rig.clear()
    with rig.dispatcher() as dispatcher:
        rig.ticks(dispatcher)
        printer.state, printer.filename = "standby", None
        rig.ticks(dispatcher, 1)
        assert rig.queue.read().runs[0].state == "printing"
        rig.now += print_queue.START_GRACE
        rig.ticks(dispatcher, 1)
    run = rig.queue.read().runs[0]
    assert run.state == "attention"
    rig.queue.resolve(run.id, "done")
    assert rig.queue.read().jobs == {}


def test_upload_that_prints_is_flagged_and_failed_uploads_wait(rig):
    printer = rig.add_printer()
    rig.job()
    printer.upload_error = PrinterError("disk full")
    assert rig.run(3).runs == []
    assert sum("upload" in e for e in rig.events) == 1
    printer.upload_error = PrintStarted("it started")
    assert [r.state for r in rig.run(1).runs] == ["attention"]


def test_removing_a_printer_does_not_strand_its_run(rig):
    rig.add_printer()
    rig.job()
    rig.clear()
    with rig.dispatcher() as dispatcher:
        rig.ticks(dispatcher)
        config.save({})
        rig.ticks(dispatcher, 1)
    assert [r.state for r in rig.queue.read().runs] == ["attention"]


def test_damaged_queue_recovers_without_trusting_the_backup(rig):
    rig.add_printer()
    job = rig.job()
    rig.clear()
    rig.queue.path.write_text("{half")
    state = rig.queue.read()
    assert state.jobs[job.id].held and state.beds == {} and "damaged" in state.warning
    assert list(rig.queue.folder.glob("queue.json.damaged-*"))
    rig.queue.path.write_text("[1]")
    rig.queue.path.with_suffix(".bak").write_text("nonsense")
    assert rig.queue.read().jobs == {}


def test_remove_refuses_a_printing_job(rig):
    printer = rig.add_printer()
    job = rig.job()
    rig.clear()
    rig.run()
    with pytest.raises(QueueError):
        rig.queue.remove(job.id)
    printer.complete()
    rig.run(1)
    assert rig.queue.read().jobs == {}


def test_a_slow_or_broken_printer_does_not_block_the_others(rig):
    slow, broken = rig.add_printer("slow"), rig.add_printer("broken")
    good = rig.add_printer("good")
    slow.hang = threading.Event()
    broken.status_error = RuntimeError("boom")
    watcher = fleet.Fleet(rig.connect)
    seen = watcher.poll(timeout=0.5)
    assert [seen[n].state for n in ("slow", "broken", "good")] == [
        "unreachable", "unreachable", "standby",
    ]
    good.state = "printing"
    assert watcher.poll(timeout=0.5)["good"].state == "printing"
    slow.hang.set()
    assert watcher.poll(timeout=5)["slow"].state == "standby"


def test_secrets_are_not_shown_in_poll_errors(rig):
    printer = rig.add_printer(secret="hunter2")
    printer.status_error = PrinterError("bad hunter2")
    assert "hunter2" not in fleet.Fleet(rig.connect).poll()["u1"].error


def test_printer_settings_round_trip(rig):
    rig.add_printer(filaments=(None, PLA))
    printer = config.load()["u1"]
    assert printer.filaments == (None, PLA)
    assert printer.nozzles == (0.4,) and printer.auto_start is True


def test_cli_queue(rig, tmp_path, capsys):
    config.save({"u1": config.Printer("moonraker", "http://u1")})
    source = tmp_path / "cube.gcode"
    source.write_text(gcode())
    assert cli.main(["set", "u1", "--model", "Snapmaker U1", "--nozzle", "0.4",
                     "--material", "2=PETG:#FF0000", "--auto-start", "on"]) == 0
    assert config.load()["u1"].filaments == (None, Filament("PETG", "#FF0000"))
    assert cli.main(["queue", "add", str(source), "--copies", "3"]) == 0
    assert cli.main(["queue", "list"]) == 0
    assert "0/3 done" in capsys.readouterr().out
    (job_id,) = PrintQueue().read().jobs
    assert cli.main(["queue", "remove", job_id]) == 0
    assert cli.main(["queue", "remove", job_id]) == 1
    assert cli.main(["queue", "history"]) == 0
    assert PrintQueue().read().jobs == {}


def test_a_file_cannot_be_overridden_only_completed(rig, tmp_path):
    source = tmp_path / "a.gcode"
    source.write_text(gcode())
    for options in ({"model": "Voron"}, {"nozzle": 0.6}, {"materials": {0: "PETG"}}):
        with pytest.raises(QueueError, match="cannot be overridden"):
            rig.queue.add(source, **options)
    with pytest.raises(QueueError, match="nozzle size"):
        rig.queue.add(source, nozzle=float("nan"))
    assert rig.queue.add(source, model="snapmaker u1", nozzle=0.4).model


def test_every_toolhead_the_file_selects_needs_a_material(rig, tmp_path):
    source = tmp_path / "a.gcode"
    source.write_text("T0\nG1 X1 E1\n  t1 ; change\nG1 X2 E1\n")
    with pytest.raises(QueueError, match="toolhead 2"):
        rig.queue.add(source, model="X", nozzle=0.4, materials={0: "PLA"})
    job = rig.queue.add(source, model="X", nozzle=0.4, materials={0: "PLA", 1: "PETG"})
    assert [t.material for t in job.tools] == ["PLA", "PETG"]


def test_a_nozzle_of_nan_is_not_a_match(tmp_path):
    path = tmp_path / "a.gcode"
    path.write_text(gcode().replace("0.4,0.4", "nan"))
    assert print_queue.read_requirements(path).nozzles == ()


def test_an_old_bed_mark_starts_nothing(rig):
    printer = rig.add_printer()
    rig.job()
    rig.clear()
    with rig.queue.edit() as state:
        mark = state.beds["u1"]
    rig.now = mark.at + print_queue.BED_MARK_LASTS + 1
    state = rig.run(3)
    assert printer.starts == [] and state.beds == {}


def test_one_mark_is_used_for_every_name_of_an_address(rig):
    printer = rig.add_printer()
    saved = config.load()["u1"]
    config.save(config.load() | {"twin": config.Printer(
        "moonraker", saved.url + ":80", auto_start=True, model=saved.model,
        nozzles=saved.nozzles, filaments=saved.filaments,
    )})
    rig.fakes[saved.url + ":80"] = printer
    rig.job(copies=2)
    rig.clear("u1")
    rig.clear("twin")
    state = rig.run(3)
    assert len(printer.starts) == 1 and state.beds == {}


def test_a_printer_with_another_unsettled_run_is_not_started(rig):
    printer = rig.add_printer()
    rig.job()
    rig.run(2)  # staged, not marked
    with rig.queue.edit() as state:
        staged = state.runs[0]
        state.runs.append(print_queue.Run(
            "other", "gone", "x.gcode", "u1", staged.url, "x.gcode", "attention"
        ))
    rig.clear()
    rig.run(2)
    assert printer.starts == []


def test_cli_auto_start_forgets_an_earlier_mark(rig):
    rig.add_printer(auto=False)
    rig.clear()
    assert cli.main(["set", "u1", "--auto-start", "on"]) == 0
    assert print_queue.PrintQueue().read().beds == {}
