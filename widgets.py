"""Modern reusable PySide6 widgets for the RAR Incremental Updater."""
from __future__ import annotations

import os
from datetime import datetime

from PySide6.QtCore import Qt, Signal, QRectF
from PySide6.QtGui import QPainter, QColor
from PySide6.QtWidgets import (
    QWidget, QLabel, QVBoxLayout, QHBoxLayout, QFormLayout,
    QPushButton, QLineEdit, QFileDialog, QProgressBar, QTextEdit,
    QFrame, QSpinBox, QCheckBox, QDialog, QDialogButtonBox, QMessageBox,
)


def human_bytes(n: int) -> str:
    n = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB", "PB"):
        if abs(n) < 1024.0:
            return f"{n:,.2f} {unit}" if unit != "B" else f"{int(n)} B"
        n /= 1024.0
    return f"{n:.2f} EB"


def human_duration(seconds: float) -> str:
    seconds = int(seconds)
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h}h {m:02d}m {s:02d}s"
    if m:
        return f"{m}m {s:02d}s"
    return f"{s}s"


class Card(QFrame):
    def __init__(self, title: str = "", parent=None):
        super().__init__(parent)
        self.setObjectName("card")
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(18, 16, 18, 16)
        self._layout.setSpacing(10)
        if title:
            lbl = QLabel(title)
            lbl.setObjectName("cardTitle")
            self._layout.addWidget(lbl)

    def body(self) -> QVBoxLayout:
        return self._layout


class PathPicker(QWidget):
    pathChanged = Signal(str)

    def __init__(self, label: str, placeholder: str = "",
                 mode: str = "dir", parent=None):
        super().__init__(parent)
        self.mode = mode
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(4)
        self.label = QLabel(label)
        self.label.setObjectName("fieldLabel")
        outer.addWidget(self.label)

        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)

        self.edit = QLineEdit()
        self.edit.setPlaceholderText(placeholder)
        self.edit.setClearButtonEnabled(True)
        self.edit.textChanged.connect(self.pathChanged.emit)

        self.btn = QPushButton("Browse")
        self.btn.setObjectName("ghostButton")
        self.btn.setCursor(Qt.PointingHandCursor)
        self.btn.setFixedWidth(96)
        self.btn.clicked.connect(self._browse)

        row.addWidget(self.edit, 1)
        row.addWidget(self.btn)
        outer.addLayout(row)

    def _browse(self):
        start = self.edit.text() or os.path.expanduser("~")
        if self.mode == "dir":
            p = QFileDialog.getExistingDirectory(self, "Select folder", start)
        elif self.mode == "save":
            p, _ = QFileDialog.getSaveFileName(
                self, "Select file", start, "RAR archives (*.rar)")
        else:
            p, _ = QFileDialog.getOpenFileName(
                self, "Select file", start, "RAR archives (*.rar)")
        if p:
            self.edit.setText(p)

    def path(self) -> str:
        return self.edit.text().strip()

    def set_path(self, p: str):
        self.edit.setText(p or "")


