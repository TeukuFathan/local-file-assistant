"""Qt Widgets view; the conversation controller owns all workflow decisions."""

from pathlib import Path

from PySide6.QtCore import QTimer, Qt, Signal
from PySide6.QtGui import QTextOption
from PySide6.QtWidgets import (
    QCheckBox, QFileDialog, QFrame, QHBoxLayout, QLabel, QLineEdit,
    QPlainTextEdit, QProgressBar, QPushButton, QScrollArea, QSizePolicy, QVBoxLayout, QWidget,
)

from .formatting import PROPOSAL_STATUS, plan_summary, recovery_summary
from .developer_details import DeveloperDetails
from .theme import apply_theme


class Composer(QPlainTextEdit):
    submitted = Signal()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not event.modifiers():
            self.submitted.emit()
            event.accept()
        else:
            super().keyPressEvent(event)


class DesktopApp(QWidget):
    def __init__(self, controller):
        super().__init__()
        self.c = controller
        self.developer_details = None
        self.setObjectName("app")
        self.font_family = apply_theme(self)
        self.setWindowTitle("Local File Assistant")
        self.resize(1080, 850)
        self.setMinimumSize(820, 650)
        root = QVBoxLayout(self)
        root.setContentsMargins(28, 24, 28, 16)
        root.setSpacing(12)
        root.addWidget(self._label("Local File Assistant", "title"))
        root.addWidget(self._label("Organize by filename. You stay in control.", "muted"))

        context = QFrame()
        context.setProperty("role", "panel")
        context_layout = QVBoxLayout(context)
        context_layout.setContentsMargins(18, 16, 18, 16)
        header = QHBoxLayout()
        self.folder = self._label("No folder selected")
        self.folder.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        header.addWidget(self.folder, 1)
        self.choose = self._button("Choose folder", self._choose)
        header.addWidget(self.choose)
        self.developer_button = self._button("Developer details", self._show_developer_details)
        header.addWidget(self.developer_button)
        context_layout.addLayout(header)
        controls = QHBoxLayout()
        controls.addWidget(self._label("Local model", "muted"))
        self.model = QLineEdit()
        self.model.setText(controller.model)
        self.model.setPlaceholderText("Installed model name")
        self.model.setAccessibleName("Installed local Ollama model")
        self.model.setMinimumWidth(140)
        controls.addWidget(self.model, 1)
        self.model_button = self._button("Change model", lambda: self.c.select_model(self.model.text()), "soft")
        self.scan = self._button("Inspect / rescan", self.c.rescan)
        self.stop = self._button("Stop", self.c.cancel)
        for button in (self.model_button, self.scan, self.stop):
            controls.addWidget(button)
        context_layout.addLayout(controls)
        root.addWidget(context)
        self.status = self._label("", "muted")
        root.addWidget(self.status)
        self.processing = QFrame()
        self.processing.setProperty("role", "panel")
        self.processing.setAccessibleName("Processing status")
        processing_layout = QVBoxLayout(self.processing)
        processing_layout.setContentsMargins(18, 12, 18, 12)
        self.processing_heading = self._label("Local assistant", "heading")
        processing_layout.addWidget(self.processing_heading)
        processing_row = QHBoxLayout()
        self.processing_bar = QProgressBar()
        self.processing_bar.setRange(0, 0)  # Qt's indeterminate busy animation.
        self.processing_bar.setTextVisible(False)
        self.processing_bar.setFixedSize(100, 8)
        self.processing_bar.setAccessibleName("Work in progress")
        processing_row.addWidget(self.processing_bar)
        self.processing_text = self._label("Processing...", "muted")
        processing_row.addWidget(self.processing_text, 1)
        processing_layout.addLayout(processing_row)
        self.recovery_button = self._button("Review recovery evidence", self.c.open_recovery_confirmation, "soft")
        root.addWidget(self.recovery_button)

        self.scroll = QScrollArea()
        self.scroll.setObjectName("conversation")
        self.scroll.setAccessibleName("Conversation")
        self.scroll.viewport().setObjectName("conversationViewport")
        self.scroll.setWidgetResizable(True)
        self.body = QWidget()
        self.body.setObjectName("conversationBody")
        self.body.setAutoFillBackground(False)
        self.messages = QVBoxLayout(self.body)
        self.messages.setContentsMargins(0, 0, 8, 0)
        self.messages.setSpacing(12)
        self.messages.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.scroll.setWidget(self.body)
        root.addWidget(self.scroll, 1)
        root.addWidget(self.processing)

        composer = QFrame()
        composer.setProperty("role", "panel")
        composer_layout = QHBoxLayout(composer)
        composer_layout.setContentsMargins(14, 10, 14, 10)
        self.input = Composer()
        self.input.setObjectName("composer")
        self.input.setAccessibleName("Organization request")
        self.input.setPlaceholderText("Describe how you would like these files organized…")
        self.input.setAcceptDrops(False)
        self.input.setFixedHeight(62)
        self.input.submitted.connect(self._send)
        composer_layout.addWidget(self.input, 1)
        self.send_button = self._button("Send", self._send, "primary")
        composer_layout.addWidget(self.send_button)
        self.explain_button = self._button("Explain last result", self.c.explain_last_result)
        composer_layout.addWidget(self.explain_button)
        root.addWidget(composer)
        root.addWidget(self._label("Filenames only · Enter to send · Shift+Enter for a new line · Review before moving", "footer"))

        self._scroll_timer = QTimer(self)
        self._scroll_timer.setSingleShot(True)
        self._scroll_timer.timeout.connect(self._settle_scroll)
        self._review_anchor = None
        self._review_checks = {}
        self._scroll_to_newest = True
        self._rendered_timeline_length = 0
        self._rendered_confirmation = None
        self._rendered_recovery_confirmation = None
        self.scroll.verticalScrollBar().rangeChanged.connect(self._schedule_scroll)
        self._poll_timer = QTimer(self)
        self._poll_timer.timeout.connect(self._poll)
        self._poll_timer.start(50)
        self.c.on_change = self.render
        self.render()

    @staticmethod
    def _label(text, role=""):
        label = QLabel()
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setText(text)
        label.setWordWrap(True)
        label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        label.setProperty("role", role)
        return label

    @staticmethod
    def _button(text, callback, kind="quiet"):
        button = QPushButton(text)
        button.setProperty("kind", kind)
        # Enter in the composer sends text. No button is a default action.
        button.setAutoDefault(False)
        button.setDefault(False)
        button.clicked.connect(lambda _checked=False: callback())
        return button

    def _choose(self):
        picked = QFileDialog.getExistingDirectory(self, "Choose the folder to organize")
        if picked:
            self.c.select_root(Path(picked))

    def _send(self):
        if self.c.send(self.input.toPlainText()):
            self.input.clear()

    def _show_developer_details(self):
        try:
            if self.developer_details is None:
                self.developer_details = DeveloperDetails(self.c.services.diagnostics, self)
            self.developer_details.refresh(force=True)
            self.developer_details.show()
            self.developer_details.raise_()
        except Exception:
            pass

    def _panel(self, title, *, user=False):
        panel = QFrame()
        panel.setProperty("role", "user" if user else "panel")
        panel.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(8)
        layout.addWidget(self._label(title, "heading"))
        self.messages.addWidget(panel)
        return layout

    def _text(self, layout, text):
        # QPlainTextEdit never interprets model text or paths as HTML/links.
        widget = QPlainTextEdit()
        widget.setFont(self.font())
        widget.setReadOnly(True)
        widget.setPlainText(text)
        widget.setWordWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        widget.setFixedHeight(min(12, max(2, text.count("\n") + len(text) // 100 + 1)) * widget.fontMetrics().lineSpacing() + 12)
        layout.addWidget(widget)

    def _review_section(self, layout, title, text):
        section = QFrame()
        section.setProperty("role", "reviewSection")
        section_layout = QVBoxLayout(section)
        section_layout.setContentsMargins(14, 12, 14, 12)
        section_layout.setSpacing(8)
        section_layout.addWidget(self._label(title, "muted"))
        self._text(section_layout, text)
        layout.addWidget(section)
        return section_layout

    def _card(self, card):
        c = self.c
        layout = self._panel(f"MOVE REVIEW · {card.status}")
        status = ("Submitted for execution. See the application result for confirmed outcomes."
                  if card.status == "Submitted" else PROPOSAL_STATUS)
        layout.addWidget(self._label(status, "muted"))
        self._review_section(layout, "Explanation", card.explanation)
        layout = self._review_section(layout, "Action plan", plan_summary(card.plan))
        active = (card.status == "Current" and c.plan is card.plan and not c.busy
                  and not c.closing and c.state in ("reviewable", "confirming"))
        if card.status in ("Current", "Updating selection") and c.snapshot:
            files = {file.file_id: file.filename for file in c.snapshot.files}
            existing = {item.relative_path.casefold() for op in card.plan.operations
                        for item in op.observations if item.present and item.kind == "directory"}
            paths = {op.request.source: op.request.destination for op in card.plan.operations if op.request.action == "move"}
            checks = {}
            for move in card.proposal["moves"]:
                identifier, folder = move["file_id"], move["destination_folder"]
                source = files[identifier]
                destination = paths.get(source, f"{folder}/{source}")
                row = QHBoxLayout()
                check = QCheckBox()
                check.setAccessibleName(f"Select move {source} to {destination}")
                check.setChecked(identifier in card.selected)
                check.setEnabled(active)
                self._review_checks[id(card), identifier] = check
                checks[identifier] = check
                row.addWidget(check)
                status = ("not selected; revalidated when selected" if identifier not in card.selected
                          else "already exists" if folder.casefold() in existing
                          else "new; created only if selected and confirmed")
                self._text(row, f"{source} -> {destination}\nFolder: {status}")
                layout.addLayout(row)
                check.toggled.connect(lambda _checked, card=card, plan_id=card.plan.plan_id,
                                      identifier=identifier, selection=checks:
                                      self._select_moves(card, plan_id, identifier, selection))
        button = self._button("Review and apply", lambda plan_id=card.plan.plan_id: c.open_confirmation(plan_id), "primary")
        button.setEnabled(active and bool(card.plan.operations) and c.state == "reviewable")
        layout.addWidget(button, alignment=Qt.AlignmentFlag.AlignRight)

    def _select_moves(self, card, plan_id, identifier, checks):
        if self.c.plan is None or self.c.plan.plan_id != plan_id:
            return
        check = checks[identifier]
        self._review_anchor = (id(card), identifier,
                               check.mapTo(self.scroll.viewport(), check.rect().center()).y(), check.hasFocus())
        self._scroll_to_newest = False
        if not self.c.select_moves(plan_id, tuple(key for key, value in checks.items() if value.isChecked())):
            self._review_anchor = None

    def _actions(self, layout, title, confirm, cancel):
        actions = QHBoxLayout()
        actions.addStretch()
        actions.addWidget(self._button("Cancel", cancel))
        button = self._button(title, confirm, "primary")
        actions.addWidget(button)
        layout.addLayout(actions)

    def render(self):
        c = self.c
        # A subset edit changes the plan inside its existing timeline card.
        # Replies and newly opened confirmation instead reveal the newest content.
        self._scroll_to_newest = (
            len(c.timeline) != self._rendered_timeline_length
            or c.confirmation is not None and c.confirmation is not self._rendered_confirmation
            or c.recovery_confirmation is not None and c.recovery_confirmation is not self._rendered_recovery_confirmation
        )
        if self._scroll_to_newest:
            self._review_anchor = None
        self._rendered_timeline_length = len(c.timeline)
        self._rendered_confirmation = c.confirmation
        self._rendered_recovery_confirmation = c.recovery_confirmation
        self._refresh_processing()
        self.folder.setText(f"Folder: {c.root}" if c.root else "No folder selected")
        self.choose.setText("Choose folder" if c.root is None else "Change folder")
        folder_kind = "attention" if c.root is None else "quiet"
        if self.choose.property("kind") != folder_kind:
            self.choose.setProperty("kind", folder_kind)
            self.choose.style().unpolish(self.choose)
            self.choose.style().polish(self.choose)
            self.choose.update()
        self.status.setText(f"{c.state.replace('_', ' ').capitalize()} | Model: {c.model or 'none selected'} | "
                            f"Ollama: {c.model_status}" + (" | Closing: waiting for worker outcome" if c.closing else ""))
        frozen = c.state == "applying" or c.closing
        self.choose.setEnabled(not frozen)
        self.scan.setEnabled(not frozen and c.root is not None)
        for widget in (self.model, self.model_button):
            widget.setEnabled(not frozen and not c.busy)
        self.input.setEnabled(not frozen)
        self.send_button.setEnabled(not c.busy and not c.closing
                                    and (not c.recovery_blocked or c.last_organization is not None))
        self.explain_button.setVisible(c.last_organization is not None)
        self.explain_button.setEnabled(not c.busy and not frozen)
        self.stop.setEnabled(c.busy)
        self.recovery_button.setVisible(c.recovery_review is not None)
        self.recovery_button.setEnabled(not c.busy and not c.closing)
        self._review_checks = {}
        while self.messages.count():
            widget = self.messages.takeAt(0).widget()
            widget.setEnabled(False)
            widget.hide()
            widget.deleteLater()
        for kind, value in c.timeline:
            if kind == "message":
                role, text = value
                self._text(self._panel(role, user=role == "You"), text)
            else:
                self._card(value)
        if c.confirmation:
            plan = c.confirmation
            layout = self._panel("CONFIRM MOVES · Exact selected plan")
            self._text(layout, plan_summary(plan))
            self._actions(layout, "Confirm moves", lambda: c.confirm_moves(plan.plan_id), c.cancel_confirmation)
        if c.recovery_confirmation:
            review = c.recovery_confirmation
            layout = self._panel("RECOVERY · Separate acknowledgement")
            self._text(layout, recovery_summary(review))
            self._actions(layout, "Confirm acknowledgement", lambda: c.confirm_recovery(review), c.cancel_recovery_confirmation)
        self._schedule_scroll()

    def _schedule_scroll(self):
        self._scroll_timer.stop()
        if not self.c.closing:
            self._scroll_timer.start(0)

    def _settle_scroll(self):
        self.messages.activate()
        scrollbar = self.scroll.verticalScrollBar()
        if self._review_anchor is not None:
            card_id, identifier, y, focused = self._review_anchor
            check = self._review_checks.get((card_id, identifier))
            if check is not None:
                if focused and check.isEnabled():
                    check.setFocus(Qt.FocusReason.OtherFocusReason)
                current_y = check.mapTo(self.scroll.viewport(), check.rect().center()).y()
                scrollbar.setValue(scrollbar.value() + current_y - y)
            if not self.c.busy:
                self._review_anchor = None
        elif self._scroll_to_newest:
            scrollbar.setValue(scrollbar.maximum())

    def _poll(self):
        self.c.worker.poll()
        self._refresh_processing()
        try:
            if self.developer_details is not None and self.developer_details.isVisible():
                self.developer_details.refresh()
        except Exception:
            pass
        if self.c.closed:
            self.close()

    def _refresh_processing(self):
        """Observe actual worker activity; never infer it from a conversation label."""
        status = self.c.processing_status()
        if status:
            stopping = self.c.cancel_event.is_set() or self.c.closing
            self.processing_text.setText("Stopping... waiting for current work." if stopping else status)
        else:
            self.processing_text.clear()
        self.processing.setVisible(bool(status))

    def closeEvent(self, event):
        self.c.close()
        if self.c.closed:
            self._poll_timer.stop()
            self._scroll_timer.stop()
            try:
                if self.developer_details is not None:
                    self.developer_details.close()
            except Exception:
                pass
            self.c.on_change = lambda: None
            event.accept()
        else:
            event.ignore()  # Keep polling; never join a worker on the GUI thread.
