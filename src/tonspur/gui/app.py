"""GUI entry point."""

import sys

from PySide6.QtWidgets import QApplication, QMainWindow

# Minimum window size in logical pixels, see docs/design.md ("Fenster").
MIN_WIDTH = 1200
MIN_HEIGHT = 660


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("Tonspur")

    window = QMainWindow()
    window.setWindowTitle("Tonspur")
    window.setMinimumSize(MIN_WIDTH, MIN_HEIGHT)
    window.show()

    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
