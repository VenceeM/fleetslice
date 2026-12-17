"""The warnings under the 3D view."""

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget

from fleetslice import checks
from fleetslice.gui import theme
from fleetslice.gui.widgets import button, clear_layout, scrolling

_ICONS = {checks.ERROR: "✖", checks.WARNING: "▲", checks.INFO: "●"}


class NoticePanel(QWidget):
    apply_requested = Signal(dict)  # process settings
    repair_requested = Signal()  # the open-mesh warning

    def __init__(self) -> None:
        super().__init__()
        content = QWidget()
        self.rows = QVBoxLayout(content)
        self.rows.setContentsMargins(10, 4, 10, 4)
        self.rows.setSpacing(3)
        self.rows.setAlignment(Qt.AlignmentFlag.AlignTop)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(scrolling(content))
        self.notices: list[checks.Notice] = []
        self.hide()

    def show_notices(self, notices: list[checks.Notice]) -> None:
        self.notices = notices
        clear_layout(self.rows)
        for notice in notices:
            line = QWidget()
            row = QHBoxLayout(line)
            row.setContentsMargins(0, 0, 0, 0)
            icon = QLabel(_ICONS[notice.severity])
            icon.setStyleSheet(f"color: {theme.SEVERITY[notice.severity]};")
            icon.setFixedWidth(16)
            row.addWidget(icon, 0, Qt.AlignmentFlag.AlignTop)
            text = QLabel(f"{notice.message} {notice.suggestion}".strip())
            text.setTextFormat(Qt.TextFormat.PlainText)
            text.setWordWrap(True)
            row.addWidget(text, 1)
            if notice.changes:
                changes = dict(notice.changes)
                tip = ", ".join(f"{k} = {v}" for k, v in changes.items())
                fix = button("Apply", lambda c=changes: self.apply_requested.emit(c), tip=tip)
                row.addWidget(fix, 0, Qt.AlignmentFlag.AlignTop)
            if notice.code == "not-watertight":
                fix = button("Repair", self.repair_requested.emit,
                             tip="Close holes and fix faults; Undo brings the old shape back")
                row.addWidget(fix, 0, Qt.AlignmentFlag.AlignTop)
            self.rows.addWidget(line)
        self.setVisible(bool(notices))
        self.setFixedHeight(min(130, 14 + 34 * len(notices)))
