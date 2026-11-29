"""Restore from Firmware…: the newest of Apple's firmware for this iPod, named by
iPod and version ("iPod (5th generation) 1.3"), where to get it (one file per
version of the hardware, the same firmware under another hardware ID left out:
firmware.TWINS), a check that the file you downloaded is the genuine one
(core/ipod/firmware.py), and writing it to the iPod (core/ipod/restore.py).

Each file has a link to its copy on the Internet Archive. LuxTunes itself never
downloads it: Download hands the link to your web browser, and Copy Link puts
it on the clipboard.

LuxTunes writes firmware only to the iPods in restore.RESTORABLE; for the
others the dialog still checks the file and says how those iPods are restored.
The text here avoids contractions: these are directions to follow exactly.
"""

from __future__ import annotations

import logging
import tempfile

from PySide6.QtCore import Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QFrame,
    QLabel,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from luxtunes.core.ipod import firmware, restore


class RestoreWorker(QThread):
    """Takes the image out of the .ipsw and has it written to the iPod (the
    administrator's permission is asked for meanwhile)."""
    succeeded = Signal()
    failed = Signal(str)

    def __init__(self, ipod, ipsw: str, found, parent=None):
        super().__init__(parent)
        self.ipod, self.ipsw, self.found = ipod, ipsw, found

    def run(self):
        try:
            with tempfile.TemporaryDirectory(prefix="luxtunes-firmware-") as folder:
                image = restore.extract_image(self.ipsw, self.found, folder)
                restore.write_firmware(self.ipod.mountpoint, image)
        except restore.RestoreError as error:
            self.failed.emit(str(error))
            return
        except Exception as error:
            logging.getLogger(__name__).exception("writing the firmware failed")
            self.failed.emit(f"The firmware was not written ({error}).")
            return
        self.succeeded.emit()


