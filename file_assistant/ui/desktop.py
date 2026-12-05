"""Qt Widgets view; the conversation controller owns all workflow decisions."""

from pathlib import Path

from PySide6.QtCore import QEvent, QTimer, Qt, Signal
from PySide6.QtGui import QTextOption
from PySide6.QtWidgets import (
    QCheckBox, QFileDialog, QFrame, QHBoxLayout, QLabel, QMenu, QStackedWidget,
    QPlainTextEdit, QProgressBar, QPushButton, QScrollArea, QSizePolicy, QVBoxLayout, QWidget,
)

from .formatting import PROPOSAL_STATUS, plan_summary, recovery_summary, rejection_summary
from .chat_widgets import FOLDER_CONTEXT_HINT, ModelSettings, UserMessage, Welcome
from .developer_details import DeveloperDetails
from .protected_folders import ProtectedFolders
from .session_log_dialog import SessionLogDialog
from .theme import apply_theme, apply_title_bar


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
        self.protected_dialog = None
        self.session_log_dialog = None
        self._chat_generation = controller.chat_generation
        self.setObjectName("app")
        self.font_family = apply_theme(self)
        self.setWindowTitle("Local File Assistant")
        self.resize(1080, 850)
        self.setMinimumSize(820, 650)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        self.header = QFrame()
        self.header.setObjectName("appHeader")
        header = QHBoxLayout(self.header)
        header.setContentsMargins(28, 12, 28, 16)
        header.addWidget(self._label("Local File Assistant", "brand"))
        header.addWidget(self._label("LOCAL AI", "headerBadge"))
        header.addStretch()
        self.settings_button = self._button("Settings", self._show_settings, "header")
        header.addWidget(self.settings_button)
        root.addWidget(self.header)

        self.model_settings = ModelSettings(controller, self)
        self.model = self.model_settings.model
        self.model_button = self.model_settings.apply_button
        self.settings_menu = QMenu(self)
        self.settings_menu.setToolTipsVisible(True)
        self.model_action = self.settings_menu.addAction("Local model...", self.model_settings.open_current)
        self.protection_action = self.settings_menu.addAction("Protected folders...", self.c.open_protected_folders)
        self.settings_menu.addSeparator()
        self.scan = self.settings_menu.addAction("Rescan folder", self.c.rescan)
        self.scan.setToolTip("Manually refresh filenames and safety checks. Clears AI context and the pending review; "
                             "does not move files. AI requests already refresh filenames automatically.")
        self.session_log_action = self.settings_menu.addAction("Session chat log", self._show_session_log)
        self.session_log_action.setToolTip("Read earlier folder conversations from this session. Cleared when the app closes.")
        self.developer_action = self.settings_menu.addAction("Developer details", self._show_developer_details)

        page = QHBoxLayout()
        page.setContentsMargins(28, 0, 28, 16)
        page.addStretch()
        content = QWidget()
        content.setMaximumWidth(940)
        page.addWidget(content, 1)
        page.addStretch()
        root.addLayout(page, 1)
        column = QVBoxLayout(content)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(10)
        context = QFrame()
        context.setObjectName("folderContext")
        context_row = QHBoxLayout(context)
        context_row.setContentsMargins(0, 14, 0, 14)
        self.folder = self._label("Choose a folder to get started", "folder")
        self.folder.setWordWrap(False)
        self.folder.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        context_row.addWidget(self.folder, 1)
        self.choose = self._button("Choose folder", self._choose, "primary")
        self.choose.setToolTip("Select the folder to organize. Switching folders starts a new chat; the previous chat stays in the session log until exit.")
        context_row.addWidget(self.choose)
        column.addWidget(context)
        self.status = self._label("", "muted")
        column.addWidget(self.status)
        self.recovery_button = self._button("Review recovery evidence", self.c.open_recovery_confirmation)
        column.addWidget(self.recovery_button)

        self.stage = QStackedWidget()
        self.welcome = Welcome(self._fill_draft)
        self.welcome_scroll = QScrollArea()
        self.welcome_scroll.viewport().setObjectName("welcomeViewport")
        self.welcome_scroll.setWidgetResizable(True)
        self.welcome_scroll.setWidget(self.welcome)
        self.stage.addWidget(self.welcome_scroll)
        self.scroll = QScrollArea()
        self.scroll.setObjectName("conversation")
        self.scroll.setAccessibleName("Conversation")
        self.scroll.viewport().setObjectName("conversationViewport")
        self.scroll.setWidgetResizable(True)
        self.body = QWidget()
        self.body.setObjectName("conversationBody")
        self.body.setAutoFillBackground(False)
        self.messages = QVBoxLayout(self.body)
        self.messages.setContentsMargins(0, 12, 8, 12)
        self.messages.setSpacing(24)
        self.messages.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.scroll.setWidget(self.body)
        self.stage.addWidget(self.scroll)
        column.addWidget(self.stage, 1)

        self.processing = QFrame()
        self.processing.setAccessibleName("Processing status")
        processing_row = QHBoxLayout(self.processing)
        processing_row.setContentsMargins(4, 4, 4, 4)
        self.processing_heading = self._label("Assistant", "heading")
        processing_row.addWidget(self.processing_heading)
        self.processing_bar = QProgressBar()
        self.processing_bar.setRange(0, 0)
        self.processing_bar.setTextVisible(False)
        self.processing_bar.setFixedSize(72, 4)
        self.processing_bar.setAccessibleName("Work in progress")
        processing_row.addWidget(self.processing_bar)
        self.processing_text = self._label("Processing...", "muted")
        processing_row.addWidget(self.processing_text, 1)
        column.addWidget(self.processing)

        self.composer_shell = QFrame()
        self.composer_shell.setObjectName("composerShell")
        composer_layout = QHBoxLayout(self.composer_shell)
        composer_layout.setContentsMargins(12, 10, 12, 10)
        self.input = Composer()
        self.input.setObjectName("composer")
        self.input.setAccessibleName("Organization request")
        self.input.setPlaceholderText(
            "Describe your files: game documents, finances, lecture notes or annotations.\n"
            "How should I group them? For example, games by theme, finances by year, "
            "or lectures by subject (maths or physics)."
        )
        self.input.setAcceptDrops(False)
        self.input.setFixedHeight(104)
        self.input.submitted.connect(self._send)
        composer_layout.addWidget(self.input, 1)
        self.stop = self._button("Stop", self.c.cancel)
        composer_layout.addWidget(self.stop)
        self.send_button = self._button("Send", self._send, "primary")
        composer_layout.addWidget(self.send_button)
        column.addWidget(self.composer_shell)
        footer = QHBoxLayout()
        footer.addWidget(self._label("Filenames only. Every move needs your confirmation.", "footer"), 1)
        self.explain_button = self._button("Explain last result", self.c.explain_last_result)
        footer.addWidget(self.explain_button)
        column.addLayout(footer)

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

    def _show_session_log(self):
        if self.c.closing:
            return
        if self.session_log_dialog is None:
            self.session_log_dialog = SessionLogDialog(self.c.session_log, self)
        self.session_log_dialog.refresh()
        self.session_log_dialog.show()
        self.session_log_dialog.raise_()

    def _show_settings(self):
        self.settings_menu.popup(self.settings_button.mapToGlobal(self.settings_button.rect().bottomLeft()))

    def _fill_draft(self, text):
        # A starter is editable text, never an automatic send or approval.
        if not self.c.busy and not self.c.closing:
            self.input.setPlainText(text)
            self.input.setFocus()

    def _choose(self):
        picked = QFileDialog.getExistingDirectory(self, "Choose the folder to organize")
        if picked:
            self.c.select_root(Path(picked))

    def _send(self):
        if self.c.send(self.input.toPlainText()):
            self.input.clear()

    def _close_protected_folders(self):
        self.c.protection_settings = None
        if self.protected_dialog is not None:
            self.protected_dialog.deleteLater()
            self.protected_dialog = None

    def _show_developer_details(self):
        try:
            if self.developer_details is None:
                self.developer_details = DeveloperDetails(self.c.services.diagnostics, self)
            self.developer_details.refresh(force=True)
            self.developer_details.show()
            self.developer_details.raise_()
        except Exception:
            pass

    def _panel(self, title, *, user=False, review=False):
        panel = QFrame()
        panel.setProperty("role", "review" if review else "user" if user else "message")
        panel.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(18, 12, 18, 12)
        layout.setSpacing(6)
        layout.addWidget(self._label(title, "heading"))
        if user:
            # Alignment alone shrinks a bubble to its editor's small size hint.
            # Give it an explicit share of the row and let wrapped text set height.
            panel.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
            layout.setContentsMargins(20, 16, 20, 16)
            row = QWidget()
            row_layout = QHBoxLayout(row)
            row_layout.setContentsMargins(0, 0, 0, 0)
            row_layout.addStretch(1)
            row_layout.addWidget(panel, 4)
            self.messages.addWidget(row)
        else:
            self.messages.addWidget(panel)
        return layout

    def _text(self, layout, text, *, user=False):
        if user:
            layout.addWidget(UserMessage(text))
            return
        # QPlainTextEdit never interprets model text or paths as HTML/links.
        widget = QPlainTextEdit()
        widget.setFont(self.font())
        widget.setReadOnly(True)
        widget.setPlainText(text)
        widget.setWordWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        widget.setFixedHeight(min(12, max(1, text.count("\n") + len(text) // 100 + 1)) * widget.fontMetrics().lineSpacing() + 12)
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
        layout = self._panel(f"MOVE REVIEW · {card.status}", review=True)
        status = ("Submitted for execution. See the application result for confirmed outcomes."
                  if card.status == "Submitted" else PROPOSAL_STATUS)
        layout.addWidget(self._label(status, "muted"))
        self._review_section(layout, "Explanation", card.explanation)
        if card.rejected:
            self._review_section(layout, "Reduced proposal - review remaining moves", rejection_summary(card.rejected))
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
        if self._chat_generation != c.chat_generation:
            self._chat_generation = c.chat_generation
            self.input.clear()
            self._review_anchor = None
            self._rendered_timeline_length = 0
        if self.session_log_dialog is not None and self.session_log_dialog.isVisible():
            self.session_log_dialog.refresh()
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
        self.folder.setText(f"Working in  {c.root.name}" if c.root else "Choose a folder to get started")
        self.folder.setToolTip(str(c.root) if c.root else "Only the folder you choose can be organized.")
        self.folder.setAccessibleName(f"Selected folder: {c.root}" if c.root else "No folder selected")
        self.choose.setText("Choose folder" if c.root is None else "Change folder")
        folder_kind = "primary" if c.root is None else "quiet"
        if self.choose.property("kind") != folder_kind:
            self.choose.setProperty("kind", folder_kind)
            self.choose.style().unpolish(self.choose)
            self.choose.style().polish(self.choose)
            self.choose.update()
        status_text = {
            "no_folder": "", "ready": "Ready when you are.", "thinking": "",
            "reviewable": "Your suggestions are ready. Review them before anything moves.",
            "confirming": "Confirm only the moves you want to make.",
            "applying": "Applying your confirmed moves...", "finished": "Your results are below.",
            "blocked": "Something needs your attention. See the message below.",
            "clarification": "Let's work out the details.",
        }.get(c.state, "")
        self.status.setText("Finishing up before closing..." if c.closing else status_text)
        self.status.setVisible(bool(self.status.text()))
        welcoming = len(c.timeline) == 1 and not c.cards and not c.busy and c.state in ("no_folder", "ready")
        self.stage.setCurrentWidget(self.welcome_scroll if welcoming else self.scroll)
        self.welcome.hint.setText(
            FOLDER_CONTEXT_HINT if c.root else "Choose a folder to get started.\n" + FOLDER_CONTEXT_HINT)
        frozen = c.state == "applying" or c.closing
        self.settings_button.setEnabled(not c.closing)
        self.protection_action.setEnabled(not frozen and not c.busy)
        self.model_action.setEnabled(not frozen and not c.busy)
        if c.protection_settings is not None and self.protected_dialog is None:
            self.protected_dialog = ProtectedFolders(
                c.protection_settings, c.update_protected_folders, self)
            self.protected_dialog.finished.connect(self._close_protected_folders)
            self.protected_dialog.show()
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
        self.stop.setVisible(c.busy)
        self.recovery_button.setVisible(c.recovery_review is not None)
        self.recovery_button.setEnabled(not c.busy and not c.closing)
        self._review_checks = {}
        while self.messages.count():
            widget = self.messages.takeAt(0).widget()
            widget.setEnabled(False)
            widget.hide()
            widget.deleteLater()
        for index, (kind, value) in enumerate(c.timeline):
            if kind == "message":
                if index == 0 and len(c.timeline) > 1:
                    continue  # The welcome screen already explained how to begin.
                role, text = value
                label = role.replace("Local model", "Assistant")
                self._text(self._panel(label, user=role == "You"), text, user=role == "You")
            else:
                self._card(value)
        if c.confirmation:
            plan = c.confirmation
            layout = self._panel("CONFIRM MOVES · Exact selected plan", review=True)
            self._text(layout, plan_summary(plan))
            if c.cards[-1].rejected:
                self._text(layout, rejection_summary(c.cards[-1].rejected))
            self._actions(layout, "Confirm moves", lambda: c.confirm_moves(plan.plan_id), c.cancel_confirmation)
        if c.recovery_confirmation:
            review = c.recovery_confirmation
            layout = self._panel("RECOVERY · Separate acknowledgement", review=True)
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

    def showEvent(self, event):
        super().showEvent(event)
        apply_title_bar(self)

    def changeEvent(self, event):
        super().changeEvent(event)
        if (event.type() in (QEvent.Type.ActivationChange, QEvent.Type.PaletteChange,
                             QEvent.Type.ApplicationPaletteChange)
                and self.windowHandle() is not None):
            apply_title_bar(self)
            if hasattr(self, "header"):
                self.header.setProperty("inactive", not self.isActiveWindow())
                self.header.style().unpolish(self.header)
                self.header.style().polish(self.header)

    def closeEvent(self, event):
        if self.session_log_dialog is not None:
            self.session_log_dialog.clear_view()
            self.session_log_dialog.close()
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
