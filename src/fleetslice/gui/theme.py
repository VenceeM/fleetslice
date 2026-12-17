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

STYLE = f"""
QWidget {{ background: #2d2d31; color: #e6e6e6; font-size: 13px; }}
QLabel, QCheckBox {{ background: transparent; }}
QToolTip {{ background: #1f1f22; color: #e6e6e6; border: 1px solid #55555c; }}
#topbar, #topbar QLabel {{ background: #1f1f22; }}
#viewbar, #viewbar QLabel {{ background: #28282c; }}
#section {{ background: #36363b; font-weight: 600; padding: 6px 10px; border-radius: 4px; }}
#hint {{ color: #9a9aa0; }}
#empty {{ background: #2a2a2f; border: 2px dashed #5a5a62; border-radius: 10px; }}
QPushButton {{ background: #45454b; border: 1px solid transparent; border-radius: 4px;
    padding: 5px 12px; }}
QPushButton:hover {{ background: #55555c; }}
QPushButton:focus {{ border-color: {ACCENT}; }}
QPushButton:checked {{ background: {ACCENT}; color: white; }}
QPushButton:disabled {{ color: #75757a; background: #38383d; }}
QPushButton#primary {{ background: {ACCENT}; color: white; font-weight: 600; padding: 6px 18px; }}
QPushButton#primary:disabled {{ background: #2f5551; color: #8aa; }}
QPushButton#flat {{ background: transparent; }}
QPushButton#flat:hover {{ background: #45454b; }}
QPushButton#flat:disabled {{ color: #66666b; }}
QPushButton::menu-indicator {{ width: 0; }}
QPushButton#tab {{ background: transparent; padding: 8px 24px; border-radius: 0; border: none; }}
QPushButton#tab:checked {{ background: {ACCENT}; color: white; font-weight: 600; }}
QPushButton#tab:disabled {{ color: #66666b; }}
QComboBox, QSpinBox, QDoubleSpinBox, QLineEdit {{ background: #222226; border: 1px solid #4a4a50;
    border-radius: 4px; padding: 3px 6px; min-height: 18px; }}
QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus, QLineEdit:focus {{ border-color: {ACCENT}; }}
QComboBox:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled, QLineEdit:disabled {{
    color: #75757a; }}
QComboBox QAbstractItemView {{ background: #222226; selection-background-color: {ACCENT}; }}
QListWidget {{ background: #222226; border: 1px solid #4a4a50; border-radius: 4px; }}
QListWidget::item {{ padding: 4px; }}
QListWidget::item:selected {{ background: {ACCENT}; color: white; }}
QTabBar#settingtabs::tab {{ padding: 5px 9px; }}
QToolButton {{ background: transparent; border: none; color: {MODIFIED}; }}
QDoubleSpinBox:disabled, QCheckBox:disabled {{ color: #75757a; }}
QTabWidget::pane {{ border: none; border-top: 1px solid #4a4a50; }}
QTabBar {{ qproperty-drawBase: 0; }}
QCheckBox::indicator {{ width: 13px; height: 13px; border: 1px solid #8a8a92; border-radius: 3px;
    background: #222226; }}
QCheckBox::indicator:checked {{ background: {ACCENT}; border: 3px solid #222226;
    width: 9px; height: 9px; }}
QTabBar::tab {{ background: transparent; padding: 6px 14px; border-bottom: 2px solid transparent; }}
QTabBar::tab:selected {{ border-bottom-color: {ACCENT}; font-weight: 600; }}
QMenu {{ background: #222226; border: 1px solid #4a4a50; }}
QMenu::item {{ padding: 6px 28px 6px 16px; }}
QMenu::item:selected {{ background: {ACCENT}; }}
QMenu::item:disabled {{ color: #66666b; }}
QScrollArea {{ border: none; }}
#card {{ background: #35353a; border: 1px solid #4a4a50; border-radius: 8px; }}
#card QWidget {{ background: transparent; }}
#card QPushButton {{ background: #45454b; padding: 4px 9px; }}
#card QPushButton#primary {{ background: {ACCENT}; }}
#card QPushButton:disabled {{ background: #38383d; }}
#card QProgressBar {{ background: #222226; }}
QProgressBar {{ background: #222226; border: none; border-radius: 4px; text-align: center; }}
QProgressBar::chunk {{ background: {ACCENT}; border-radius: 4px; }}
QScrollBar:vertical {{ width: 8px; background: transparent; margin: 0; }}
QScrollBar::handle:vertical {{ background: #5a5a62; border-radius: 4px; min-height: 24px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; width: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
"""
