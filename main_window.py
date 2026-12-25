"""Modern main window — append-only archive + hierarchical browser."""
from __future__ import annotations

import os
import time
from datetime import datetime

from PySide6.QtCore import Qt, QSettings, QTimer
from PySide6.QtWidgets import (
    QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QPushButton, QLabel, QMessageBox, QStatusBar, QTabWidget,
    QApplication, QTreeWidget, QTreeWidgetItem, QLineEdit, QFileDialog,
    QSplitter, QPlainTextEdit, QCheckBox, QComboBox,
)

from ..rar_worker import (
    RarUpdateWorker, RarListWorker, RarReadWorker, RarExtractWorker,
    RarSaveDatedWorker, RarDeleteWorker, RarPrepareBackupWorker,
    DEFAULT_BACKUP_DIR, _dated_suffix, prepared_backup_path,
)
from .widgets import (
    PathPicker, ProgressPanel, LogView, SettingsDialog,
    Card, human_bytes, human_duration,
)

DEFAULT_SOURCE = os.path.expanduser("~/Documents")
DEFAULT_ARCHIVE = os.path.join(DEFAULT_BACKUP_DIR, "swerve_drive_jazzy.rar")
BACKUP_DIR = DEFAULT_BACKUP_DIR
EXTRACT_DIR = os.path.expanduser("~/RAR_Incremental_Updater/extracted")


