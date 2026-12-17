"""Small presentation widgets for starting a conversation and choosing a model."""

from math import ceil

from ..memory import available_memory
from .icons import file_icon_spec, icon as review_icon

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QTextOption
from PySide6.QtWidgets import QCheckBox, QDialog, QHBoxLayout, QLabel, QLineEdit, QPushButton, QSizePolicy, QTextEdit, QVBoxLayout, QWidget


FOLDER_CONTEXT_HINT = (
    "Tell me about your files and how you want them grouped.\n"
    "I use filenames, never file contents. You review every move."
)


def _label(text, role):
    label = QLabel()
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setText(text)
    label.setWordWrap(True)
    label.setProperty("role", role)
    return label


def _button(text, callback):
    button = QPushButton(text)
    button.setAutoDefault(False)
    button.setDefault(False)
    button.clicked.connect(lambda _checked=False: callback())
    return button


class Welcome(QWidget):
    """Suggestions fill the local draft; only Send dispatches a request."""

    def __init__(self, draft, start_tidy, parent=None):
        super().__init__(parent)
        self.setObjectName("welcome")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(40, 24, 40, 24)
        layout.setSpacing(16)
        layout.addStretch(2)
        mark = _label("\u2726", "welcomeMark")
        layout.addWidget(mark, alignment=Qt.AlignmentFlag.AlignHCenter)
        eyebrow = _label("A LITTLE LESS CLUTTER", "eyebrow")
        layout.addWidget(eyebrow, alignment=Qt.AlignmentFlag.AlignHCenter)
        title = _label("What would you like to organize?", "welcomeTitle")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(title)
        self.hint = _label("Choose a folder to get started.\n" + FOLDER_CONTEXT_HINT, "welcomeHint")
        self.hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.hint)
        layout.addSpacing(12)
        self.tidy_button = _button("Tidy by filename", start_tidy)
        self.tidy_button.setToolTip("Ask the local model for folder ideas based on the selected filenames.")
        layout.addWidget(self.tidy_button, alignment=Qt.AlignmentFlag.AlignHCenter)
        self.suggestions = []
        for title, request in (
            ("Bring related projects together", "Group files that appear to belong to the same project. Leave uncertain files unchanged."),
            ("Give everyday documents a home", "Suggest useful folders for my everyday documents, based on their filenames."),
            ("Organize by theme or subject",
             "These files include game documents, finances and lecture notes. "
             "Group game documents by theme, finances by year, and lecture notes and annotations "
             "by subject (maths or physics). Leave uncertain files unchanged."),
            ("Help me tidy up gently", "Suggest a small organization plan. Leave ambiguous files where they are."),
        ):
            button = _button(title + "  \u2192", lambda request=request: draft(request))
            button.setProperty("kind", "suggestion")
            button.setMinimumWidth(340)
            self.suggestions.append(button)
            layout.addWidget(button, alignment=Qt.AlignmentFlag.AlignHCenter)
        layout.addStretch(3)


class ModelSettings(QDialog):
    """Changing a model uses the existing controller invalidation boundary."""

    def __init__(self, controller, parent=None):
        super().__init__(parent)
        self.c = controller
        self.setWindowTitle("Local model")
        self.setModal(True)
        self.setMinimumWidth(440)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 24, 24, 24)
        layout.setSpacing(16)
        layout.addWidget(_label("Local model", "dialogTitle"))
        layout.addWidget(_label("Use the name of a model installed in Ollama. Changing it clears the current review and conversation context.", "muted"))
        self.model = QLineEdit(controller.model)
        self.model.setAccessibleName("Installed local Ollama model")
        layout.addWidget(self.model)
        choices = QHBoxLayout()
        self.lightweight = _button("Lightweight (4B)", lambda: self.model.setText("qwen3.5:4b"))
        self.quality = _button("High quality (9B)", lambda: self.model.setText("qwen3.5:9b"))
        choices.addWidget(self.lightweight)
        choices.addWidget(self.quality)
        layout.addLayout(choices)
        self.memory_hint = _label("", "muted")
        layout.addWidget(self.memory_hint)
        self.status = _label(controller.model_status, "muted")
        layout.addWidget(self.status)
        actions = QHBoxLayout()
        actions.addStretch()
        actions.addWidget(_button("Cancel", self.reject))
        self.apply_button = _button("Change model", self._apply)
        self.apply_button.setProperty("kind", "primary")
        actions.addWidget(self.apply_button)
        layout.addLayout(actions)

    def open_current(self):
        if self.c.busy or self.c.closing or self.c.state == "applying":
            return
        self.model.setText(self.c.model)
        sample = available_memory()
        advice = ("Try Lightweight first on this PC." if sample.prefer_lightweight
                  else "Lightweight uses less memory. High quality uses the larger model.")
        self.memory_hint.setText(advice + "\n" + sample.summary())
        self.status.setText(self.c.model_status)
        self.show()
        self.model.setFocus()

    def _apply(self):
        if self.c.select_model(self.model.text()):
            self.accept()


class UserMessage(QTextEdit):
    """Selectable plain text whose full rendered height belongs to the chat."""

    def __init__(self, text, parent=None):
        super().__init__(parent)
        self.setObjectName("userMessage")
        self.setProperty("role", "userMessage")
        self.setReadOnly(True)
        self.setAcceptRichText(False)
        self.setWordWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        policy = QSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)
        self.document().setDocumentMargin(0)
        self.setPlainText(text)

    def heightForWidth(self, width):
        # Measure before layout places later review rows, so resizing a bubble
        # does not move the checkbox the user is currently reviewing.
        document = self.document().clone()
        document.setTextWidth(max(1, width - 2 * self.frameWidth() - 2))
        return ceil(document.documentLayout().documentSize().height()) + 2 * self.frameWidth() + 2


class FileSelection(QCheckBox):
    """One accessible, keyboard-operable click target for a wrapping file row."""

    def __init__(self, filename, included, parent=None):
        super().__init__(parent)
        self.setProperty("fileSelection", True)
        self.setProperty("included", "true" if included else "false")
        self.setChecked(included)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        policy = QSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)
        row = QHBoxLayout(self)
        row.setContentsMargins(12, 8, 38, 8)
        row.setSpacing(10)
        icon = QLabel(self)
        icon.setTextFormat(Qt.TextFormat.PlainText)
        icon.setPixmap(review_icon(file_icon_spec(filename)[0], muted=not included, size=20).pixmap(20, 20))
        icon.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        row.addWidget(icon)
        label = _label(filename, "fileName")
        label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        row.addWidget(label, 1)

    def hitButton(self, position):
        return self.rect().contains(position)

    def sizeHint(self):
        return self.layout().sizeHint().expandedTo(QSize(100, 36))

    def minimumSizeHint(self):
        return QSize(60, 36)

    def heightForWidth(self, width):
        return max(36, self.layout().totalHeightForWidth(width))
