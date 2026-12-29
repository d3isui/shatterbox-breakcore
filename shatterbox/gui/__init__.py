"""Desktop GUI (PySide6)."""
from __future__ import annotations

import signal
import sys

BG = "#0c0c11"
PANEL = "#14141c"
RAISED = "#1d1d28"
LINE = "#2a2a38"
TEXT = "#d8d8e4"
DIM = "#7d7d92"
ACCENT = "#b8ff3b"
HOT = "#ff3b6b"

QSS = f"""
* {{ font-family: "JetBrains Mono", "DejaVu Sans Mono", "Liberation Mono", monospace; font-size: 12px; color: {TEXT}; }}
QMainWindow, QDialog, QWidget#root {{ background: {BG}; }}
QWidget#panel {{ background: {PANEL}; }}
QLabel#h {{ color: {DIM}; font-size: 10px; font-weight: bold; letter-spacing: 2px; padding-top: 6px; }}
QLabel#dim {{ color: {DIM}; }}
QLabel#logo {{ color: {ACCENT}; font-size: 16px; font-weight: bold; letter-spacing: 3px; }}
QPushButton, QToolButton {{ background: {RAISED}; border: 1px solid {LINE}; border-radius: 3px; padding: 5px 10px; }}
QPushButton:hover, QToolButton:hover {{ border-color: {DIM}; }}
QPushButton:pressed, QToolButton:pressed {{ background: {LINE}; }}
QPushButton:checked, QToolButton:checked {{ background: {ACCENT}; color: #0c0c11; border-color: {ACCENT}; }}
QPushButton:disabled {{ color: #4a4a5a; }}
QPushButton#go {{ background: {ACCENT}; color: #0c0c11; border-color: {ACCENT}; font-weight: bold; }}
QPushButton#go:hover {{ background: #d2ff7a; }}
QPushButton#hot {{ background: {HOT}; color: #0c0c11; border-color: {HOT}; font-weight: bold; }}
QPushButton#mini {{ padding: 2px 0px; min-width: 20px; max-width: 20px; font-size: 10px; }}
QPushButton#mini[role="mute"]:checked {{ background: {HOT}; border-color: {HOT}; }}
QComboBox, QSpinBox, QDoubleSpinBox, QLineEdit {{ background: {BG}; border: 1px solid {LINE}; border-radius: 3px; padding: 3px 6px; selection-background-color: {ACCENT}; selection-color: #0c0c11; }}
QComboBox:hover, QSpinBox:hover, QDoubleSpinBox:hover {{ border-color: {DIM}; }}
QComboBox::drop-down {{ border: none; width: 18px; }}
QComboBox::down-arrow {{ width: 0; height: 0; border-left: 4px solid {BG}; border-right: 4px solid {BG}; border-top: 5px solid {DIM}; margin-right: 6px; }}
QSpinBox, QDoubleSpinBox {{ padding-right: 16px; }}
QSpinBox::up-button, QDoubleSpinBox::up-button {{ subcontrol-origin: border; subcontrol-position: top right; width: 15px; border: none; border-left: 1px solid {LINE}; }}
QSpinBox::down-button, QDoubleSpinBox::down-button {{ subcontrol-origin: border; subcontrol-position: bottom right; width: 15px; border: none; border-left: 1px solid {LINE}; }}
QSpinBox::up-button:hover, QDoubleSpinBox::up-button:hover, QSpinBox::down-button:hover, QDoubleSpinBox::down-button:hover {{ background: {RAISED}; }}
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {{ width: 0; height: 0; border-left: 3px solid {BG}; border-right: 3px solid {BG}; border-bottom: 4px solid {DIM}; }}
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {{ width: 0; height: 0; border-left: 3px solid {BG}; border-right: 3px solid {BG}; border-top: 4px solid {DIM}; }}
QComboBox QAbstractItemView {{ background: {RAISED}; border: 1px solid {LINE}; selection-background-color: {ACCENT}; selection-color: #0c0c11; }}
QSlider::groove:horizontal {{ height: 4px; background: {LINE}; border-radius: 2px; }}
QSlider::sub-page:horizontal {{ background: {ACCENT}; border-radius: 2px; }}
QSlider::handle:horizontal {{ width: 10px; margin: -5px 0; background: {TEXT}; border-radius: 2px; }}
QCheckBox::indicator {{ width: 12px; height: 12px; border: 1px solid {DIM}; border-radius: 2px; background: {BG}; }}
QCheckBox::indicator:checked {{ background: {ACCENT}; border-color: {ACCENT}; }}
QScrollArea {{ border: none; background: {BG}; }}
QScrollBar:horizontal {{ height: 10px; background: {BG}; }}
QScrollBar::handle:horizontal {{ background: {LINE}; border-radius: 4px; min-width: 30px; }}
QScrollBar:vertical {{ width: 10px; background: {BG}; }}
QScrollBar::handle:vertical {{ background: {LINE}; border-radius: 4px; min-height: 30px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QMenuBar {{ background: {BG}; }}
QMenuBar::item:selected, QMenu::item:selected {{ background: {ACCENT}; color: #0c0c11; }}
QMenu {{ background: {RAISED}; border: 1px solid {LINE}; }}
QMenu::item {{ padding: 4px 22px; }}
QStatusBar {{ background: {BG}; color: {DIM}; }}
QToolTip {{ background: {RAISED}; color: {TEXT}; border: 1px solid {DIM}; }}
QTableWidget {{ background: {BG}; gridline-color: {LINE}; border: 1px solid {LINE}; }}
QPlainTextEdit {{ background: {BG}; border: 1px solid {LINE}; selection-background-color: {ACCENT}; selection-color: #0c0c11; }}
QHeaderView::section {{ background: {RAISED}; border: none; padding: 4px; }}
"""


def run(project_path: str | None = None) -> int:
    try:
        from PySide6.QtWidgets import QApplication
    except ImportError:
        print("The desktop app needs PySide6:  pip install PySide6-Essentials\n"
              "(the command line works without it: shatterbox loop --help)", file=sys.stderr)
        return 1
    from .main import MainWindow

    signal.signal(signal.SIGINT, signal.SIG_DFL)
    app = QApplication(sys.argv[:1])
    app.setApplicationName("Shatterbox")
    app.setDesktopFileName("shatterbox")
    app.setStyleSheet(QSS)
    from pathlib import Path

    from PySide6.QtGui import QIcon

    icon = Path(__file__).resolve().parent.parent / "data" / "shatterbox.svg"
    if icon.exists():
        app.setWindowIcon(QIcon(str(icon)))
    win = MainWindow()
    if project_path:
        win.open_path(project_path)
    win.show()
    return app.exec()
