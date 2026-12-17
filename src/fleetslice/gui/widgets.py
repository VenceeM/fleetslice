"""Small widget helpers shared by the panels."""

from collections.abc import Callable

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QComboBox, QLabel, QLayout, QPushButton, QScrollArea, QWidget


def button(text: str, action: Callable[[], object], name: str = "", tip: str = "") -> QPushButton:
    widget = QPushButton(text)
    widget.setObjectName(name)
    widget.setToolTip(tip)
    widget.clicked.connect(lambda _=False: action())
    return widget


def combo(items: tuple[str, ...] = ()) -> QComboBox:
    box = QComboBox()
    # Long profile names must not widen the panel.
    box.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    box.setMinimumContentsLength(10)
    box.addItems(items)
    return box


def heading(text: str) -> QLabel:
    label = QLabel(text)
    label.setObjectName("section")
    return label


def hint(text: str = "") -> QLabel:
    label = QLabel(text)
    label.setObjectName("hint")
    label.setWordWrap(True)
    return label


def scrolling(content: QWidget) -> QScrollArea:
    area = QScrollArea()
    area.setWidgetResizable(True)
    area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    area.setWidget(content)
    return area


def clear_layout(layout: QLayout) -> None:
    while item := layout.takeAt(0):
        if widget := item.widget():
            widget.hide()
            widget.deleteLater()
        elif child := item.layout():
            clear_layout(child)


def swatch_style(colour: str) -> str:
    ink = "black" if QColor(colour).lightness() > 130 else "white"
    return f"background: {colour}; color: {ink}; font-weight: 600; padding: 0;"
