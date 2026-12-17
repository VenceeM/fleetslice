"""Searchable settings with tabs, built from the schema: for the plate, an object or a filament.

The panel keeps only what differs from the base values (a preset), and every value it hands
out has passed the schema.
"""

from collections.abc import Callable, Mapping, Sequence

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QRegularExpressionValidator
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QSpinBox,
    QTabBar,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from fleetslice import schema
from fleetslice.gui import theme
from fleetslice.gui.widgets import heading, hint, scrolling


class _Calm:
    """The wheel scrolls the list, and changes a value only once its box has been clicked."""

    def wheelEvent(self, event) -> None:
        if self.hasFocus():
            super().wheelEvent(event)
        else:
            event.ignore()


class Whole(_Calm, QSpinBox):
    pass


class Decimal(_Calm, QDoubleSpinBox):
    def textFromValue(self, value: float) -> str:
        text = self.locale().toString(value, "f", self.decimals())
        point = self.locale().decimalPoint()
        return text.rstrip("0").rstrip(point) if point in text else text


class Choice(_Calm, QComboBox):
    pass


def _number(text: str) -> float | None:
    try:
        return float(text.rstrip("%"))
    except ValueError:
        return None


def _decimals(setting: schema.Setting) -> int:
    finest = setting.default.partition(".")[2]
    return max(3 if setting.high <= 2 else 2, len(finest))


class Row(QWidget):
    edited = Signal()
    reset = Signal()

    def __init__(self, setting: schema.Setting) -> None:
        super().__init__()
        self.setting = setting
        self.available = True
        line = QHBoxLayout(self)
        line.setContentsMargins(0, 0, 0, 0)
        line.setSpacing(4)
        self.label = QLabel(setting.label)
        self.label.setWordWrap(True)
        self.editor = self._editor()
        self.editor.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.editor.setFixedWidth(132)
        tip = setting.tip
        if setting.kind == schema.FLEX:
            tip += " A number, or a percentage."
        for widget in (self.label, self.editor):
            widget.setToolTip(f"<p>{tip}</p>")
        self.revert = QToolButton(text="↺", autoRaise=True)
        self.revert.setToolTip("Back to the preset's value")
        self.revert.clicked.connect(self.reset)
        self.revert.setFixedWidth(22)
        line.addWidget(self.label, 1)
        line.addWidget(self.editor)
        line.addWidget(self.revert)

    def _editor(self) -> QWidget:
        s = self.setting
        if s.kind == schema.BOOL:
            box = QCheckBox("Enable")
            box.toggled.connect(lambda _: self.edited.emit())
        elif s.kind == schema.CHOICE:
            box = Choice()
            box.setSizeAdjustPolicy(
                QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
            )
            box.setMinimumContentsLength(8)
            for text, value in s.choices:
                box.addItem(text, value)
            box.currentIndexChanged.connect(lambda _: self.edited.emit())
        elif s.kind == schema.FLEX:
            box = QLineEdit()
            box.setValidator(QRegularExpressionValidator(r"\d{0,5}(\.\d{0,3})?%?", box))
            box.editingFinished.connect(self.edited)
        else:
            whole = s.kind in (schema.INT, schema.PERCENT)
            box = Whole() if whole else Decimal()
            if whole:
                box.setRange(int(s.low), int(s.high))
            else:
                box.setDecimals(_decimals(s))
                box.setRange(s.low, s.high)
                box.setSingleStep(10 ** -min(2, _decimals(s)) if s.high <= 5 else 1)
            box.setSuffix(f" {s.unit}" if s.unit else "")
            box.setButtonSymbols(box.ButtonSymbols.NoButtons)
            box.setKeyboardTracking(False)  # no value is taken from a half typed number
            box.valueChanged.connect(lambda _: self.edited.emit())
        return box

    def value(self) -> str:
        s, box = self.setting, self.editor
        if s.kind == schema.BOOL:
            return "1" if box.isChecked() else "0"
        if s.kind == schema.CHOICE:
            return str(box.currentData())
        if s.kind == schema.FLEX:
            return box.text()
        if s.kind == schema.FLOAT:
            return f"{round(box.value(), box.decimals()):g}"
        return f"{box.value()}%" if s.kind == schema.PERCENT else str(box.value())

    def show_value(self, value: str) -> None:
        s, box = self.setting, self.editor
        box.blockSignals(True)
        if s.kind == schema.BOOL:
            box.setChecked(value == "1")
        elif s.kind == schema.CHOICE:
            if box.findData(value) < 0:
                box.addItem(value, value)
            box.setCurrentIndex(box.findData(value))
        elif s.kind == schema.FLEX:
            box.setText(value)
        elif (number := _number(value)) is not None:
            # A preset may hold what may not be typed; show it as it is.
            box.setRange(*(
                type(box.value())(f(edge, number))
                for f, edge in ((min, box.minimum()), (max, box.maximum()))
            ))
            box.setValue(round(number) if isinstance(box, QSpinBox) else number)
        box.blockSignals(False)

    def limit(self, low: float, high: float) -> None:
        # Clamping what is shown is not the user changing it; show_value puts it back.
        self.editor.blockSignals(True)
        if isinstance(self.editor, QSpinBox):
            self.editor.setRange(int(low), int(high))
        elif isinstance(self.editor, QDoubleSpinBox):
            self.editor.setRange(low, high)
        self.editor.blockSignals(False)


