import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import datetime  # noqa: E402

import numpy as np  # noqa: E402
import pytest  # noqa: E402
from PySide6 import QtWidgets  # noqa: E402

from fleetslice import batch, mesh, orders, paint, quoting, scene  # noqa: E402
from fleetslice.gui.business import BusinessWindow  # noqa: E402


@pytest.fixture(scope="module")
def app():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def box(width=70.0, depth=20.0, height=10.0) -> np.ndarray:
    import manifold3d

    solid = manifold3d.Manifold.cube((width, depth, height)).to_mesh()
    return np.asarray(solid.vert_properties, np.float32)[:, :3][np.asarray(solid.tri_verts)]


def test_orders_are_numbered_kept_and_checked(tmp_path):
    book = orders.Book(tmp_path)
    first = book.save(orders.Order(customer="Ann", item="Stand", total=300, paid=100))
    second = book.save(orders.Order(customer="Jo", item="Caddy", due="2000-01-01"))
    assert (first.number, second.number, first.balance) == (1, 2, 200)
    assert [o.customer for o in orders.Book(tmp_path).orders()] == ["Jo", "Ann"]
    assert second.overdue(datetime.date(2026, 1, 1)) and not first.overdue()
    for bad in ({"customer": ""}, {"printed": 5}, {"due": "soon"}, {"paid": -1}):
        with pytest.raises(orders.OrderError):
            book.save(orders.Order(**{"customer": "a", "item": "b"} | bad))
    book.remove(first.id)
    assert len(book.orders()) == 1


def test_a_damaged_book_is_set_aside(tmp_path):
    (tmp_path / "business.json").write_text("{broken")
    assert orders.Book(tmp_path).orders() == []
    assert list(tmp_path.glob("business.json.damaged-*"))


def test_csv_cells_cannot_run_as_formulas(tmp_path):
    orders.export_csv([orders.Order(customer="=1+1", item="x")], tmp_path / "o.csv")
    assert "'=1+1" in (tmp_path / "o.csv").read_text()


def test_price_covers_cost_markup_and_rounding():
    rates = quoting.Rates(per_kg=1000, per_kwh=10, watts=100, machine_per_hour=10,
                          labor_per_hour=60, setup_minutes=10, minutes_per_item=5,
                          failure_percent=10, markup_percent=100, round_to=5)
    quote = quoting.price(2, 100, 5, rates)
    assert quote.cost == pytest.approx((100 + 5 + 50) * 1.1 + 20)
    assert (quote.unit_price, quote.total) == (195, 390)
    assert quoting.price(1, 0, 0, quoting.Rates(minimum_price=500)).total == 500
    page = quoting.customer_html(quote, rates, "<Ann>", "Stand", "2026-01-01")
    assert "&lt;Ann&gt;" in page and "Profit" not in page and "390.00" in page


def test_a_pasted_list_with_headings_and_numbers():
    found = batch.parse("Color: Avocado Green\n1) M'Ann\n8 ) Jo x2\n\nBen - yellow, black")
    assert [(p.name, p.colour, p.text_colour) for p in found] == [
        ("M'Ann", "avocado green", "white"), *[("Jo", "avocado green", "white")] * 2,
        ("Ben", "yellow", "black"),
    ]
    with pytest.raises(batch.BatchError):
        batch.parse("A - plaid")


def test_one_colour_to_a_plate_with_painted_lettering(app, tmp_path):
    pieces = batch.parse("Ann - purple\nBo - yellow, black\nCy - purple")
    plates, _ = batch.build(box(), pieces, batch.Style(), scene.Bed())
    assert [[p.name for p in b.pieces] for b in plates] == [["Ann", "Cy"], ["Bo"]]
    item = plates[0].plate.objects[0]
    assert item.size[2] == pytest.approx(11, abs=0.01)
    assert paint.used(item) == {plates[0].heads["purple"], plates[0].heads["white"]}
    assert not plates[0].plate.problems()
    written = batch.save(plates, tmp_path / "out")
    again = mesh.load(written[0])
    assert len(again) == 2 and again[0].paint
    assert "Plate 2" in (tmp_path / "out" / "load_guide.txt").read_text()


