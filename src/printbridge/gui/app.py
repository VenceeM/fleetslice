"""Start the slicer window."""

import sys
from pathlib import Path

from PySide6.QtWidgets import QApplication

from printbridge.gui.window import Window


def main() -> int:
    application = QApplication(sys.argv)
    application.setStyle("Fusion")
    window = Window()
    window.show()
    window.open_paths([Path(argument) for argument in sys.argv[1:]])
    return application.exec()