# What the simple mode shows; anything the user has changed is shown as well.
SIMPLE = frozenset({
    "layer_height", "wall_loops", "sparse_infill_density", "sparse_infill_pattern",
    "enable_support", "support_type", "brim_type",
})


class SettingsPanel(QWidget):
    changed = Signal()

    def __init__(
        self, settings: Sequence[schema.Setting], tabs: Sequence[str] = (), search: bool = True
    ) -> None:
        super().__init__()
        self.settings = {s.key: s for s in settings}
        self.base: dict[str, str] = {}
        self.stated: set[str] = set()  # keys the profile itself gives a value
        self._overrides: dict[str, str] = {}
        self.pinned: set[str] = set()  # kept even when equal to the preset's value
        self.unused: frozenset[str] = frozenset()  # settings that do not apply to the printer
        self.simple = False
        self._search_row = search
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(4)

        self.search = QLineEdit(placeholderText="Search settings…", clearButtonEnabled=True)
        self.search.textChanged.connect(lambda _: self._filter())
        self.advanced = QCheckBox("Advanced")
        self.advanced.setToolTip("Show every setting")
        self.advanced.toggled.connect(lambda _: self._filter())
        top = QHBoxLayout()
        top.addWidget(self.search, 1)
        top.addWidget(self.advanced)
        if search:
            column.addLayout(top)
        self.tabs = QTabBar(expanding=False, drawBase=False)
        self.tabs.setObjectName("settingtabs")
        for name in tabs:
            self.tabs.addTab(name)
        self.tabs.currentChanged.connect(lambda _: self._filter())
        self.tabs.setVisible(bool(tabs))
        column.addWidget(self.tabs)

        page = QWidget()
        rows = QVBoxLayout(page)
        rows.setContentsMargins(0, 0, 4, 0)
        rows.setSpacing(3)
        self.rows: dict[str, Row] = {}
        self._headings: dict[tuple[str, str], QLabel] = {}
        for setting in settings:
            place = setting.tab, setting.group
            if place not in self._headings:
                self._headings[place] = heading(setting.group)
                rows.addWidget(self._headings[place])
            row = Row(setting)
            row.edited.connect(lambda key=setting.key: self._edited(key))
            row.reset.connect(lambda key=setting.key: self.reset(key))
            row.show_value(setting.default)
            self.rows[setting.key] = row
            rows.addWidget(row)
        self.nothing = hint("No setting matches.")
        rows.addWidget(self.nothing)
        rows.addStretch()
        self.area = scrolling(page)
        column.addWidget(self.area, 1)
        self._filter()

    # Values

    def overrides(self) -> dict[str, str]:
        return dict(self._overrides)

    def value(self, key: str) -> str:
        return self._overrides.get(key, self.base.get(key, self.settings[key].default))

    def load(self, profile: Mapping, overrides: Mapping[str, str] | None = None) -> None:
        """Show a profile's values as the base, with these changes on top."""
        self.base, self.stated = {}, set()
        for key, setting in self.settings.items():
            found = profile.get(key)
            if isinstance(found, list):
                found = found[0] if found else None
            if isinstance(found, str) and found not in ("", "nil"):
                self.stated.add(key)
                if setting.kind == schema.PERCENT and not found.endswith("%"):
                    found += "%"
                self.base[key] = found
            else:
                self.base[key] = setting.default
        self._overrides = {
            k: v for k, v in (overrides or {}).items()
            if k in self.settings and self.settings[k].valid(v)
        }
        self._show()

    def set(self, key: str, value: str) -> bool:
        """Change one setting. False if it is unknown or the value is not allowed."""
        setting = self.settings.get(key)
        if setting is None or not setting.valid(value):
            return False
        same = key in self.stated and self._same(value, self.base[key])
        if same and key not in self.pinned:
            self._overrides.pop(key, None)
        else:
            self._overrides[key] = value
        self._show([key])
        return True

    def forget(self, *keys: str) -> None:
        for key in keys:
            self._overrides.pop(key, None)
        self._show(keys)

    def reset(self, key: str) -> None:
        self.forget(key)
        self.changed.emit()

    def reset_all(self) -> None:
        self._overrides = {}
        self._show()
        self.changed.emit()

    def set_limits(self, limits: Callable[[schema.Setting], tuple[float, float]]) -> None:
        for row in self.rows.values():
            row.limit(*limits(row.setting))
        self._show()

    def set_unused(self, keys: frozenset[str]) -> None:
        self.unused = keys
        self._filter()

    def set_simple(self, simple: bool) -> None:
        self.simple = simple
        self.search.setVisible(self._search_row and not simple)
        self.advanced.setVisible(self._search_row and not simple)
        self.tabs.setVisible(self.tabs.count() > 0 and not simple)
        if simple:
            self.search.clear()
        self._filter()

    def set_available(self, key: str, available: bool, why: str = "") -> None:
        row = self.rows[key]
        row.available = available
        row.editor.setEnabled(available)
        if why:
            row.editor.setToolTip(why)

    @staticmethod
    def _same(one: str, other: str) -> bool:
        if one == other:
            return True
        first, second = _number(one), _number(other)
        return first is not None and first == second and one.endswith("%") == other.endswith("%")

    def _edited(self, key: str) -> None:
        value = self.rows[key].value()
        if not self.set(key, value):
            self._show([key])  # out of range: put back what was there
            return
        self.changed.emit()

    # Display

    def _show(self, keys: Sequence[str] | None = None) -> None:
        for key in self.rows if keys is None else keys:
            row = self.rows.get(key)
            if row is None:
                continue
            row.show_value(self.value(key))
            changed = key in self._overrides
            row.label.setStyleSheet(
                f"color: {theme.MODIFIED}; font-weight: 600;" if changed else ""
            )
            # Keeps its space, so that rows do not move when a value changes.
            row.revert.setEnabled(changed)
            row.revert.setText("↺" if changed else "")
        self._filter()

    def _filter(self) -> None:
        if not hasattr(self, "nothing"):
            return
        wanted = self.search.text().strip().lower()
        tab = self.tabs.tabText(self.tabs.currentIndex()) if self.tabs.count() else ""
        shown: set[tuple[str, str]] = set()
        for key, row in self.rows.items():
            s = row.setting
            if self.simple:
                visible = key in SIMPLE or key in self._overrides
            elif wanted:
                text = f"{s.label} {s.group} {s.tab} {s.tip} {s.key.replace('_', ' ')}".lower()
                visible = all(word in text for word in wanted.split())
            else:
                here = not tab or s.tab == tab
                visible = here and (
                    not s.advanced or self.advanced.isChecked() or key in self._overrides
                )
            visible = visible and key not in self.unused
            row.setVisible(visible)
            if visible:
                shown.add((s.tab, s.group))
        for place, label in self._headings.items():
            label.setText(f"{place[0]} › {place[1]}" if wanted and self.tabs.count() else place[1])
            label.setVisible(place in shown)
        self.tabs.setEnabled(not wanted)
        self.nothing.setVisible(not shown)
