#!/usr/bin/env python3
import os
import sys
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication
from iam.ui.main_window import MainWindow


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("RAR Incremental Updater")
    app.setOrganizationName("IAM")
    icon_path = os.path.join(
        getattr(sys, "_MEIPASS", os.path.dirname(__file__)), "app_icon.png")
    app.setWindowIcon(QIcon(icon_path))
    w = MainWindow()
    w.showMaximized()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()