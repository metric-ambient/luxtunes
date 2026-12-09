"""Help → Report a Problem…: choose which logs to include, see the report as it
will be sent (personal details already taken out, core/report.py), then copy
it, save it, or e-mail it to the developer."""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path
from urllib.parse import quote

from PySide6.QtCore import QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QFontDatabase
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
)

from luxtunes.core import report

CLEANED_TIP = ("Song, artist, album, podcast, and playlist names, the names and serial\n"
               "numbers of devices, file paths, this computer's name, your user name,\n"
               "and network addresses are replaced before the report is shown.")


class ReportDialog(QDialog):
    def __init__(self, conn, parent=None):
        super().__init__(parent)
        self.conn = conn
        self.setWindowTitle("Report a Problem")
        self.resize(760, 640)
        self.cleaner = report.cleaner_for(conn)

        intro = QLabel(f"Send this report to {report.ADDRESS}. Personal details are "
                       "already taken out.")
        intro.setWordWrap(True)
        intro.setToolTip(CLEANED_TIP)
        self.about = QPlainTextEdit()
        self.about.setPlaceholderText("What happened, and what were you doing? (Optional)")
        self.about.setFixedHeight(72)
        self.boxes: list[tuple[QCheckBox, Path]] = []
        layout = QVBoxLayout(self)
        layout.addWidget(intro)
        layout.addWidget(self.about)
        logs = report.log_files(conn)
        if logs:
            layout.addWidget(QLabel("Include:"))
        for title, path in logs:
            box = QCheckBox(title)
            box.setChecked(True)
            box.toggled.connect(self._later)
            self.boxes.append((box, path))
            layout.addWidget(box)
        if not logs:
            layout.addWidget(QLabel("There are no logs yet."))
        layout.addWidget(QLabel("The report:"))
        self.preview = QPlainTextEdit()
        self.preview.setReadOnly(True)
        self.preview.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
        self.preview.setToolTip(CLEANED_TIP)
        layout.addWidget(self.preview, 1)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        self.email_button = QPushButton("E-mail…")
        self.email_button.setToolTip(f"Opens your e-mail program with the report to {report.ADDRESS}")
        self.save_button = QPushButton("Save…")
        self.copy_button = QPushButton("Copy")
        for button in (self.email_button, self.save_button, self.copy_button):
            buttons.addButton(button, QDialogButtonBox.ButtonRole.ActionRole)
        self.email_button.clicked.connect(self._email)
        self.save_button.clicked.connect(self._save)
        self.copy_button.clicked.connect(self._copy)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(400)
        self._timer.timeout.connect(self.refresh)
        self.about.textChanged.connect(self._later)
        self.refresh()

    def _later(self, *_):
        self._timer.start()

    def chosen(self) -> list[tuple[str, Path]]:
        return [(box.text(), path) for box, path in self.boxes if box.isChecked()]

    def text(self) -> str:
        return report.build(self.chosen(), self.cleaner, self.about.toPlainText())

    def refresh(self):
        """The report again, as it would be sent now."""
        self.preview.setPlainText(self.text())

    # ---- Sending ---------------------------------------------------------------------------

    def _copy(self):
        QApplication.clipboard().setText(self.text())
        self.copy_button.setText("Copied")
        QTimer.singleShot(2000, lambda: self.copy_button.setText("Copy"))

    def _save(self):
        start = str(Path.home() / report.save_name())
        path, _ = QFileDialog.getSaveFileName(self, "Save Report", start, "Text files (*.txt)")
        if path:
            try:
                Path(path).write_text(self.text(), encoding="utf-8")
            except OSError as error:
                QMessageBox.warning(self, "Report a Problem",
                                    f"The report could not be saved: {error.strerror or error}")

    def _email(self):
        from luxtunes.core import sync_log
        folder = (sync_log.folder_of(self.conn) or Path.home()) / "Reports"
        try:
            path = report.save(self.text(), folder)
        except OSError as error:
            QMessageBox.warning(self, "Report a Problem",
                                f"The report could not be saved: {error.strerror or error}")
            return
        body = ("The LuxTunes report is attached. Anything else about the problem can go "
                "here.\n")
        attached = False
        mailer = shutil.which("xdg-email") if sys.platform.startswith("linux") else None
        if mailer:
            try:
                subprocess.Popen([mailer, "--subject", report.SUBJECT, "--body", body,
                                  "--attach", str(path), report.ADDRESS])
                attached = True
            except OSError:
                attached = False
        if not attached:
            QDesktopServices.openUrl(QUrl(
                f"mailto:{report.ADDRESS}?subject={quote(report.SUBJECT)}&body={quote(body)}"))
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))
        QMessageBox.information(
            self, "Report a Problem",
            (f"Your e-mail program should open with the report attached. If it is not "
             f"attached, attach “{path.name}” from the folder that opened."
             if attached else
             f"Your e-mail program should open. Attach “{path.name}” from the folder "
             "that opened, then send."))
