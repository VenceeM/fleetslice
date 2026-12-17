"""Colours and widget styling."""

ACCENT = "#009688"
BED = "#46464d"
VIEW = "#33333a"
FILAMENT_COLOURS = ("#e6e6e6", "#e53935", "#1e88e5", "#fdd835")
SEVERITY = {"error": "#ef5350", "warning": "#ffb74d", "info": "#64b5f6"}
MODIFIED = "#ffb74d"

# Feature name in the G-code -> colour in the preview.
FEATURES = {
    "Outer wall": "#ff7d38",
    "Inner wall": "#ffe64d",
    "Overhang wall": "#4f6dff",
    "Sparse infill": "#b03029",
    "Internal solid infill": "#9654cc",
    "Top surface": "#f04040",
    "Bottom surface": "#665cc7",
    "Bridge": "#4d80ba",
    "Internal Bridge": "#69a6d6",
    "Gap infill": "#ffffff",
    "Support": "#00ff00",
    "Support interface": "#008000",
    "Brim": "#2a6fb0",
    "Skirt": "#00876e",
    "Prime tower": "#b3e3ab",
}
OTHER_FEATURE = "#909090"
# Slow to fast.
SPEED_RAMP = ("#2c4bd8", "#00a6c8", "#2fbf5b", "#e8d21d", "#f57c1f", "#d62828")

# Colours that differ between the dark and the light theme.
THEMES = {
    "dark": {
        "window": "#2d2d31", "text": "#e6e6e6", "bar": "#1f1f22", "hover": "#55555c",
        "subbar": "#28282c", "section": "#36363b", "hint": "#9a9aa0", "panel": "#2a2a2f",
        "scroll": "#5a5a62", "button": "#45454b", "dim": "#75757a", "off": "#38383d",
        "field": "#222226", "border": "#4a4a50", "card": "#35353a",
        "primary_off": "#2f5551", "primary_off_text": "#88aaaa",
        "bed": "#46464d", "view": "#33333a", "modified": "#ffb74d",
        "error": "#ef5350", "warning": "#ffb74d", "info": "#64b5f6",
    },
    "light": {
        "window": "#f3f3f5", "text": "#1d1d20", "bar": "#e4e4e8", "hover": "#cfcfd6",
        "subbar": "#ebebee", "section": "#dedee3", "hint": "#55555e", "panel": "#ffffff",
        "scroll": "#b4b4bc", "button": "#dbdbe1", "dim": "#8c8c94", "off": "#e8e8ec",
        "field": "#ffffff", "border": "#bcbcc4", "card": "#ffffff",
        "primary_off": "#b7d8d4", "primary_off_text": "#56706d",
        "bed": "#b9bac2", "view": "#d6d7dc", "modified": "#a65f00",
        "error": "#c62828", "warning": "#a65f00", "info": "#1565c0",
    },
}