class RoundedProgressBar(QProgressBar):
    """Rounded pill-shaped progress bar with the percentage drawn inside."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setTextVisible(False)
        self.setFixedHeight(20)
        self.setRange(0, 100)
        self.setValue(0)

    def paintEvent(self, ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        radius = h / 2

        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#2a2f3a"))
        p.drawRoundedRect(QRectF(0, 0, w, h), radius, radius)

        if self.maximum() > self.minimum():
            pct = (self.value() - self.minimum()) / max(
                1, self.maximum() - self.minimum())
            pct = max(0.0, min(1.0, pct))
            fill_w = w * pct
            if fill_w > 0:
                p.setBrush(QColor("#4f8cff"))
                p.drawRoundedRect(
                    QRectF(0, 0, max(fill_w, h), h), radius, radius)
            text = f"{int(round(pct * 100))}%"
        else:
            bar_w = w * 0.35
            x = (w - bar_w) * ((datetime.now().microsecond / 1_000_000.0))
            p.setBrush(QColor("#4f8cff"))
            p.drawRoundedRect(QRectF(x, 0, bar_w, h), radius, radius)
            text = "…"

        p.setPen(QColor("#e6edf3"))
        f = p.font()
        f.setBold(True)
        p.setFont(f)
        p.drawText(self.rect(), Qt.AlignCenter, text)
        p.end()


class ProgressPanel(Card):
    def __init__(self, parent=None):
        super().__init__("PROGRESS", parent)
        body = self.body()

        self.overall = RoundedProgressBar()
        body.addWidget(self.overall)

        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(12)
        self.status = QLabel("Idle.")
        self.status.setObjectName("statusText")
        self.status.setTextInteractionFlags(Qt.TextSelectableByMouse)
        row.addWidget(self.status, 1)

        self.eta_label = QLabel("")
        self.eta_label.setObjectName("etaText")
        self.eta_label.setStyleSheet("color:#8ab4ff; font-weight:600;")
        self.eta_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        row.addWidget(self.eta_label)
        body.addLayout(row)

        self.current_line = QLabel("")
        self.current_line.setObjectName("hintText")
        self.current_line.setTextInteractionFlags(Qt.TextSelectableByMouse)
        body.addWidget(self.current_line)

    def reset(self, status="Idle."):
        self.overall.setRange(0, 100)
        self.overall.setValue(0)
        self.status.setText(status)
        self.eta_label.setText("")
        self.current_line.setText("")

    def set_overall(self, pct: int, msg: str = ""):
        if pct < 0:
            self.overall.setRange(0, 0)
        else:
            self.overall.setRange(0, 100)
            self.overall.setValue(max(0, min(100, pct)))
        if msg:
            self.status.setText(msg)

    def set_eta(self, seconds: float):
        if seconds < 0:
            self.eta_label.setText("Total ETA: computing…")
        elif seconds == 0:
            self.eta_label.setText("Total ETA: done")
        else:
            self.eta_label.setText(f"Total ETA: {human_duration(seconds)}")

    def set_line(self, text: str):
        self.current_line.setText(text)


class LogView(QTextEdit):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setReadOnly(True)
        self.setObjectName("logView")
        self.setLineWrapMode(QTextEdit.NoWrap)

    def _log(self, text: str, level: str):
        ts = datetime.now().strftime("%H:%M:%S")
        color = {"INFO": "#8ab4ff", "WARN": "#ffcc66",
                 "ERROR": "#ff6b6b", "DEBUG": "#8a94a6"}.get(
            level, "#d0d7e2")
        safe = (text.replace("&", "&amp;").replace("<", "&lt;")
                    .replace(">", "&gt;"))
        self.append(
            f'<span style="color:#7d8799">[{ts}]</span> '
            f'<span style="color:{color}; font-weight:600">'
            f'{level:5}</span> '
            f'<span style="color:#e6edf3">{safe}</span>')

    def info(self, t):  self._log(t, "INFO")
    def warn(self, t):  self._log(t, "WARN")
    def error(self, t): self._log(t, "ERROR")
    def debug(self, t): self._log(t, "DEBUG")


class SettingsDialog(QDialog):
    def __init__(self, parent=None, compression_level: int = 3,
                 sync_deletes: bool = True):
        super().__init__(parent)
        self.setWindowTitle("Settings")
        self.setMinimumWidth(460)
        self.setObjectName("dialog")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(24, 24, 24, 24)
        outer.setSpacing(16)
        title = QLabel("Settings")
        title.setObjectName("dialogTitle")
        outer.addWidget(title)
        form = QFormLayout()
        form.setSpacing(12)
        self.level = QSpinBox()
        self.level.setRange(0, 5)
        self.level.setValue(compression_level)
        form.addRow("Compression level", self.level)
        self.sync = QCheckBox(
            "Delete original archive entries when source files are removed "
            "(keep dated copies)")
        self.sync.setChecked(sync_deletes)
        form.addRow("", self.sync)
        outer.addLayout(form)
        outer.addStretch(1)
        btns = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        btns.button(QDialogButtonBox.Ok).setObjectName("primaryButton")
        btns.button(QDialogButtonBox.Cancel).setObjectName("ghostButton")
        btns.accepted.connect(self.accept)
        btns.rejected.connect(self.reject)
        outer.addWidget(btns)

    def values(self):
        return {"compression_level": self.level.value(),
                "sync_deletes": self.sync.isChecked()}


def confirm_destructive(parent, title: str, text: str,
                        confirm_text: str = "Proceed") -> bool:
    box = QMessageBox(parent)
    box.setIcon(QMessageBox.Warning)
    box.setWindowTitle(title)
    box.setText(text)
    box.setStandardButtons(QMessageBox.Cancel)
    proceed = box.addButton(confirm_text, QMessageBox.DestructiveRole)
    box.exec()
    return box.clickedButton() is proceed