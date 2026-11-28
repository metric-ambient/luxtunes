"""Restore from Firmware…: which of Apple's firmware files this iPod takes,
where to get it, and a check that the file you downloaded is the genuine one
(core/ipod/firmware.py). LuxTunes itself never downloads it: Open Page hands
the address to your web browser, and Copy Link puts it on the clipboard.

Writing the firmware onto the iPod comes later, one iPod family at a time;
until then the dialog says so after the check.
"""

from __future__ import annotations

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
)

from luxtunes.core.ipod import firmware


class FirmwareDialog(QDialog):
    def __init__(self, ipod, name: str, parent=None):
        super().__init__(parent)
        self.ipod = ipod
        self.setWindowTitle("Restore from Firmware")
        self.setMinimumWidth(520)
        layout = QVBoxLayout(self)
        wanted = firmware.firmware_for(ipod)
        if not wanted:
            intro = f"LuxTunes doesn't know which firmware “{name}” takes."
        elif len(wanted) == 1:
            f = wanted[0]
            intro = (f"“{name}” takes this firmware file from Apple:<br><br>"
                     f"<b>{f.file_name}</b> (iPod software {f.version})")
        else:
            rows = "<br>".join(f"<b>{f.file_name}</b>: {f.model}" for f in wanted)
            intro = (f"“{name}” takes one of these firmware files from Apple, depending on "
                     f"which version of the {ipod.identity.name} it is:<br><br>{rows}<br><br>"
                     "Not sure which? Choose any of them: LuxTunes says if it's the wrong one.")
        top = QLabel(intro)
        top.setWordWrap(True)
        top.setTextFormat(Qt.TextFormat.RichText)
        layout.addWidget(top)

        where = QLabel("Download it from The Apple Wiki's iPod firmware page, which links to "
                       "Apple's own copies, then choose it here. LuxTunes checks it's the genuine "
                       "file for this iPod.")
        where.setWordWrap(True)
        layout.addWidget(where)
        links = QHBoxLayout()
        open_page = QPushButton("Open Page")
        open_page.setToolTip(firmware.FIRMWARE_PAGE)
        open_page.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(firmware.FIRMWARE_PAGE)))
        copy_link = QPushButton("Copy Link")
        copy_link.clicked.connect(self._copy_link)
        links.addWidget(open_page)
        links.addWidget(copy_link)
        links.addStretch(1)
        layout.addLayout(links)
        self.copied = QLabel()
        self.copied.setObjectName("hintNote")
        layout.addWidget(self.copied)

        self.choose = QPushButton("Choose Firmware File…")
        self.choose.setEnabled(bool(wanted))
        self.choose.clicked.connect(self._choose)
        row = QHBoxLayout()
        row.addWidget(self.choose)
        row.addStretch(1)
        layout.addLayout(row)
        self.result = QLabel()
        self.result.setWordWrap(True)
        layout.addWidget(self.result)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _copy_link(self):
        QGuiApplication.clipboard().setText(firmware.FIRMWARE_PAGE)
        self.copied.setText("Copied. Paste it into your web browser.")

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
        if found is None:
            self.result.setText(why)
            return
        self.result.setText(f"That's the genuine {found.file_name} (iPod software "
                            f"{found.version}) for this iPod.\n\nLuxTunes can't put firmware "
                            "on an iPod yet: that part is being built one iPod family at a "
                            "time. Keep the file; it will be the one to choose.")
