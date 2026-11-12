"""GUI entry point."""

import logging
import sys

from PySide6.QtWidgets import QApplication

from tonspur.gui import settings, theme
from tonspur.gui.theme import Text
from tonspur.gui.widgets import app_icon
from tonspur.gui.window import MainWindow


def prepare(app: QApplication) -> None:
    """Fonts, base font, style sheet and icon; once per application."""
    app.setOrganizationName(settings.ORGANIZATION)
    app.setApplicationName(settings.APPLICATION)
    theme.load_fonts()
    app.setFont(theme.font(Text.BODY))
    app.setStyleSheet(theme.STYLESHEET)
    app.setWindowIcon(app_icon())


def main() -> int:
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s: %(message)s")
    app = QApplication(sys.argv)
    prepare(app)
    window = MainWindow(settings=settings.user_settings())
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
