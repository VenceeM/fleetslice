"""A vertical slider with a lower and an upper handle, for choosing layers."""

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QWidget

from printbridge.gui import theme

_HANDLE = 14.0


class RangeSlider(QWidget):
    changed = Signal(int, int)  # low, high

    def __init__(self) -> None:
        super().__init__()
        self.setFixedWidth(30)
        self.setMinimumHeight(120)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setToolTip("Layers shown. Drag either handle; Up/Down and PgUp/PgDn also work.")
        self.maximum = self.high = 1
        self.low = 1
        self._active = "high"

    def reset(self, maximum: int) -> None:
        self.maximum = max(1, maximum)
        self.low, self.high = 1, self.maximum
        self.update()
        self.changed.emit(self.low, self.high)

    def set_range(self, low: int, high: int) -> None:
        low = min(max(low, 1), self.maximum)
        high = min(max(high, low), self.maximum)
        if (low, high) != (self.low, self.high):
            self.low, self.high = low, high
            self.update()
            self.changed.emit(low, high)

    def _y(self, value: int) -> float:
        span = self.height() - 2 * _HANDLE
        return _HANDLE + span * (1 - (value - 1) / max(1, self.maximum - 1))

    def _value(self, y: float) -> int:
        span = max(1.0, self.height() - 2 * _HANDLE)
        return round((1 - (y - _HANDLE) / span) * (self.maximum - 1)) + 1

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        x = self.width() / 2
        painter.setBrush(QColor("#45454b"))
        painter.drawRoundedRect(
            QRectF(x - 3, _HANDLE, 6, self.height() - 2 * _HANDLE), 3, 3
        )
        top, bottom = self._y(self.high), self._y(self.low)
        painter.setBrush(QColor(theme.ACCENT))
        painter.drawRect(QRectF(x - 3, top, 6, bottom - top))
        # Offset the handles so both stay grabbable when they meet.
        for centre, shift in ((top, -_HANDLE / 2), (bottom, _HANDLE / 2)):
            painter.drawRoundedRect(QRectF(x - 11, centre + shift - 6, 22, 12), 4, 4)

    def mousePressEvent(self, event) -> None:
        y = event.position().y()
        above = abs(y - (self._y(self.high) - _HANDLE / 2))
        below = abs(y - (self._y(self.low) + _HANDLE / 2))
        self._active = "high" if above <= below else "low"
        self._drag(event.position())

    def mouseMoveEvent(self, event) -> None:
        self._drag(event.position())

    def _drag(self, position: QPointF) -> None:
        offset = _HANDLE / 2 if self._active == "high" else -_HANDLE / 2
        self._move(self._value(position.y() + offset))

    def _move(self, value: int) -> None:
        if self._active == "high":
            self.set_range(self.low, max(value, self.low))
        else:
            self.set_range(min(value, self.high), self.high)

    def step(self, amount: int) -> None:
        self._move((self.high if self._active == "high" else self.low) + amount)

    def wheelEvent(self, event) -> None:
        self.step(1 if event.angleDelta().y() > 0 else -1)

    def keyPressEvent(self, event) -> None:
        steps = {
            Qt.Key.Key_Up: 1, Qt.Key.Key_Down: -1,
            Qt.Key.Key_PageUp: 10, Qt.Key.Key_PageDown: -10,
        }
        if event.key() in steps:
            self.step(steps[event.key()])
        else:
            super().keyPressEvent(event)