DARK_STYLESHEET = """
* {
    font-family: "Inter", "Segoe UI", "Ubuntu", "Noto Sans", sans-serif;
    font-size: 10.5pt;
    color: #e6edf3;
}
QMainWindow, QWidget#central { background: #0f131a; }
QFrame#card {
    background: #161b24; border: 1px solid #232a36; border-radius: 12px;
}
QLabel#cardTitle {
    color: #8ab4ff; font-size: 9pt; font-weight: 700;
    letter-spacing: 1.2px; text-transform: uppercase;
}
QLabel#fieldLabel {
    color: #9aa4b2; font-size: 9pt; font-weight: 600;
}
QLabel#statusText { color: #e6edf3; font-size: 11pt; font-weight: 500; }
QLabel#hintText { color: #7d8799; font-size: 9.5pt; }
QLabel#dialogTitle { color: #e6edf3; font-size: 14pt; font-weight: 700; }
QLineEdit {
    background: #0f131a; border: 1px solid #2a3140;
    border-radius: 8px; padding: 9px 12px; color: #e6edf3;
    selection-background-color: #4f8cff;
}
QLineEdit:focus { border: 1px solid #4f8cff; background: #11161f; }
QLineEdit::placeholder { color: #5a6373; }
QSpinBox {
    background: #0f131a; border: 1px solid #2a3140;
    border-radius: 8px; padding: 6px 10px; color: #e6edf3; min-width: 70px;
}
QSpinBox:focus { border: 1px solid #4f8cff; }
QCheckBox { color: #c9d1d9; spacing: 8px; }
QCheckBox::indicator {
    width: 16px; height: 16px; border: 1px solid #2a3140;
    border-radius: 4px; background: #0f131a;
}
QCheckBox::indicator:checked { background: #4f8cff; border: 1px solid #4f8cff; }
QPushButton {
    background: #1d2330; border: 1px solid #2a3140;
    border-radius: 8px; padding: 9px 16px; color: #e6edf3; font-weight: 500;
}
QPushButton:hover   { background: #242b3a; border-color: #364052; }
QPushButton:pressed { background: #1a1f2b; }
QPushButton:disabled { color: #5a6373; background: #141922;
                        border-color: #1e242f; }
QPushButton#primaryButton {
    background: #4f8cff; border: 1px solid #4f8cff; color: white;
    font-weight: 600; padding: 10px 22px;
}
QPushButton#primaryButton:hover { background: #649dff; border-color: #649dff; }
QPushButton#primaryButton:pressed { background: #3f7ae8; }
QPushButton#primaryButton:disabled {
    background: #2a3547; border-color: #2a3547; color: #6b7a90;
}
QPushButton#ghostButton {
    background: transparent; border: 1px solid #2a3140; color: #c9d1d9;
}
QPushButton#ghostButton:hover { background: #1d2330; border-color: #4f8cff; }
QPushButton#dangerButton {
    background: transparent; border: 1px solid #7a3a3a; color: #ff8a8a;
}
QPushButton#dangerButton:hover { background: #2a1717; }
QTabWidget::pane {
    border: 1px solid #232a36; border-radius: 12px;
    background: #161b24; top: -1px;
}
QTabBar::tab {
    background: transparent; color: #8a94a6;
    padding: 8px 18px; border: none; font-weight: 500;
}
QTabBar::tab:selected { color: #8ab4ff; border-bottom: 2px solid #4f8cff; }
QTabBar::tab:hover:!selected { color: #c9d1d9; }
QTextEdit#logView, QPlainTextEdit#previewView {
    background: #0b0f15; border: none; border-radius: 8px; padding: 8px;
    font-family: "JetBrains Mono", "Fira Code", "Ubuntu Mono", monospace;
    font-size: 9.5pt; color: #d0d7e2;
}
QTreeWidget {
    background: #0b0f15; border: 1px solid #232a36;
    border-radius: 8px; padding: 4px; outline: 0;
}
QTreeWidget::item { padding: 5px 6px; border-radius: 4px; }
QTreeWidget::item:hover { background: #1a2030; }
QTreeWidget::item:selected { background: #2a3a58; color: #e6edf3; }
QStatusBar {
    background: #0f131a; color: #7d8799; border-top: 1px solid #1a202b;
}
QStatusBar::item { border: none; }
QDialog#dialog, QMessageBox { background: #161b24; }
QToolTip {
    background: #1d2330; color: #e6edf3; border: 1px solid #2a3140;
    border-radius: 6px; padding: 4px 8px;
}
"""


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("RAR Incremental Updater")
        self.resize(1180, 820)
        self.settings = QSettings("IAM", "RarIncrementalUpdater")
        self.worker = None
        self.browser_worker = None
        self.extract_worker = None
        self.backup_worker = None
        self._loaded_browser_archive = ""
        self._started_at = 0.0
        self._last_size = 0
        self._archive_tree: dict = {}
        # Guard: while an update is running (or just finished writing),
        # all read paths must not touch the archive with `rar lb`, or
        # they will see a half-written header (rc=3) and trigger a
        # repair that fights the live writer.
        self._archive_busy_path = ""
        self._archive_busy_until = 0.0
        self._apply_theme()
        self._build_ui()
        self._load_settings()
        self._refresh_status()

    def _apply_theme(self):
        app = QApplication.instance()
        if app is not None:
            app.setStyleSheet(DARK_STYLESHEET)

    # ------------------------------------------------------------------
    # Archive-busy guard
    # ------------------------------------------------------------------
    def _archive_is_busy(self, archive: str) -> bool:
        """True while an archive operation is active or flushing."""
        if self.worker and self.worker.isRunning():
            return True
        if (self.browser_worker and self.browser_worker.isRunning()
                and os.path.abspath(archive)
                == self.browser_worker.archive_path):
            return True
        if (self.backup_worker and self.backup_worker.isRunning()
                and os.path.abspath(archive)
                == self.backup_worker.archive_path):
            return True
        if (self.extract_worker and self.extract_worker.isRunning()
                and os.path.abspath(archive)
                == self.extract_worker.archive_path):
            return True
        if (archive == self._archive_busy_path
                and time.monotonic() < self._archive_busy_until):
            return True
        return False

    def _mark_archive_busy(self, archive: str, grace_s: float = 3.0):
        self._archive_busy_path = archive
        self._archive_busy_until = time.monotonic() + grace_s

    # ------------------------------------------------------------------
    def _build_ui(self):
        central = QWidget()
        central.setObjectName("central")
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(24, 24, 24, 24)
        root.setSpacing(18)

        header = QHBoxLayout()
        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        app_title = QLabel("RAR Incremental Updater")
        app_title.setStyleSheet(
            "font-size: 20pt; font-weight: 800; color: #e6edf3;")
        subtitle = QLabel(
            "Append-only archive with automatic dated copies for changed "
            "files.")
        subtitle.setStyleSheet("color: #7d8799; font-size: 10pt;")
        title_col.addWidget(app_title)
        title_col.addWidget(subtitle)
        header.addLayout(title_col)
        header.addStretch(1)

        self.chk_debug = QCheckBox("Show DEBUG logs")
        self.chk_debug.setToolTip(
            "Show verbose DEBUG-level messages in the Log tab")
        self.chk_debug.setChecked(
            self.settings.value("show_debug", False, bool))
        self.chk_debug.stateChanged.connect(
            lambda _s: self.settings.setValue(
                "show_debug", self.chk_debug.isChecked()))
        header.addWidget(self.chk_debug)

        self.btn_settings = QPushButton("Settings")
        self.btn_settings.setObjectName("ghostButton")
        self.btn_settings.setCursor(Qt.PointingHandCursor)
        self.btn_settings.clicked.connect(self.on_settings)
        header.addWidget(self.btn_settings)
        root.addLayout(header)

        paths_card = Card("Paths")
        pb = paths_card.body()
        self.src_picker = PathPicker("SOURCE FOLDER", DEFAULT_SOURCE, "dir")
        self.archive_picker = PathPicker("RAR ARCHIVE", DEFAULT_ARCHIVE, "save")
        self.src_picker.pathChanged.connect(self._on_paths_changed)
        self.archive_picker.pathChanged.connect(self._on_paths_changed)
        pb.addWidget(self.src_picker)
        pb.addWidget(self.archive_picker)
        self.archive_info = QLabel("")
        self.archive_info.setObjectName("hintText")
        self.archive_info.setTextInteractionFlags(Qt.TextSelectableByMouse)
        pb.addWidget(self.archive_info)
        root.addWidget(paths_card)

        actions = QHBoxLayout()
        actions.setSpacing(10)
        self.btn_update = QPushButton("Update RAR")
        self.btn_update.setObjectName("primaryButton")
        self.btn_update.setCursor(Qt.PointingHandCursor)
        self.btn_update.setMinimumHeight(44)
        self.btn_update.clicked.connect(self.on_update)
        self.btn_cancel = QPushButton("Cancel")
        self.btn_cancel.setObjectName("dangerButton")
        self.btn_cancel.setCursor(Qt.PointingHandCursor)
        self.btn_cancel.setEnabled(False)
        self.btn_cancel.clicked.connect(self.on_cancel)
        actions.addWidget(self.btn_update)
        actions.addWidget(self.btn_cancel)
        actions.addStretch(1)
        root.addLayout(actions)

        self.tabs = QTabWidget()
        root.addWidget(self.tabs, 1)

        log_wrap = QWidget()
        ll = QVBoxLayout(log_wrap)
        ll.setContentsMargins(12, 12, 12, 12)
        self.log_view = LogView()
        ll.addWidget(self.log_view)
        self.tabs.addTab(log_wrap, "Log")

        browser = QWidget()
        bl = QVBoxLayout(browser)
        bl.setContentsMargins(12, 12, 12, 12)
        bl.setSpacing(10)

        browser_top = QHBoxLayout()
        self.browser_archive_combo = QComboBox()
        self.browser_archive_combo.setMinimumWidth(360)
        self.browser_archive_combo.currentIndexChanged.connect(
            self._on_browser_archive_changed)
        browser_top.addWidget(QLabel("RAR archive"))
        browser_top.addWidget(self.browser_archive_combo, 1)
        self.btn_browser_archives_refresh = QPushButton("Refresh archives")
        self.btn_browser_archives_refresh.setObjectName("ghostButton")
        self.btn_browser_archives_refresh.clicked.connect(
            self._refresh_browser_archives)
        browser_top.addWidget(self.btn_browser_archives_refresh)
        self.archive_path_label = QLabel("Archive: (none)")
        self.archive_path_label.setObjectName("hintText")
        self.archive_path_label.setTextInteractionFlags(
            Qt.TextSelectableByMouse)
        browser_top.addWidget(self.archive_path_label)
        self.btn_browser_refresh = QPushButton("Refresh list")
        self.btn_browser_refresh.setObjectName("ghostButton")
        self.btn_browser_refresh.clicked.connect(self._browser_load_list)
        browser_top.addWidget(self.btn_browser_refresh)
        bl.addLayout(browser_top)

        splitter = QSplitter(Qt.Horizontal)

        left = QWidget()
        ll2 = QVBoxLayout(left)
        ll2.setContentsMargins(0, 0, 0, 0)
        ll2.setSpacing(6)
        self.browser_filter = QLineEdit()
        self.browser_filter.setPlaceholderText("Filter by path…")
        self.browser_filter.textChanged.connect(self._browser_apply_filter)
        ll2.addWidget(self.browser_filter)

        self.browser_tree = QTreeWidget()
        self.browser_tree.setHeaderHidden(True)
        self.browser_tree.setColumnCount(1)
        self.browser_tree.setExpandsOnDoubleClick(False)
        self.browser_tree.currentItemChanged.connect(
            self._browser_item_selected)
        self.browser_tree.itemDoubleClicked.connect(
            self._browser_item_double_clicked)
        ll2.addWidget(self.browser_tree, 1)

        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(8)
        self.browser_preview_label = QLabel("Select a file from the tree.")
        self.browser_preview_label.setObjectName("hintText")
        rl.addWidget(self.browser_preview_label)
        self.browser_preview = QPlainTextEdit()
        self.browser_preview.setObjectName("previewView")
        self.browser_preview.setReadOnly(True)
        rl.addWidget(self.browser_preview, 1)

        right_actions = QHBoxLayout()
        self.btn_extract_quick = QPushButton(
            "Extract here → ~/swerve_drive_jazzy/")
        self.btn_extract_quick.setObjectName("primaryButton")
        self.btn_extract_quick.setToolTip(
            f"Extract the selected file or folder straight into "
            f"{EXTRACT_DIR}/. No dialog.")
        self.btn_extract_quick.clicked.connect(self._browser_extract_quick)

        self.btn_extract = QPushButton("Extract to…")
        self.btn_extract.setObjectName("ghostButton")
        self.btn_extract.setToolTip(
            "Choose where to save the selected file or folder.")
        self.btn_extract.clicked.connect(self._browser_extract)

        self.btn_save_dated = QPushButton("Save dated copy…")
        self.btn_save_dated.setObjectName("ghostButton")
        self.btn_save_dated.setToolTip(
            "Add a local file as <name>_<DD_mon_YYYY_HH_MM><ext> next to "
            "the original entry. The original is not modified.")
        self.btn_save_dated.clicked.connect(self._browser_save_dated)

        self.btn_delete = QPushButton("Delete selected")
        self.btn_delete.setObjectName("dangerButton")
        self.btn_delete.setToolTip(
            "Remove the selected file or folder from the archive. "
            "This is destructive — confirmation required.")
        self.btn_delete.clicked.connect(self._browser_delete_selected)

        right_actions.addWidget(self.btn_extract_quick)
        right_actions.addWidget(self.btn_extract)
        right_actions.addWidget(self.btn_save_dated)
        right_actions.addWidget(self.btn_delete)
        right_actions.addStretch(1)
        rl.addLayout(right_actions)

        splitter.addWidget(left)
        splitter.addWidget(right)
        splitter.setStretchFactor(0, 2)
        splitter.setStretchFactor(1, 3)
        bl.addWidget(splitter, 1)

        self.tabs.addTab(browser, "Archive Browser")

        prepare_backup = QWidget()
        pbl = QVBoxLayout(prepare_backup)
        pbl.setContentsMargins(12, 12, 12, 12)
        pbl.setSpacing(14)

        prepare_top = QHBoxLayout()
        self.prepare_archive_label = QLabel("Archive: (none)")
        self.prepare_archive_label.setObjectName("hintText")
        self.prepare_archive_label.setTextInteractionFlags(
            Qt.TextSelectableByMouse)
        prepare_top.addWidget(self.prepare_archive_label, 1)
        self.btn_prepare_refresh = QPushButton("Refresh dates")
        self.btn_prepare_refresh.setObjectName("ghostButton")
        self.btn_prepare_refresh.clicked.connect(
            self._prepare_backup_refresh)
        prepare_top.addWidget(self.btn_prepare_refresh)
        pbl.addLayout(prepare_top)

        self.prepare_backup_hint = QLabel(
            "Choose a date and time to prepare an archive using matching "
            "dated file contents.")
        self.prepare_backup_hint.setObjectName("hintText")
        pbl.addWidget(self.prepare_backup_hint)

        selection = QHBoxLayout()
        selection.addWidget(QLabel("Snapshot date/time"))
        self.backup_date_combo = QComboBox()
        self.backup_date_combo.setMinimumWidth(240)
        self.backup_date_combo.setStyleSheet(
            "QComboBox { color: #000000; background-color: #ffffff; }"
            "QComboBox QAbstractItemView {"
            " color: #000000; background-color: #ffffff;"
            " selection-color: #000000;"
            " selection-background-color: #dce7f7; }")
        self.backup_date_combo.currentIndexChanged.connect(
            self._on_backup_date_changed)
        selection.addWidget(self.backup_date_combo)
        self.btn_prepare_backup = QPushButton("Create prepared_backup.rar")
        self.btn_prepare_backup.setObjectName("primaryButton")
        self.btn_prepare_backup.setEnabled(False)
        self.btn_prepare_backup.clicked.connect(
            self._prepare_backup_create)
        selection.addWidget(self.btn_prepare_backup)
        self.btn_cancel_backup = QPushButton("Cancel")
        self.btn_cancel_backup.setObjectName("dangerButton")
        self.btn_cancel_backup.setEnabled(False)
        self.btn_cancel_backup.clicked.connect(
            self._cancel_prepared_backup)
        selection.addWidget(self.btn_cancel_backup)
        selection.addStretch(1)
        pbl.addLayout(selection)
        pbl.addStretch(1)
        self.tabs.addTab(prepare_backup, "prepare_backup")

        self.tabs.currentChanged.connect(self._on_tab_changed)

        self.progress_panel = ProgressPanel()
        root.addWidget(self.progress_panel)

        self.setStatusBar(QStatusBar())
        self.statusBar().showMessage("Ready")

    # ------------------------------------------------------------------
    def _load_settings(self):
        stored_src = self.settings.value("source", "", str)
        if not stored_src or not os.path.isdir(stored_src):
            stored_src = DEFAULT_SOURCE
        self.src_picker.set_path(stored_src)
        self.archive_picker.set_path(DEFAULT_ARCHIVE)
        self._refresh_browser_archives()

    def _save_settings(self):
        self.settings.setValue("source", self.src_picker.path())
        self.settings.setValue("archive", self.archive_picker.path())

    def _browser_archive_path(self) -> str:
        return self.browser_archive_combo.currentData() or ""

    def _refresh_browser_archives(self):
        selected = self._browser_archive_path() or DEFAULT_ARCHIVE
        try:
            with os.scandir(BACKUP_DIR) as entries:
                archives = sorted(
                    (entry.path for entry in entries
                     if entry.is_file()
                     and entry.name.lower().endswith(".rar")),
                    key=str.lower,
                )
        except FileNotFoundError:
            archives = []
        except OSError as exc:
            self.log_view.error(
                f"Could not list RAR archives in {BACKUP_DIR}: {exc}")
            archives = []

        self.browser_archive_combo.blockSignals(True)
        self.browser_archive_combo.clear()
        for archive in archives:
            self.browser_archive_combo.addItem(
                os.path.basename(archive), os.path.abspath(archive))
        if archives:
            selected_abs = os.path.abspath(selected)
            index = self.browser_archive_combo.findData(selected_abs)
            if index < 0:
                index = self.browser_archive_combo.findData(
                    os.path.abspath(DEFAULT_ARCHIVE))
            self.browser_archive_combo.setCurrentIndex(index)
        self.browser_archive_combo.blockSignals(False)

        if not archives:
            self._loaded_browser_archive = ""
            self.archive_path_label.setText(
                f"No .rar files found in {BACKUP_DIR}")
            self.browser_tree.clear()
            self.browser_preview.clear()
            self.browser_preview_label.setText(
                "Place a .rar archive in backups_rar to browse it.")
            return
        archive = self._browser_archive_path()
        if not archive:
            self._loaded_browser_archive = ""
            self.archive_path_label.setText(
                f"Default archive not found: {DEFAULT_ARCHIVE}")
            self.browser_tree.clear()
            self.browser_preview.clear()
            self.browser_preview_label.setText(
                "Select an available archive, or restore the default archive.")
            return
        self.archive_path_label.setText(f"Archive: {archive}")
        if self.tabs.tabText(self.tabs.currentIndex()) == "Archive Browser":
            self._on_browser_archive_changed()

    def _on_browser_archive_changed(self, _index: int = -1):
        archive = self._browser_archive_path()
        self._loaded_browser_archive = ""
        self.browser_tree.clear()
        self._archive_tree = {}
        self.browser_preview.clear()
        if not archive:
            self.archive_path_label.setText(
                f"Default archive: {DEFAULT_ARCHIVE}")
            self.browser_preview_label.setText(
                "Select an archive from backups_rar.")
            return
        self.archive_path_label.setText(f"Archive: {archive}")
        if (self.browser_worker and self.browser_worker.isRunning()
                or self.extract_worker and self.extract_worker.isRunning()
                or self._archive_is_busy(archive)):
            self.browser_preview_label.setText(
                "Waiting for the current archive operation to finish…")
            QTimer.singleShot(1000, self._reload_browser_when_idle)
            return
        self._browser_load_list()

    def _reload_browser_when_idle(self):
        archive = self._browser_archive_path()
        if not archive:
            return
        if (self.browser_worker and self.browser_worker.isRunning()
                or self.extract_worker and self.extract_worker.isRunning()
                or self._archive_is_busy(archive)):
            QTimer.singleShot(1000, self._reload_browser_when_idle)
            return
        self._browser_load_list()

    def _on_paths_changed(self, _path: str):
        self._save_settings()
        self.backup_date_combo.clear()
        self.btn_prepare_refresh.setEnabled(
            not (self.backup_worker and self.backup_worker.isRunning()))
        self.btn_prepare_backup.setEnabled(False)
        self.prepare_archive_label.setText(
            f"Archive: {self.archive_picker.path()}"
            if self.archive_picker.path() else "Archive: (none)")
        self.prepare_backup_hint.setText(
            "Choose a date and time to prepare an archive using matching "
            "dated file contents.")
        self._refresh_status()

    def _on_tab_changed(self, index: int):
        tab = self.tabs.tabText(index)
        if tab == "Archive Browser":
            archive = self._browser_archive_path()
            if not archive or not os.path.isfile(archive):
                return
            if self._archive_is_busy(archive):
                self.log_view.info(
                    "Archive is being updated — defer listing until it "
                    "finishes.")
                return
            if (self.browser_tree.topLevelItemCount() == 0
                    or self._loaded_browser_archive != archive):
                self._browser_load_list()
            return
        archive = self.archive_picker.path()
        if not archive or not os.path.isfile(archive):
            return
        if self._archive_is_busy(archive):
            if tab == "prepare_backup":
                self.log_view.info(
                    "Archive is being updated — defer listing until it "
                    "finishes.")
            return
        if tab == "prepare_backup" and self.backup_date_combo.count() == 0:
            self._prepare_backup_refresh()

    def _prepare_backup_refresh(self):
        archive = self.archive_picker.path()
        if not archive or not os.path.isfile(archive):
            QMessageBox.warning(
                self, "No archive",
                "Select an existing .rar archive first.")
            return
        if self.backup_worker and self.backup_worker.isRunning():
            return
        if self._archive_is_busy(archive):
            self.prepare_backup_hint.setText(
                "Archive is being updated. Refresh the dates when it finishes.")
            QTimer.singleShot(1500, self._refresh_backup_dates_if_visible)
            return

        self.prepare_archive_label.setText(f"Archive: {archive}")
        self.prepare_backup_hint.setText("Reading snapshot dates…")
        self.backup_date_combo.clear()
        self.btn_prepare_refresh.setEnabled(False)
        self.btn_prepare_backup.setEnabled(False)
        worker = RarPrepareBackupWorker(archive)
        worker.dates_ready.connect(self._on_backup_dates)
        worker.error.connect(self._on_backup_error)
        worker.finished.connect(self._on_backup_worker_finished)
        self.backup_worker = worker
        worker.start()

    def _on_backup_dates(self, dates: list):
        if self.sender() is not self.backup_worker:
            return
        if self.backup_worker.archive_path != os.path.abspath(
                self.archive_picker.path()):
            return
        self.backup_date_combo.clear()
        for timestamp, label in dates:
            self.backup_date_combo.addItem(label, timestamp)
        if dates:
            self.prepare_backup_hint.setText(
                "Select a date/time. Matching snapshots replace their "
                "original contents; other original files are kept.")
        else:
            self.prepare_backup_hint.setText(
                "No dated snapshot files are available in this archive.")

    def _on_backup_date_changed(self):
        self.btn_prepare_backup.setEnabled(
            self.backup_date_combo.currentIndex() >= 0
            and not (self.backup_worker and
                     self.backup_worker.isRunning()))

    def _prepare_backup_create(self):
        archive = self.archive_picker.path()
        timestamp = self.backup_date_combo.currentData()
        if not archive or not os.path.isfile(archive):
            QMessageBox.warning(
                self, "No archive",
                "Select an existing .rar archive first.")
            return
        if not timestamp:
            QMessageBox.information(
                self, "No date/time selected",
                "Select a snapshot date and time first.")
            return
        if self._archive_is_busy(archive):
            QMessageBox.information(
                self, "Archive busy",
                "Wait for the archive update to finish, then try again.")
            return
        if self.backup_worker and self.backup_worker.isRunning():
            return

        output_archive = prepared_backup_path()
        if os.path.abspath(archive) == output_archive:
            QMessageBox.warning(
                self, "Invalid output",
                "The selected archive is already named "
                "'prepared_backup.rar'. Choose a different source archive.")
            return
        if os.path.exists(output_archive):
            confirm = QMessageBox.question(
                self, "Replace prepared backup?",
                f"This will replace the existing archive:\n"
                f"{output_archive}\n\nContinue?",
                QMessageBox.Yes | QMessageBox.No)
            if confirm != QMessageBox.Yes:
                return

        self.btn_prepare_refresh.setEnabled(False)
        self.btn_prepare_backup.setEnabled(False)
        self.btn_cancel_backup.setEnabled(True)
        self.prepare_backup_hint.setText(
            "Preparing a new archive from the selected date/time…")
        self.progress_panel.set_overall(
            0, "Preparing prepared_backup.rar…")
        self.progress_panel.set_line(
            "Copying selected contents and creating the RAR archive.")
        worker = RarPrepareBackupWorker(archive, timestamp)
        worker.progress.connect(self._on_backup_progress)
        worker.log.connect(self._on_prepared_backup_log)
        worker.finished_prepare.connect(self._on_prepared_backup_done)
        worker.cancelled.connect(self._on_prepared_backup_cancelled)
        worker.error.connect(self._on_backup_error)
        worker.finished.connect(self._on_backup_worker_finished)
        self.backup_worker = worker
        worker.start()

    def _cancel_prepared_backup(self):
        worker = self.backup_worker
        if (worker is None or not worker.isRunning()
                or worker.selected_timestamp is None):
            return
        self.btn_cancel_backup.setEnabled(False)
        self.progress_panel.status.setText(
            "Cancelling prepared_backup.rar…")
        self.progress_panel.set_line(
            "Waiting for the current RAR operation to stop.")
        worker.cancel()

    def _on_backup_progress(self, percent: int, message: str):
        self._on_progress(percent, message)
        if percent >= 98:
            self.btn_cancel_backup.setEnabled(False)

    def _on_prepared_backup_log(self, message: str, level: str):
        if self.sender() is not self.backup_worker:
            return
        if level == "ERROR":
            self.log_view.error(message)
        elif level == "WARN":
            self.log_view.warn(message)
        elif level == "INFO":
            self.log_view.info(message)
        else:
            self.log_view.debug(message)

    def _on_prepared_backup_done(self, ok: bool, message: str):
        if self.sender() is not self.backup_worker:
            return
        self.btn_cancel_backup.setEnabled(False)
        if ok:
            self.progress_panel.set_overall(
                100, "Prepared backup created.")
            self.progress_panel.set_eta(0)
            self.progress_panel.set_line(message)
            self.prepare_backup_hint.setText(message)
            self.log_view.info(message)
            QMessageBox.information(self, "Prepared backup created", message)
        else:
            self.progress_panel.set_overall(0, "Preparing backup failed.")
            self.progress_panel.eta_label.clear()
            self.progress_panel.set_line(message)
            self.prepare_backup_hint.setText("Preparing backup failed.")
            self.log_view.error(message)
            QMessageBox.warning(self, "Preparing backup failed", message)

    def _on_prepared_backup_cancelled(self):
        if self.sender() is not self.backup_worker:
            return
        self.progress_panel.set_overall(
            0, "Backup preparation cancelled.")
        self.progress_panel.eta_label.clear()
        self.progress_panel.set_line(
            "No prepared_backup.rar was created.")
        self.prepare_backup_hint.setText(
            "Prepared backup creation was cancelled.")
        self.log_view.info("Prepared backup creation was cancelled.")

    def _on_backup_error(self, message: str):
        if self.sender() is not self.backup_worker:
            return
        self.btn_cancel_backup.setEnabled(False)
        if self.backup_worker.selected_timestamp is not None:
            self.progress_panel.set_overall(0, "Preparing backup failed.")
            self.progress_panel.eta_label.clear()
            self.progress_panel.set_line(message)
        self.prepare_backup_hint.setText("Could not prepare the backup.")
        self.log_view.error(message)
        QMessageBox.critical(self, "Prepare backup error", message)

    def _on_backup_worker_finished(self):
        if self.sender() is not self.backup_worker:
            return
        self.btn_cancel_backup.setEnabled(False)
        self.btn_prepare_refresh.setEnabled(True)
        current_archive = self.archive_picker.path()
        if (current_archive and self.backup_worker.archive_path
                != os.path.abspath(current_archive)):
            self.backup_date_combo.clear()
            self.prepare_backup_hint.setText(
                "Archive changed. Refresh the snapshot dates.")
            if self.tabs.tabText(self.tabs.currentIndex()) == "prepare_backup":
                QTimer.singleShot(0, self._prepare_backup_refresh)
            return
        self.btn_prepare_backup.setEnabled(
            self.backup_date_combo.currentIndex() >= 0)

    def _refresh_backup_dates_if_visible(self):
        if self.tabs.tabText(self.tabs.currentIndex()) == "prepare_backup":
            archive = self.archive_picker.path()
            if not archive or not os.path.isfile(archive):
                return
            if self.worker and self.worker.isRunning():
                QTimer.singleShot(1500, self._refresh_backup_dates_if_visible)
                return
            self.backup_date_combo.clear()
            self._prepare_backup_refresh()

    def _refresh_status(self):
        archive = self.archive_picker.path()
        if archive and self._archive_is_busy(archive):
            self.archive_info.setText(
                "Archive is busy — size will refresh when the operation ends…")
            self.archive_path_label.setText(f"Archive: {archive}")
            self.prepare_archive_label.setText(f"Archive: {archive}")
            return
        if archive and os.path.isfile(archive):
            size = os.path.getsize(archive)
            mtime = datetime.fromtimestamp(
                os.path.getmtime(archive)).strftime("%Y-%m-%d %H:%M:%S")
            self.archive_info.setText(
                f"Existing archive · {human_bytes(size)} · modified {mtime}")
            self._last_size = size
        elif archive:
            self.archive_info.setText(
                "Archive does not exist yet — it will be created on the "
                "first update.")
            self._last_size = 0
        else:
            self.archive_info.setText("")
        self.archive_path_label.setText(
            f"Archive: {self._browser_archive_path()}"
            if self._browser_archive_path()
            else (
                f"No .rar files found in {BACKUP_DIR}"
                if self.browser_archive_combo.count() == 0
                else f"Default archive not found: {DEFAULT_ARCHIVE}"))
        self.prepare_archive_label.setText(
            f"Archive: {archive}" if archive else "Archive: (none)")

    # ------------------------------------------------------------------
    def on_update(self):
        src = self.src_picker.path()
        archive = self.archive_picker.path()
        if not src or not os.path.isdir(src):
            QMessageBox.warning(self, "No source",
                                "Please select a valid source folder.")
            return
        if not archive:
            QMessageBox.warning(self, "No archive",
                                "Please select a .rar archive path.")
            return
        if not archive.lower().endswith(".rar"):
            archive += ".rar"
            self.archive_picker.set_path(archive)
        if self._archive_is_busy(archive):
            QMessageBox.information(
                self, "Archive busy",
                "Wait for the current archive operation to finish, "
                "then try again.")
            return
        abs_src = os.path.abspath(src)
        abs_arch = os.path.abspath(archive)
        if abs_arch.startswith(abs_src + os.sep):
            QMessageBox.critical(
                self, "Invalid archive location",
                "The RAR archive must be OUTSIDE the source folder.")
            return
        parent = os.path.dirname(abs_arch)
        if parent and not os.path.isdir(parent):
            try:
                os.makedirs(parent, exist_ok=True)
            except OSError as e:
                QMessageBox.warning(
                    self, "Missing folder",
                    f"Could not create the archive folder:\n{parent}\n\n{e}")
                return
        level = int(self.settings.value("rar_level", 3))
        sync = self.settings.value("sync_deletes", True, bool)

        w = RarUpdateWorker(src, archive,
                            compression_level=level, sync_deletes=sync)
        w.progress.connect(self._on_progress)
        w.eta.connect(self._on_eta)
        w.log.connect(self._on_log)
        w.finished_update.connect(self._on_update_done)
        w.error.connect(self._on_worker_error)

        self.worker = w
        # Mark busy *before* starting so any read triggered while the
        # thread spins up is deferred.
        self._mark_archive_busy(archive, grace_s=5.0)
        self.progress_panel.reset("Updating RAR archive…")
        self.btn_update.setEnabled(False)
        self.btn_cancel.setEnabled(True)
        self._started_at = time.time()
        w.start()

    def on_cancel(self):
        if self.worker and self.worker.isRunning():
            self.worker.cancel()
            self.log_view.warn(
                "Cancellation requested — the current rar operation will "
                "finish to keep the archive header intact.")
            self.progress_panel.status.setText("Cancelling…")

    def _on_progress(self, pct, msg):
        self.progress_panel.set_overall(pct, msg)
        self.progress_panel.set_line(msg)

    def _on_eta(self, seconds: float):
        self.progress_panel.set_eta(seconds)

    def _on_log(self, text: str, level: str):
        if level == "DEBUG" and not self.chk_debug.isChecked():
            return
        if level == "ERROR":
            self.log_view.error(text)
        elif level == "WARN":
            self.log_view.warn(text)
        elif level == "DEBUG":
            self.log_view.debug(text)
        else:
            self.log_view.info(text)

    def _on_update_done(self, ok: bool, msg: str):
        self.btn_update.setEnabled(True)
        self.btn_cancel.setEnabled(False)
        elapsed = time.time() - self._started_at
        # Give rar a short grace period to flush the archive to disk
        # before any read path touches it.
        self._mark_archive_busy(self.archive_picker.path(), grace_s=3.0)
        self._refresh_status()
        if ok:
            new_size = (os.path.getsize(self.archive_picker.path())
                        if os.path.isfile(self.archive_picker.path()) else 0)
            delta = new_size - self._last_size
            self.progress_panel.set_overall(
                100, f"Update complete in {human_duration(elapsed)}")
            self.progress_panel.set_eta(0.0)
            self.log_view.info(
                f"Archive: {human_bytes(new_size)} "
                f"(delta {human_bytes(delta)}) in "
                f"{human_duration(elapsed)} — {msg}")
            QTimer.singleShot(1500, self._force_rebuild_tree)
            QTimer.singleShot(2500, self._refresh_backup_dates_if_visible)
        else:
            self.progress_panel.set_overall(0, "Update failed")
            self.progress_panel.eta_label.clear()
            QMessageBox.warning(self, "Update failed", msg)
            self.log_view.error(msg)

    def _on_worker_error(self, msg: str):
        self.btn_update.setEnabled(True)
        self.btn_cancel.setEnabled(False)
        self.progress_panel.set_overall(0, "Error")
        self.progress_panel.set_line("")
        self.progress_panel.eta_label.clear()
        QMessageBox.critical(self, "Error", msg)
        self.log_view.error(msg)

    # ------------------------------------------------------------------
    def _force_rebuild_tree(self):
        archive = self._browser_archive_path()
        if not archive or not os.path.isfile(archive):
            return
        self.browser_tree.clear()
        self._browser_load_list()

    # ------------------------------------------------------------------
    def _browser_load_list(self):
        archive = self._browser_archive_path()
        if not archive or not os.path.isfile(archive):
            self.archive_path_label.setText(
                f"No .rar files found in {BACKUP_DIR}")
            self.browser_preview_label.setText(
                "Select an archive from backups_rar.")
            return
        if self.browser_worker and self.browser_worker.isRunning():
            QTimer.singleShot(500, self._reload_browser_when_idle)
            return
        if self._archive_is_busy(archive):
            self.log_view.info(
                "Archive is busy — deferring browser listing.")
            QTimer.singleShot(1500, self._reload_browser_when_idle)
            return
        self.browser_tree.clear()
        self.browser_preview.clear()
        self._loaded_browser_archive = ""
        self.browser_preview_label.setText("Listing archive…")
        self.archive_path_label.setText(f"Archive: {archive}")
        self.progress_panel.set_overall(-1, "Listing archive…")
        w = RarListWorker(archive)
        w.finished_list.connect(self._on_list_done)
        w.log.connect(self._on_log)
        w.error.connect(self._on_browser_error)
        self.browser_worker = w
        w.start()

    def _on_list_done(self, tree: dict):
        worker = self.sender()
        if (worker is not self.browser_worker
                or worker.archive_path != self._browser_archive_path()):
            return
        self._archive_tree = tree
        self.browser_tree.clear()
        self._populate_tree(tree, None, "")
        for i in range(self.browser_tree.topLevelItemCount()):
            self.browser_tree.topLevelItem(i).setExpanded(False)
        self.progress_panel.set_overall(100, "Archive listed.")
        self._loaded_browser_archive = worker.archive_path
        self.browser_preview_label.setText(
            "Double-click a folder to expand, or a file to preview it.")
        self.browser_filter.clear()
        self._debug_log(
            f"_on_list_done: top-level items = "
            f"{self.browser_tree.topLevelItemCount()}, "
            f"tree keys = {list(tree.keys())}")
        for k in list(tree.keys())[:3]:
            v = tree[k]
            if isinstance(v, dict):
                self._debug_log(
                    f"  tree['{k}'] is dict with {len(v)} keys: "
                    f"{list(v.keys())[:5]}")
            else:
                self._debug_log(f"  tree['{k}'] is {v!r}")

    def _populate_tree(self, node: dict, parent_item, prefix: str) -> int:
        count = 0
        for name in sorted(node.keys(),
                           key=lambda n: (node[n] is None, n.lower())):
            full_path = f"{prefix}/{name}" if prefix else name
            child = node[name]
            item = QTreeWidgetItem([name])
            item.setData(0, Qt.UserRole, full_path)
            item.setData(0, Qt.UserRole + 1, child is not None)
            if parent_item is None:
                self.browser_tree.addTopLevelItem(item)
            else:
                parent_item.addChild(item)

            if child is not None:
                item.setText(0, f"📁  {name}")
                count += self._populate_tree(child, item, full_path)
            else:
                item.setText(0, f"📄  {name}")
                count += 1
        return count

    def _browser_apply_filter(self, text: str):
        needle = text.strip().lower()

        def match(item: QTreeWidgetItem) -> bool:
            if needle in (item.data(0, Qt.UserRole) or "").lower():
                return True
            for j in range(item.childCount()):
                if match(item.child(j)):
                    return True
            return False

        def walk(item: QTreeWidgetItem):
            hit = match(item)
            item.setHidden(not hit)
            if hit and needle:
                item.setExpanded(True)
            for j in range(item.childCount()):
                walk(item.child(j))

        for i in range(self.browser_tree.topLevelItemCount()):
            walk(self.browser_tree.topLevelItem(i))

    # ------------------------------------------------------------------
    def _debug_log(self, text: str):
        self.log_view.debug(text)
        archive = self.archive_picker.path()
        if archive and os.path.isfile(archive):
            try:
                log_path = os.path.join(
                    os.path.dirname(archive) or ".", "log.txt")
                ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                with open(log_path, "a", encoding="utf-8") as f:
                    f.write(f"[{ts}] DEBUG: {text}\n")
            except OSError:
                pass

    def _item_full_path(self, item: QTreeWidgetItem) -> str:
        return item.data(0, Qt.UserRole) or ""

    def _item_is_dir(self, item: QTreeWidgetItem) -> bool:
        return bool(item.data(0, Qt.UserRole + 1))

    def _lookup_is_folder(self, path: str) -> bool:
        if not path or not self._archive_tree:
            return False
        parts = path.split("/")

        def walk(node, parts):
            if not parts:
                return False
            head, rest = parts[0], parts[1:]
            if head not in node:
                return False
            child = node[head]
            if not rest:
                return child is not None
            if child is None:
                return False
            return walk(child, rest)

        return walk(self._archive_tree, parts)

    def _is_folder_by_prefix(self, entry: str) -> bool:
        if not entry or not self._archive_tree:
            return False
        prefix = entry.rstrip("/") + "/"
        found = False

        def walk(node, p):
            nonlocal found
            for name, child in node.items():
                full = f"{p}/{name}" if p else name
                if full.startswith(prefix):
                    found = True
                    return
                if child is not None:
                    walk(child, full)
                    if found:
                        return

        walk(self._archive_tree, "")
        return found

    def _is_folder(self, item: QTreeWidgetItem | None,
                   entry: str) -> bool:
        if item is not None:
            if item.childCount() > 0:
                return True
            if self._item_is_dir(item):
                return True
        return (self._lookup_is_folder(entry)
                or self._is_folder_by_prefix(entry))

    def _tree_node(self, entry: str):
        node = self._archive_tree
        for part in entry.split("/"):
            if not isinstance(node, dict) or part not in node:
                return None
            node = node[part]
        return node

    # ------------------------------------------------------------------
    def _rebuild_item_from_tree(self, item: QTreeWidgetItem, entry: str):
        children = self._tree_node(entry)
        if not isinstance(children, dict):
            return
        item.takeChildren()
        self._populate_tree(children, item, entry)

    # ------------------------------------------------------------------
    def _browser_item_selected(self, current: QTreeWidgetItem | None,
                               _previous: QTreeWidgetItem | None):
        if current is None:
            return
        internal = self._item_full_path(current)
        archive = self._browser_archive_path()
        if not archive or not os.path.isfile(archive):
            return
        if self._archive_is_busy(archive):
            self.browser_preview_label.setText(
                "Archive is being updated — preview deferred.")
            return

        if self._is_folder(current, internal):
            self.browser_preview_label.setText(f"📁 Folder — {internal}")
            self.browser_preview.setPlainText(
                f"📁 {internal}\n\n"
                f"This is a folder. Options:\n\n"
                f"  • Double-click it in the tree to expand\n"
                f"  • Extract here → ~/swerve_drive_jazzy/  "
                f"(one-click, no dialog)\n"
                f"  • Extract to…  (choose any destination)\n"
                f"  • Delete selected  (remove from archive)")
            return

        self.browser_preview_label.setText(f"📄 Reading: {internal}")
        self.browser_preview.setPlainText("Loading…")
        self.progress_panel.set_overall(-1, f"Reading {internal}")
        w = RarReadWorker(archive, internal)
        w.finished_read.connect(self._on_read_done)
        w.error.connect(self._on_browser_error)
        self.browser_worker = w
        w.start()

    def _browser_item_double_clicked(self, item: QTreeWidgetItem, _col: int):
        entry = self._item_full_path(item)
        archive = self._browser_archive_path()
        if archive and self._archive_is_busy(archive):
            return

        if self._is_folder(item, entry):
            self._rebuild_item_from_tree(item, entry)
            item.setExpanded(True)
            return

        self.browser_tree.setCurrentItem(item)

    def _on_read_done(self, content: bytes, internal: str):
        worker = self.sender()
        if (worker is not self.browser_worker
                or worker.archive_path != self._browser_archive_path()):
            return
        self.progress_panel.set_overall(100, f"Read {len(content):,} bytes.")
        try:
            text = content.decode("utf-8")
            ctrl = sum(1 for c in text[:1000]
                       if ord(c) < 9 or 13 < ord(c) < 32)
            if ctrl > 10:
                raise UnicodeDecodeError("utf-8", b"", 0, 1, "binary")
            self.browser_preview.setPlainText(text)
            self.browser_preview_label.setText(
                f"Text preview — {internal} ({len(content):,} bytes)")
        except UnicodeDecodeError:
            hex_head = content[:512].hex(" ")
            self.browser_preview.setPlainText(
                f"[binary file, {len(content):,} bytes]\n\n"
                f"First 512 bytes (hex):\n{hex_head}")
            self.browser_preview_label.setText(
                f"Binary preview — {internal} ({len(content):,} bytes)")

    # ------------------------------------------------------------------
    def _browser_extract(self):
        cur = self.browser_tree.currentItem()
        if cur is None:
            QMessageBox.information(self, "No selection",
                                    "Select a file or folder in the tree.")
            return
        entry = self._item_full_path(cur)
        archive = self._browser_archive_path()
        if not archive or not os.path.isfile(archive):
            QMessageBox.warning(self, "No archive",
                                "Select an existing .rar archive first.")
            return
        if self._archive_is_busy(archive):
            QMessageBox.information(
                self, "Archive busy",
                "An archive operation is still running. Wait for it to finish, "
                "then try again.")
            return
        if self._is_folder(cur, entry):
            self._extract_folder(archive, entry)
        else:
            self._extract_file(archive, entry)

    def _extract_file(self, archive: str, entry: str):
        filename = os.path.basename(entry)
        if not filename:
            QMessageBox.warning(
                self, "Extract failed",
                f"Could not determine filename for: {entry}")
            return

        dest, _ = QFileDialog.getSaveFileName(
            self, "Extract file as",
            os.path.join(EXTRACT_DIR, filename))
        if not dest:
            return
        if os.path.isdir(dest):
            QMessageBox.warning(
                self, "Invalid destination",
                f"That path is a directory:\n{dest}\n\n"
                f"Pick a file path, not a folder.")
            return
        self._start_browser_extraction(
            archive, entry, dest, is_folder=False)

    def _extract_folder(self, archive: str, entry: str):
        dest = QFileDialog.getExistingDirectory(
            self, f"Extract folder '{entry}' into…", EXTRACT_DIR)
        if not dest:
            return
        self._start_browser_extraction(
            archive, entry, dest, is_folder=True)

    def _start_browser_extraction(self, archive: str, entry: str,
                                  destination: str, is_folder: bool):
        if self.extract_worker and self.extract_worker.isRunning():
            QMessageBox.information(
                self, "Extraction in progress",
                "Wait for the current extraction to finish first.")
            return
        worker = RarExtractWorker(
            archive, entry, destination, is_folder)
        worker.finished_extract.connect(self._on_browser_extract_done)
        worker.error.connect(self._on_browser_extract_error)
        worker.finished.connect(self._on_browser_extract_finished)
        self.extract_worker = worker
        self.btn_extract.setEnabled(False)
        self.btn_extract_quick.setEnabled(False)
        self.progress_panel.set_overall(-1, "Extracting archive entry…")
        self.progress_panel.set_line(f"Extracting {entry}…")
        self.browser_preview_label.setText(f"Extracting: {entry}")
        worker.start()

    def _on_browser_extract_done(self, message: str):
        if self.sender() is not self.extract_worker:
            return
        self.progress_panel.set_overall(100, "Extraction complete.")
        self.progress_panel.set_line(message)
        self.log_view.info(message)
        QMessageBox.information(self, "Extracted", message)

    def _on_browser_extract_error(self, message: str):
        if self.sender() is not self.extract_worker:
            return
        self.progress_panel.set_overall(0, "Extraction failed.")
        self.progress_panel.set_line(message)
        self.log_view.error(message)
        QMessageBox.critical(self, "Extract failed", message)

    def _on_browser_extract_finished(self):
        if self.sender() is not self.extract_worker:
            return
        self.btn_extract.setEnabled(True)
        self.btn_extract_quick.setEnabled(True)

    def _browser_extract_quick(self):
        cur = self.browser_tree.currentItem()
        if cur is None:
            QMessageBox.information(
                self, "No selection",
                "Select a file or folder in the tree first.")
            return
        archive = self._browser_archive_path()
        if not archive or not os.path.isfile(archive):
            QMessageBox.warning(self, "No archive",
                                "Select an existing .rar archive first.")
            return
        if self._archive_is_busy(archive):
            QMessageBox.information(
                self, "Archive busy",
                "An archive operation is still running. Wait for it to finish, "
                "then try again.")
            return

        entry = self._item_full_path(cur)
        if not entry:
            QMessageBox.warning(
                self, "Bad selection",
                "The selected item has no archive path attached.")
            return

        dest = EXTRACT_DIR
        is_folder = self._is_folder(cur, entry)
        if is_folder:
            self._start_browser_extraction(
                archive, entry, dest, is_folder=True)
            return

        filename = os.path.basename(entry)
        if not filename:
            QMessageBox.warning(
                self, "Extract failed",
                f"Could not determine filename for: {entry}")
            return
        out_path = os.path.join(dest, filename)
        if os.path.isdir(out_path):
            base, ext = os.path.splitext(filename)
            index = 1
            while True:
                alternate = os.path.join(dest, f"{base}_{index}{ext}")
                if not os.path.exists(alternate):
                    out_path = alternate
                    break
                index += 1
            self.log_view.warn(
                f"'{filename}' already exists as a folder in {dest}; "
                f"writing to '{os.path.basename(out_path)}'")
        self._start_browser_extraction(
            archive, entry, out_path, is_folder=False)

    def _browser_save_dated(self):
        cur = self.browser_tree.currentItem()
        if cur is None:
            QMessageBox.information(self, "No selection",
                                    "Select a file in the tree first.")
            return
        internal = self._item_full_path(cur)
        if self._is_folder(cur, internal):
            QMessageBox.information(
                self, "Folder selected",
                "Save dated copy works on a single file. Pick a file row.")
            return
        archive = self._browser_archive_path()
        if archive and self._archive_is_busy(archive):
            QMessageBox.information(
                self, "Archive busy",
                "An update is still running. Wait for it to finish, "
                "then try again.")
            return
        local, _ = QFileDialog.getOpenFileName(
            self, "Choose local file to save as a dated copy")
        if not local:
            return
        date_str = _dated_suffix()
        folder = os.path.dirname(internal)
        base = os.path.basename(internal)
        stem, ext = os.path.splitext(base)
        new_internal = (os.path.join(folder, f"{stem}_{date_str}{ext}")
                        if folder else f"{stem}_{date_str}{ext}")
        confirm = QMessageBox.question(
            self, "Confirm dated copy",
            f"Add a NEW entry to the archive:\n"
            f"  {new_internal}\n\n"
            f"using the local file:\n  {local}\n\n"
            f"The existing entry:\n  {internal}\n\n"
            f"will NOT be modified. Continue?",
            QMessageBox.Yes | QMessageBox.No)
        if confirm != QMessageBox.Yes:
            return
        level = int(self.settings.value("rar_level", 3))
        w = RarSaveDatedWorker(
            archive, internal, local,
            compression_level=level, date_str=date_str)
        w.finished_dated.connect(self._on_dated_done)
        w.error.connect(self._on_browser_error)
        self.browser_worker = w
        self.progress_panel.set_overall(-1, "Adding dated copy…")
        self.browser_preview_label.setText(f"Adding: {new_internal}")
        w.start()

    def _on_dated_done(self, ok: bool, msg: str, new_internal: str):
        if ok:
            self.progress_panel.set_overall(100, msg)
            self.log_view.info(msg)
            QMessageBox.information(
                self, "Dated copy added",
                f"{msg}\n\nThe original entry was not modified.\n"
                f"Refreshing the archive tree.")
            worker = self.sender()
            self._mark_archive_busy(
                worker.archive_path if worker else
                self._browser_archive_path(), grace_s=3.0)
            QTimer.singleShot(1500, self._force_rebuild_tree)
            QTimer.singleShot(2500, self._refresh_backup_dates_if_visible)
        else:
            self.progress_panel.set_overall(0, msg)
            QMessageBox.warning(self, "Add failed", msg)
            self.log_view.error(msg)

    def _browser_delete_selected(self):
        cur = self.browser_tree.currentItem()
        if cur is None:
            QMessageBox.information(
                self, "No selection",
                "Select a file or folder in the tree first.")
            return
        archive = self._browser_archive_path()
        if not archive or not os.path.isfile(archive):
            QMessageBox.warning(self, "No archive",
                                "Select an existing .rar archive first.")
            return
        if self._archive_is_busy(archive):
            QMessageBox.information(
                self, "Archive busy",
                "An update is still running. Wait for it to finish, "
                "then try again.")
            return

        entry = self._item_full_path(cur)
        if not entry:
            QMessageBox.warning(
                self, "Bad selection",
                "The selected item has no archive path attached.")
            return

        is_folder = self._is_folder(cur, entry)
        kind = "folder (and all its contents)" if is_folder else "file"
        confirm = QMessageBox.question(
            self, "Confirm delete",
            f"Delete the {kind} from the archive?\n\n"
            f"  {entry}\n\n"
            f"This cannot be undone. Continue?",
            QMessageBox.Yes | QMessageBox.No)
        if confirm != QMessageBox.Yes:
            return

        w = RarDeleteWorker(archive, entry, is_folder)
        w.finished_delete.connect(self._on_delete_done)
        w.error.connect(self._on_browser_error)
        self.browser_worker = w
        self.progress_panel.set_overall(-1, f"Deleting {entry}…")
        self.browser_preview_label.setText(f"Deleting: {entry}")
        w.start()

    def _on_delete_done(self, ok: bool, msg: str):
        if ok:
            self.progress_panel.set_overall(100, msg)
            self.log_view.info(msg)
            QMessageBox.information(
                self, "Deleted",
                f"{msg}\n\nRefreshing the archive tree.")
            worker = self.sender()
            self._mark_archive_busy(
                worker.archive_path if worker else
                self._browser_archive_path(), grace_s=3.0)
            QTimer.singleShot(1500, self._force_rebuild_tree)
            QTimer.singleShot(2500, self._refresh_backup_dates_if_visible)
        else:
            self.progress_panel.set_overall(0, msg)
            QMessageBox.warning(self, "Delete failed", msg)
            self.log_view.error(msg)

    def _on_browser_error(self, msg: str):
        worker = self.sender()
        if (worker is not None
                and hasattr(worker, "archive_path")
                and worker.archive_path != self._browser_archive_path()):
            return
        self.progress_panel.set_overall(0, "Error")
        self.progress_panel.set_line("")
        QMessageBox.critical(self, "Archive browser error", msg)
        self.log_view.error(msg)

    # ------------------------------------------------------------------
    def on_settings(self):
        dlg = SettingsDialog(
            self,
            compression_level=int(self.settings.value("rar_level", 3)),
            sync_deletes=self.settings.value("sync_deletes", True, bool),
        )
        if dlg.exec():
            v = dlg.values()
            self.settings.setValue("rar_level", v["compression_level"])
            self.settings.setValue("sync_deletes", v["sync_deletes"])
            self.log_view.info("Settings saved.")

    def closeEvent(self, ev):
        self._save_settings()
        if self.worker and self.worker.isRunning():
            self.worker.cancel()
            self.worker.wait(5000)
        if self.browser_worker and self.browser_worker.isRunning():
            self.browser_worker.wait(2000)
        if self.backup_worker and self.backup_worker.isRunning():
            if self.backup_worker.selected_timestamp is not None:
                self.backup_worker.cancel()
            self.backup_worker.wait(5000)
        if self.extract_worker and self.extract_worker.isRunning():
            self.extract_worker.wait(5000)
        super().closeEvent(ev)