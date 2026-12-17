"""Colours and widget styling."""

ACCENT = "#009688"
MODEL = "#d0d4d8"
FILAMENT_COLOURS = ("#e6e6e6", "#e53935", "#1e88e5", "#fdd835")

# Feature name in the G-code -> colour in the preview.
FEATURES = {
    "Outer wall": "#ff7d38",
    "Inner wall": "#ffe64d",
    "Overhang wall": "#1f1fff",
    "Sparse infill": "#b03029",
    "Internal solid infill": "#9654cc",
    "Top surface": "#f04040",
    "Bottom surface": "#665cc7",
    "Bridge": "#4d80ba",
    "Internal Bridge": "#69a6d6",
    "Gap infill": "#ffffff",
    "Support": "#00ff00",
    "Support interface": "#008000",
    "Brim": "#003b6e",
    "Skirt": "#00876e",
    "Prime tower": "#b3e3ab",
}
OTHER_FEATURE = "#808080"

STYLE = f"""
QWidget {{ background: #2d2d31; color: #e6e6e6; font-size: 13px; }}
QLabel, QCheckBox {{ background: transparent; }}
#topbar, #topbar QWidget {{ background: #1f1f22; }}
#section {{ background: #36363b; font-weight: 600; padding: 7px 10px; border-radius: 4px; }}
QPushButton {{ background: #45454b; border: none; border-radius: 4px; padding: 7px 14px; }}
QPushButton:hover {{ background: #55555c; }}
QPushButton:disabled {{ color: #75757a; background: #38383d; }}
QPushButton#primary {{ background: {ACCENT}; color: white; font-weight: 600; }}
QPushButton#primary:disabled {{ background: #2f5551; color: #8aa; }}
QPushButton#tab {{ background: transparent; padding: 9px 22px; border-radius: 0; }}
QPushButton#tab:checked {{ background: {ACCENT}; color: white; }}
QPushButton#tab:disabled {{ color: #66666b; }}
QComboBox, QSpinBox {{ background: #222226; border: 1px solid #4a4a50; border-radius: 4px;
    padding: 4px 8px; }}
QComboBox:focus, QSpinBox:focus {{ border-color: {ACCENT}; }}
QComboBox QAbstractItemView {{ background: #222226; selection-background-color: {ACCENT}; }}
QSlider::groove:vertical {{ width: 6px; background: #45454b; border-radius: 3px; }}
QSlider::handle:vertical {{ height: 14px; margin: 0 -6px; background: {ACCENT};
    border-radius: 4px; }}
"""