def test_many_pieces_spill_on_to_more_plates_on_a_small_single_colour_bed(app):
    bed = scene.Bed(0, 0, 180, 180, 180, toolheads=1)
    plates, _ = batch.build(box(), batch.parse("Color: red\nMo x20"), batch.Style(), bed)
    assert sum(len(b.pieces) for b in plates) == 20 and len(plates) > 1
    assert all(not b.plate.problems() and paint.used(b.plate.objects[0]) == {1} for b in plates)


def test_the_window_prices_and_makes_plates(app, tmp_path):
    shown = []
    figures = [(1, 60.0, 3.0), (2, 40.0, 2.0)]
    window = BusinessWindow(orders.Book(tmp_path), scene.Bed, lambda done: done(figures, ""),
                            lambda plates, index: shown.append(plates))
    window.quote.add_sliced()
    window.quote.customer.setText("Ann")
    window.quote.write_pdf(tmp_path / "q.pdf")
    assert (tmp_path / "q.pdf").read_bytes().startswith(b"%PDF")
    stl = tmp_path / "box.stl"
    data = np.zeros(len(box()), mesh._BINARY_FACE)
    data["corners"] = box()
    stl.write_bytes(bytes(80) + len(data).to_bytes(4, "little") + data.tobytes())
    window.batch.model = stl
    window.batch.names.setPlainText("Ann - red\nBo - blue")
    window.batch.make()
    window.batch.open_selected()
    assert window.batch.list.count() == 2 and len(shown[0]) == 2


def test_a_project_keeps_its_plates_colours_and_painted_supports(app, tmp_path):
    from fleetslice.gui.document import Document

    path = tmp_path / "two.3mf"
    plate = scene.Plate()
    item = plate.add(box(), "Ann")
    item.supports = (item.triangles, {0: "4"})
    scene.export_3mf(plate, path)
    assert mesh.load(path)[0].supports == {0: "4"}
    config = (
        '<config><object id="1"><metadata key="extruder" value="1"/></object>'
        '<plate><model_instance><metadata key="object_id" value="1"/>'
        '<metadata key="instance_id" value="0"/></model_instance></plate><plate>'
        '<model_instance><metadata key="object_id" value="1"/>'
        '<metadata key="instance_id" value="1"/></model_instance></plate></config>'
    )
    import zipfile

    with zipfile.ZipFile(path) as source:
        files = {name: source.read(name) for name in source.namelist()}
    model = files["3D/3dmodel.model"].replace(b"</build>", b'<item objectid="1"/></build>')
    files["3D/3dmodel.model"] = model
    files["Metadata/model_settings.config"] = config.encode()
    files["Metadata/project_settings.config"] = (
        b'{"filament_colour": ["#112233"], "wall_loops": "3", "printer_model": "x"}'
    )
    with zipfile.ZipFile(path, "w") as target:
        for name, data in files.items():
            target.writestr(name, data)
    assert mesh.project_info(path) == mesh.ProjectInfo(("#112233",), {"wall_loops": "3"})
    document = Document()
    document.add_file(path)
    assert [len(p.objects) for p in document.plates] == [1, 1] and document.index == 0
    saved = document.project(None)
    assert [p.plate for p in saved.objects] == [0, 1]
    again = Document()
    again.open_project(saved)
    assert [len(p.objects) for p in again.plates] == [1, 1]
    assert again.plates[1].objects[0].supports
    again.remove_plate()
    assert len(again.plates) == 1


def test_each_plate_keeps_its_slice_until_it_changes(app):
    from types import SimpleNamespace

    from fleetslice.gui.document import Document
    from fleetslice.gui.jobs import Jobs

    class Host(Jobs):
        def __init__(self):
            self.document, self.slices, self.result, self.slicing = Document(), {}, None, None
            self.slicer = SimpleNamespace(busy=False)

        def show_result(self, result):
            self.result = result

        def say(self, text):
            pass

    host, discarded = Host(), []
    for number in (0, 1):
        if number:
            host.document.add_plate()
        with host.document.editing() as plate:
            plate.add(box(), "Ann")
        result = SimpleNamespace(discard=lambda number=number: discarded.append(number))
        host.slices[id(plate)] = plate, host.plate_state(plate), result
    host.document.switch(0)
    host.forget_changed_plates()
    assert not discarded and host.result is host.slice_of(host.document.plates[0])
    with host.document.editing() as plate:
        plate.objects[0].x += 5
    host.forget_changed_plates()
    assert discarded == [0] and host.result is None
    assert host.slice_of(host.document.plates[1])
