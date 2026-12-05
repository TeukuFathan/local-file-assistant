"""Read-only viewer for earlier conversations retained by this app session."""

from pathlib import Path
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QComboBox, QDialog, QLabel, QPlainTextEdit, QPushButton, QVBoxLayout


class SessionLogDialog(QDialog):
    def __init__(self, log, parent=None):
        super().__init__(parent)
        self.log = log
        self._entries = ()
        self.setWindowTitle("Session chat log")
        self.resize(760, 560)
        layout = QVBoxLayout(self)
        notice = QLabel("Read-only conversations from earlier folders. Kept in memory only and cleared on exit. "
                        "Up to 10 chats, 64 KiB of recent text each. Past proposals cannot be applied.")
        notice.setTextFormat(Qt.TextFormat.PlainText)
        notice.setWordWrap(True)
        layout.addWidget(notice)
        self.selector = QComboBox()
        self.selector.setAccessibleName("Archived conversation")
        self.selector.currentIndexChanged.connect(self._select)
        layout.addWidget(self.selector)
        self.text = QPlainTextEdit()
        self.text.setReadOnly(True)
        self.text.setAccessibleName("Archived conversation text")
        self.text.setPlaceholderText("No earlier folder conversations in this session.")
        layout.addWidget(self.text)
        close = QPushButton("Close")
        close.setAutoDefault(False)
        close.setDefault(False)
        close.clicked.connect(self.close)
        layout.addWidget(close, alignment=Qt.AlignmentFlag.AlignRight)

    def refresh(self):
        entries = self.log.entries
        if entries == self._entries:
            return
        self._entries = entries
        self.selector.clear()
        self.selector.addItems([f"{index + 1}. {Path(entry.folder).name}"
                                for index, entry in enumerate(entries)])
        self.selector.setCurrentIndex(len(entries) - 1)

    def _select(self, index):
        if 0 <= index < len(self._entries):
            entry = self._entries[index]
            self.text.setPlainText(f"Folder: {entry.folder}\nArchived conversation - read-only\n\n{entry.text}")
        else:
            self.text.clear()

    def clear_view(self):
        self._entries = ()
        self.selector.clear()
        self.text.clear()
