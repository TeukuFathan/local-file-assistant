"""Small trusted settings dialog; no AI or filesystem-operation authority."""

from pathlib import Path
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog, QFileDialog, QHBoxLayout, QLabel, QListWidget, QPushButton, QVBoxLayout,
)


class ProtectedFolders(QDialog):
    def __init__(self, folders, save, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Protected folders")
        self.setModal(True)
        self.resize(650, 400)
        self._save = save
        self._initial = tuple(folders)
        layout = QVBoxLayout(self)
        description = QLabel()
        description.setTextFormat(Qt.TextFormat.PlainText)
        description.setWordWrap(True)
        description.setText(
            "Windows, Program Files, ProgramData and your AppData locations are always protected. "
            "Whole drives and hidden/system entries cannot be organized. These rules cannot be disabled.\n\n"
            "Add folders below to exclude them and everything inside them. Excluded names are not sent to Ollama. "
            "Saving clears the current scan, conversation context and pending review; choose your folder again.")
        layout.addWidget(description)
        self.folders = QListWidget()
        self.folders.setAccessibleName("User protected folders")
        self.folders.addItems([str(folder) for folder in folders])
        layout.addWidget(self.folders)
        buttons = QHBoxLayout()
        self.add_button = self._button("Add folder", self._add)
        self.remove_button = self._button("Remove selected", self._remove)
        self.save_button = self._button("Save protections", self._commit)
        for button in (self.add_button, self.remove_button, self.save_button,
                       self._button("Cancel", self.reject)):
            buttons.addWidget(button)
        layout.addLayout(buttons)
        self.folders.currentRowChanged.connect(self._refresh)
        self._refresh()

    @staticmethod
    def _button(text, callback):
        button = QPushButton(text)
        button.setAutoDefault(False)
        button.setDefault(False)
        button.clicked.connect(lambda _checked=False: callback())
        return button

    def _paths(self):
        return tuple(Path(self.folders.item(index).text()) for index in range(self.folders.count()))

    def _refresh(self):
        self.remove_button.setEnabled(self.folders.currentRow() >= 0)
        self.save_button.setEnabled(self._paths() != self._initial)

    def _add(self):
        picked = QFileDialog.getExistingDirectory(self, "Choose a folder to protect")
        if picked and Path(picked) not in self._paths():
            self.folders.addItem(str(Path(picked)))
        self._refresh()

    def _remove(self):
        row = self.folders.currentRow()
        if row >= 0:
            self.folders.takeItem(row)
        self._refresh()

    def _commit(self):
        if self._save(self._paths()):
            self.accept()
