"""Spools, print records and statistics, and what the queue does with them."""

import pytest
from test_fleet_queue import Rig, gcode

from fleetslice import costs, history, inventory


@pytest.fixture
def rig(tmp_path, monkeypatch):
    monkeypatch.setenv("FLEETSLICE_CONFIG", str(tmp_path / "printers.json"))
    return Rig(tmp_path)


def queued(rig, grams=30.0, **options):
    source = rig.tmp / "part.gcode"
    source.write_text(
        gcode() + f"; filament used [g] = {grams}, 0.00\n"
        "; estimated printing time (normal mode) = 1h 2m 3s\n"
    )
    return rig.queue.add(source, **options)


def loaded(rig, remaining, **options):
    store = rig.queue.inventory
    spool = store.add("White", "PLA", 1000, remaining=remaining, **options)
    store.assign(spool.id, "u1")
    return store, spool


def print_one(rig, fake):
    with rig.dispatcher() as dispatcher:
        rig.ticks(dispatcher)
        rig.now += 600
        fake.complete()
        rig.ticks(dispatcher, 1)


def test_finished_print_is_recorded_and_deducted_once(rig):
    fake = rig.add_printer()
    store, spool = loaded(rig, 500, price_per_kg=40)
    job = queued(rig)
    assert (job.tools[0].grams, job.seconds) == (30.0, 3723)
    rig.clear()
    print_one(rig, fake)
    store.record(rig.queue.read().history)  # again: no second deduction
    usage = store.load()
    assert usage.spools[spool.id].remaining == 470
    [record] = usage.records
    assert (record.outcome, record.grams, record.materials) == ("done", (30.0,), ("PLA",))
    stats = history.summarize(usage.records, costs.Prices(per_kg=(20,), per_kwh=0))
    assert (stats.done, stats.success_rate, stats.grams) == (1, 1.0, 30.0)
    assert stats.cost == pytest.approx(1.2)


def test_low_spool_holds_the_job(rig):
    fake = rig.add_printer()
    loaded(rig, 10)
    queued(rig)
    rig.clear()
    rig.run()
    assert not fake.files and not fake.starts
    assert any("needs 30 g" in event for event in rig.events)


def test_low_spool_only_warns_when_holding_is_off(rig):
    fake = rig.add_printer()
    store, _ = loaded(rig, 10)
    store.set_hold_when_low(False)
    queued(rig)
    rig.clear()
    rig.run()
    assert fake.starts
    assert any("needs 30 g" in event for event in rig.events)


def test_spool_emptied_after_upload_stops_the_start(rig):
    fake = rig.add_printer()
    store, spool = loaded(rig, 100)
    queued(rig)
    rig.run()  # staged: the bed is not marked
    store.update(spool.id, remaining=5)
    rig.clear()
    rig.run()
    assert fake.files and not fake.starts


def test_next_copy_waits_when_the_first_used_the_spool(rig):
    fake = rig.add_printer()
    loaded(rig, 40)
    queued(rig, copies=2)
    rig.clear()
    print_one(rig, fake)
    assert len(fake.files) == 1


def test_damaged_file_is_set_aside(tmp_path):
    store = inventory.Inventory(tmp_path)
    store.path.write_text("{nonsense")
    assert store.load() == inventory.Usage()
    assert list(tmp_path.glob("usage.json.damaged-*"))


def test_bad_spool_values_are_refused(tmp_path):
    store = inventory.Inventory(tmp_path)
    with pytest.raises(inventory.InventoryError):
        store.add("x", "PLA", float("nan"))
    with pytest.raises(inventory.InventoryError):
        store.assign("missing", "u1")


def test_no_records_no_rate():
    assert history.summarize([]).success_rate is None