class FirmwareDialog(QDialog):
    def __init__(self, ipod, name: str, parent=None):
        super().__init__(parent)
        self.ipod, self.name = ipod, name
        self.found, self.path, self.worker = None, None, None
        self.setWindowTitle("Restore from Firmware")
        self.setMinimumWidth(560)
        # Everything but Close is in a scrolling area, and the window is made as
        # tall as its text needs (_fit) whenever the text changes. A window
        # does not grow by itself for wrapped text: it squeezed the lines
        # together, one over another, and nothing could be read.
        outer = QVBoxLayout(self)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.body = QWidget()
        layout = QVBoxLayout(self.body)
        layout.setContentsMargins(0, 0, 0, 0)
        self.scroll.setWidget(self.body)
        outer.addWidget(self.scroll, 1)
        wanted = firmware.all_firmware_for(ipod)
        offered = firmware.firmware_for(ipod)
        if not wanted:
            intro = f"LuxTunes does not know which firmware “{name}” takes."
        elif len(offered) == 1:
            intro = f"The newest version of Apple's iPod software for “{name}” is:"
        else:
            intro = (f"LuxTunes cannot tell which version of the {ipod.identity.name} "
                     f"“{name}” is, so the firmware for each version is listed. If you are "
                     "not sure which one you have, choose any of them: LuxTunes tells you "
                     "if the file is not made for this iPod.")
        top = QLabel(intro)
        top.setWordWrap(True)
        layout.addWidget(top)

        grid = QGridLayout()
        for row, f in enumerate(offered):
            label = QLabel(f"<b>{f.label}</b>")
            label.setTextFormat(Qt.TextFormat.RichText)
            label.setToolTip(f.file_name)
            download = QPushButton("Download")
            download.setToolTip(f.url)
            download.clicked.connect(lambda _=False, url=f.url:
                                     QDesktopServices.openUrl(QUrl(url)))
            copy_link = QPushButton("Copy Link")
            copy_link.setToolTip(f.url)
            copy_link.clicked.connect(lambda _=False, url=f.url: self._copy_link(url))
            grid.addWidget(label, row, 0)
            grid.addWidget(download, row, 1)
            grid.addWidget(copy_link, row, 2)
        grid.setColumnStretch(0, 1)
        layout.addLayout(grid)

        self.writable = bool(wanted) and all(restore.can_restore(f) for f in wanted)
        steps = ("1. Click Download. Your web browser downloads the file from the "
                 "Internet Archive's copy of Apple's firmware files.\n"
                 "2. Click Choose Firmware File and select the downloaded file. LuxTunes "
                 "checks that it is genuine and made for this iPod.")
        if self.writable:
            steps += ("\n3. Click Restore iPod. LuxTunes writes the firmware to the iPod. "
                      "Your computer asks for an administrator password first.")
        steps += ("\n\nAn older version of this iPod's firmware also works, if you have "
                  "one: choose it in step 2 and LuxTunes checks it the same way.")
        where = QLabel(steps)
        where.setWordWrap(True)
        layout.addWidget(where)
        if wanted and not self.writable:
            note = QLabel("LuxTunes can check the firmware file for this iPod but cannot "
                          "install it. This iPod receives firmware only through Apple's "
                          "restore mode over USB, which only iTunes (on Windows) or Finder "
                          "(on a Mac) can use.")
            note.setWordWrap(True)
            note.setObjectName("hintNote")
            layout.addWidget(note)
        self.copied = QLabel()
        self.copied.setObjectName("hintNote")
        layout.addWidget(self.copied)

        self.choose = QPushButton("Choose Firmware File…")
        self.choose.setEnabled(bool(wanted))
        self.choose.clicked.connect(self._choose)
        self.restore_button = QPushButton("Restore iPod…")
        self.restore_button.setEnabled(False)
        self.restore_button.setVisible(self.writable)
        self.restore_button.clicked.connect(self._restore)
        actions = QHBoxLayout()
        actions.addWidget(self.choose)
        actions.addWidget(self.restore_button)
        actions.addStretch(1)
        layout.addLayout(actions)
        self.result = QLabel()
        self.result.setWordWrap(True)
        layout.addWidget(self.result)

        layout.addStretch(1)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        self.buttons.rejected.connect(self.reject)
        outer.addWidget(self.buttons)

    def showEvent(self, event):
        super().showEvent(event)
        QTimer.singleShot(0, self._fit)

    def _fit(self):
        """As tall as the text needs at the window's width, up to what fits on
        the screen (beyond that, the text scrolls)."""
        width = self.scroll.viewport().width()
        if width <= 0:
            return
        needed = self.body.layout().totalHeightForWidth(width) \
            if self.body.layout().hasHeightForWidth() else self.body.sizeHint().height()
        extra = self.height() - self.scroll.viewport().height()
        screen = self.screen().availableGeometry() if self.screen() is not None else None
        tallest = screen.height() - 80 if screen is not None else needed + extra
        height = min(needed + extra, tallest)
        if height > self.height():
            self.resize(self.width(), height)
            if screen is not None and self.geometry().bottom() > screen.bottom():
                self.move(self.x(), max(screen.top(), screen.bottom() - self.frameGeometry().height()))

    def _say(self, text: str):
        self.result.setText(text)
        QTimer.singleShot(0, self._fit)

    def _copy_link(self, url: str):
        QGuiApplication.clipboard().setText(url)
        self.copied.setText("The link is copied. Paste it into your web browser's address bar.")
        QTimer.singleShot(0, self._fit)

    def _choose(self):
        path, _ = QFileDialog.getOpenFileName(self, "Choose Firmware File", "",
                                              "iPod firmware (*.ipsw);;All files (*)")
        if not path:
            return
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            found, why = firmware.check_file(self.ipod, path)
        finally:
            QApplication.restoreOverrideCursor()
        self.found, self.path = found, path
        self.restore_button.setEnabled(found is not None and restore.can_restore(found))
        if found is None:
            self._say(why)
        elif restore.can_restore(found):
            self._say(f"This file is the genuine {found.label} firmware for this "
                                "iPod. Click Restore iPod to install it.")
        else:
            self._say(f"This file is the genuine {found.label} firmware for this "
                                "iPod. LuxTunes cannot install it on this iPod: use iTunes "
                                "(on Windows) or Finder (on a Mac).")

    def _restore(self):
        if self.found is None:
            return
        box = QMessageBox(QMessageBox.Icon.Warning, "Restore from Firmware",
                          f"Install {self.found.label} on “{self.name}”?", parent=self)
        box.setInformativeText(
            "LuxTunes writes this firmware to the iPod's hidden firmware area, replacing the "
            "firmware there now. Your songs, playlists, and other files on the iPod are not "
            "changed.\n\nIf Rockbox is installed, its boot loader is replaced too, so the "
            "iPod starts Apple's software. The Rockbox files stay on the iPod.\n\nDo not "
            "unplug the iPod until LuxTunes says the firmware is written. Your computer asks "
            "for an administrator password first.")
        go = box.addButton("Restore", QMessageBox.ButtonRole.DestructiveRole)
        box.addButton(QMessageBox.StandardButton.Cancel)
        box.exec()
        if box.clickedButton() is not go:
            return
        self._set_busy(True)
        self._say("Writing the firmware to the iPod. Do not unplug the iPod.")
        self.worker = RestoreWorker(self.ipod, self.path, self.found, self)
        self.worker.succeeded.connect(self._restored)
        self.worker.failed.connect(self._not_restored)
        self.worker.finished.connect(lambda: self._set_busy(False))
        self.worker.start()

    def _restored(self):
        self._say(
            f"{self.found.label} is written to the iPod. Next:\n"
            "1. Eject the iPod in LuxTunes, then unplug it.\n"
            "2. The iPod restarts and installs the firmware. If it shows a picture of a "
            "cable, connect it to your computer or to a power adapter and wait while it "
            "shows a progress bar.\n"
            "Your songs and other files are still on the iPod.")

    def _not_restored(self, message: str):
        self._say(message)

    def _set_busy(self, busy: bool):
        self.choose.setEnabled(not busy)
        self.restore_button.setEnabled(not busy and self.found is not None
                                       and restore.can_restore(self.found))
        self.buttons.setEnabled(not busy)

    def reject(self):
        if self.worker is not None and self.worker.isRunning():
            return                          # not while the firmware is being written
        super().reject()

    def closeEvent(self, event):
        if self.worker is not None and self.worker.isRunning():
            event.ignore()
            return
        super().closeEvent(event)
