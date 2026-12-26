"""Start the slicer window."""

import sys
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from fleetslice.gui.window import Window


def main() -> int:
    # The Simulate window has a 3D view of its own, which needs the main one's shaders.
    QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
    application = QApplication(sys.argv)
    application.setStyle("Fusion")
    window = Window()
    window.show()
    window.first_run()
    window.open_paths([Path(argument) for argument in sys.argv[1:]])
    return application.exec()
