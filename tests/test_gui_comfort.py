"""The helpers for newcomers: plain errors, recent files, simple mode and themes."""

import os

import pytest

from fleetslice import schema
from fleetslice.gui import friendly, recent, theme

QtWidgets = pytest.importorskip("PySide6.QtWidgets")


@pytest.fixture(scope="module")
def application():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def test_known_errors_are_explained_and_others_are_kept():
    assert "Locate Orca" in friendly.explain("Snapmaker Orca was not found")
    assert "Arrange" in friendly.explain("Slicing failed: a.stl overlaps b.stl")
    assert "could not be sliced" in friendly.explain("Slicing failed: code 7")
    assert friendly.explain("toolhead 9 is odd") == "toolhead 9 is odd"


def test_recent_files_are_newest_first_without_repeats_or_missing(tmp_path):
    from PySide6.QtCore import QSettings

    settings = QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat)
    one, two = tmp_path / "one.stl", tmp_path / "two.stl"
    one.write_text("")
    two.write_text("")
    for path in (one, two, one):
        recent.add(settings, [path])
    assert recent.load(settings) == [one.resolve(), two.resolve()]
    one.unlink()
    assert recent.load(settings) == [two.resolve()]


def test_simple_mode_hides_settings_but_never_a_changed_one(application):
    from fleetslice.gui.settings_panel import SettingsPanel

    panel = SettingsPanel(schema.PROCESS, schema.TABS)
    panel.load({})
    panel.set_simple(True)
    assert not panel.rows["layer_height"].isHidden()
    assert panel.rows["outer_wall_speed"].isHidden()
    assert panel.set("outer_wall_speed", "55")
    assert not panel.rows["outer_wall_speed"].isHidden()
    panel.set_simple(False)
    assert panel.advanced.isVisibleTo(panel)


def test_light_theme_and_back():
    try:
        assert theme.apply("light") == "light"
        assert theme.THEMES["light"]["window"] in theme.STYLE
        assert theme.apply("nonsense") == "dark"
    finally:
        theme.apply("dark")


def test_the_setup_applies_the_choices(application, tmp_path, monkeypatch):
    from PySide6.QtCore import QSettings

    from fleetslice import engine
    from fleetslice.gui import window as window_module
    from fleetslice.gui.welcome import WelcomeDialog

    monkeypatch.setenv("FLEETSLICE_CONFIG", str(tmp_path / "printers.json"))
    ini = str(tmp_path / "settings.ini")
    monkeypatch.setattr(
        window_module, "QSettings", lambda *_: QSettings(ini, QSettings.Format.IniFormat)
    )

    def none_found(chosen=None):
        raise engine.EngineError("Snapmaker Orca was not found")

    monkeypatch.setattr(engine, "load_engines", none_found)
    window = window_module.Window()
    try:
        assert "Locate Orca" in window.message.text()
        assert window.slice_blocker().startswith("Choose the slicing program")
        assert not window.slice_button.isEnabled() and window.slice_button.toolTip()
        dialog = WelcomeDialog(window)
        assert "not found" in dialog.engines.text()
        dialog.accept()
        assert window.sidebar.panel.simple and window.settings.value("setup_done")
    finally:
        window.close()