def style(c: dict[str, str]) -> str:
    return f"""
QWidget {{ background: {c['window']}; color: {c['text']}; font-size: 13px; }}
QLabel, QCheckBox {{ background: transparent; }}
QToolTip {{ background: {c['bar']}; color: {c['text']}; border: 1px solid {c['hover']}; }}
#topbar, #topbar QLabel {{ background: {c['bar']}; }}
#viewbar, #viewbar QLabel {{ background: {c['subbar']}; }}
#viewbar QPushButton {{ padding: 5px 7px; }}
#section {{ background: {c['section']}; font-weight: 600; padding: 6px 10px; border-radius: 4px; }}
#hint {{ color: {c['hint']}; }}
#empty {{ background: {c['panel']}; border: 2px dashed {c['scroll']}; border-radius: 10px; }}
QPushButton {{ background: {c['button']}; border: 1px solid transparent; border-radius: 4px;
    padding: 5px 12px; }}
QPushButton:hover {{ background: {c['hover']}; }}
QPushButton:focus {{ border-color: {ACCENT}; }}
QPushButton:checked {{ background: {ACCENT}; color: white; }}
QPushButton:disabled {{ color: {c['dim']}; background: {c['off']}; }}
QPushButton#primary {{ background: {ACCENT}; color: white; font-weight: 600; padding: 6px 18px; }}
QPushButton#primary:disabled {{ background: {c['primary_off']}; color: {c['primary_off_text']}; }}
QPushButton#flat {{ background: transparent; }}
QPushButton#flat:hover {{ background: {c['button']}; }}
QPushButton#flat:disabled {{ color: {c['dim']}; }}
QPushButton::menu-indicator {{ width: 0; }}
QPushButton#tab {{ background: transparent; padding: 8px 24px; border-radius: 0; border: none; }}
QPushButton#tab:checked {{ background: {ACCENT}; color: white; font-weight: 600; }}
QPushButton#tab:disabled {{ color: {c['dim']}; }}
QComboBox, QSpinBox, QDoubleSpinBox, QLineEdit {{ background: {c['field']};
    border: 1px solid {c['border']};
    border-radius: 4px; padding: 3px 6px; min-height: 18px; }}
QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus, QLineEdit:focus {{ border-color: {ACCENT}; }}
QComboBox:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled, QLineEdit:disabled {{
    color: {c['dim']}; }}
QComboBox QAbstractItemView {{ background: {c['field']}; selection-background-color: {ACCENT}; }}
QListWidget {{ background: {c['field']}; border: 1px solid {c['border']}; border-radius: 4px; }}
QListWidget::item {{ padding: 4px; }}
QListWidget::item:selected {{ background: {ACCENT}; color: white; }}
QTabBar#settingtabs::tab {{ padding: 5px 9px; }}
QToolButton {{ background: transparent; border: none; color: {MODIFIED}; }}
QDoubleSpinBox:disabled, QCheckBox:disabled {{ color: {c['dim']}; }}
QTabWidget::pane {{ border: none; border-top: 1px solid {c['border']}; }}
QTabBar {{ qproperty-drawBase: 0; }}
QCheckBox::indicator {{ width: 13px; height: 13px;
    border: 1px solid {c['hint']}; border-radius: 3px;
    background: {c['field']}; }}
QCheckBox::indicator:checked {{ background: {ACCENT}; border: 3px solid {c['field']};
    width: 9px; height: 9px; }}
QTabBar::tab {{ background: transparent; padding: 6px 14px; border-bottom: 2px solid transparent; }}
QTabBar::tab:selected {{ border-bottom-color: {ACCENT}; font-weight: 600; }}
QMenu {{ background: {c['field']}; border: 1px solid {c['border']}; }}
QMenu::item {{ padding: 6px 28px 6px 16px; }}
QMenu::item:selected {{ background: {ACCENT}; }}
QMenu::item:disabled {{ color: {c['dim']}; }}
QScrollArea {{ border: none; }}
#card {{ background: {c['card']}; border: 1px solid {c['border']}; border-radius: 8px; }}
#card QWidget {{ background: transparent; }}
#card QPushButton {{ background: {c['button']}; padding: 4px 9px; }}
#card QPushButton#primary {{ background: {ACCENT}; }}
#card QPushButton:disabled {{ background: {c['off']}; }}
#card QProgressBar {{ background: {c['field']}; }}
QProgressBar {{ background: {c['field']}; border: none; border-radius: 4px; text-align: center; }}
QProgressBar::chunk {{ background: {ACCENT}; border-radius: 4px; }}
QScrollBar:vertical {{ width: 8px; background: transparent; margin: 0; }}
QScrollBar::handle:vertical {{ background: {c['scroll']}; border-radius: 4px; min-height: 24px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; width: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
"""


def apply(name: str) -> str:
    """Make a theme current and return its name; unknown names give the dark one."""
    global BED, VIEW, MODIFIED, STYLE
    name = name if name in THEMES else "dark"
    colours = THEMES[name]
    BED, VIEW, MODIFIED = colours["bed"], colours["view"], colours["modified"]
    SEVERITY.update({k: colours[k] for k in ("error", "warning", "info")})
    STYLE = style(colours)
    return name


STYLE = style(THEMES["dark"])
