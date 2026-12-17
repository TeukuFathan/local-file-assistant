"""Qt Widgets view; the conversation controller owns all workflow decisions."""

from pathlib import Path

from PySide6.QtCore import QEvent, QSize, QTimer, Qt, Signal
from PySide6.QtGui import QTextOption
from PySide6.QtWidgets import (
    QCheckBox, QFileDialog, QFrame, QHBoxLayout, QLabel, QMenu, QStackedWidget,
    QPlainTextEdit, QProgressBar, QPushButton, QScrollArea, QSizePolicy, QVBoxLayout, QWidget,
)

from .icons import icon as review_icon
from .formatting import PROPOSAL_STATUS, proposal_intro, plan_summary, recovery_summary, rejection_summary
from .chat_widgets import FOLDER_CONTEXT_HINT, FileSelection, ModelSettings, UserMessage, Welcome
from .developer_details import DeveloperDetails
from .protected_folders import ProtectedFolders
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
        self.choose.setToolTip("Select the folder to organize. Switching folders deletes the previous chat and starts a new one.")
        self.reset_chat_button = self._button("Reset chat", self.c.reset_chat)
        self.reset_chat_button.setToolTip("Delete this conversation and pending proposal. Keep the selected folder and model.")
        context_row.addWidget(self.reset_chat_button)
        context_row.addWidget(self.choose)
        column.addWidget(context)
        self.status = self._label("", "muted")
        column.addWidget(self.status)
        self.recovery_button = self._button("Review recovery evidence", self.c.open_recovery_confirmation)
        column.addWidget(self.recovery_button)

        self.stage = QStackedWidget()
        self.welcome = Welcome(self._fill_draft, self.c.start_filename_tidy)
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
        # Reserve the narrow existing scrollbar gutter so disclosure changes
        # cannot change card width or trigger filename rewrapping.
        self.scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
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
        self.input.setPlaceholderText("How would you like to organize this folder?")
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
        self._folder_anchor = None
        self._folder_layout_signature = None
        self._folder_stable_passes = 0
        self._review_checks = {}
        self._scroll_to_newest = True
        self._newest_layout_signature = None
        self._newest_stable_passes = 0
        self._rendered_timeline_length = 0
        self._review_expansion = {}
        self._review_sources = {}
        self._review_destinations = {}
        self._review_existing = {}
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
            self._update_review_debug()
            self.developer_details.refresh(force=True)
            self.developer_details.show()
            self.developer_details.raise_()
        except Exception:
            pass

    def _update_review_debug(self):
        if self.developer_details is not None:
            text = "Application review states (current session; separate from the selected capture):\n"
            text += "\n".join(f"{card.status} | Plan: {card.plan.plan_id} | Scan: {card.plan.scan_id}"
                              for card in self.c.cards) or "No review cards."
            self.developer_details.review_states.setText(text)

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

    def _why_changes(self, layout, explanation, explanation_key):
        """One collapsed plain-text rationale, shared by actionable and empty proposals."""
        header = self._button("Why these changes?", lambda: None)
        header.setObjectName("proposalExplanation")
        header.setProperty("kind", "disclosure")
        header.setCheckable(True)
        header.setChecked(self._review_expansion.get(explanation_key, False))
        body = self._label(explanation, "proposalText")
        body.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(header)
        layout.addWidget(body)
        body.setVisible(header.isChecked())
        def explain_toggle(expanded):
            self._review_expansion[explanation_key] = expanded
            body.setVisible(expanded)
            header.setIcon(review_icon("chevron-down" if expanded else "chevron-right"))
            header.setIconSize(QSize(22, 22))
            header.setText("Why these changes?")
        header.toggled.connect(explain_toggle)
        explain_toggle(header.isChecked())

    def _card(self, card):
        c = self.c
        # One conversational surface avoids repeating the model rationale in
        # a separate assistant message immediately above the same proposal.
        layout = self._panel("Assistant", review=True)
        self._text(layout, proposal_intro(card.plan))
        layout.addWidget(self._label("Suggested organization", "heading"))
        status = {"Current": "No changes applied yet",
                  "Updating selection": "Checking your selection...",
                  "Draft": "Previous draft - a fresh review is required before applying.",
                  "Superseded": "This suggestion is no longer active.",
                  "Submitted": "See the application result below for the outcome."}.get(card.status, "")
        layout.addWidget(self._label(status, "muted"))
        explanation = card.explanation.partition(
            "Proposal explanation (model suggestion; filenames only):\n")[2] or card.explanation
        self._why_changes(layout, explanation, (id(card), "explanation"))
        if card.rejected:
            self._review_section(layout, "Reduced proposal - review remaining moves", rejection_summary(card.rejected))
        active = (card.status == "Current" and c.plan is card.plan and not c.busy
                  and not c.closing and c.state in ("reviewable", "confirming"))
        # Use canonical validated destinations where available, including case.
        paths = {op.request.source: op.request.destination for op in card.plan.operations if op.request.action == "move"}
        retained_paths = self._review_destinations.setdefault(id(card), {})
        retained_paths.update(paths)
        paths = retained_paths
        source_names = {file.file_id: file.filename for file in c.snapshot.files} if c.snapshot and card.status in ("Current", "Updating selection", "Draft") else {}
        if source_names:
            self._review_sources[id(card)] = source_names
        source_names = self._review_sources.get(id(card), source_names)
        groups = {}
        for move in card.proposal["moves"]:
            identifier = move["file_id"]
            source = source_names.get(identifier)
            if source is None:
                continue
            destination = paths.get(source, f"{move['destination_folder']}/{source}")
            folder = destination.rsplit("/", 1)[0]
            key = folder.casefold()
            groups.setdefault(key, (folder, []))[1].append((identifier, source, destination))
        selected = set(card.selected)
        selected_groups = sum(any(identifier in selected for identifier, _, _ in rows) for _, rows in groups.values())
        count = len(selected)
        summary = f"{count} file{'s' if count != 1 else ''} selected \u00b7 {selected_groups} destination folder{'s' if selected_groups != 1 else ''}"
        layout.addWidget(self._label(summary, "heading"))
        if card.selection_dirty:
            layout.addWidget(self._label("Selection changed. Review and apply to validate before confirmation.", "muted"))
        existing = {item.relative_path.casefold() for op in card.plan.operations
                    for item in op.observations if item.present and item.kind == "directory"}
        retained_existing = self._review_existing.setdefault(id(card), set())
        retained_existing.update(existing)
        existing = retained_existing
        for key, (folder, rows) in groups.items():
            group = QFrame()
            group.setProperty("role", "destinationGroup")
            group.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            group_layout = QVBoxLayout(group)
            group_layout.setContentsMargins(1, 1, 1, 1)
            group_layout.setSpacing(0)
            group_header = QFrame(group)
            group_header.setProperty("role", "folderHeader")
            top = QHBoxLayout(group_header)
            top.setContentsMargins(12, 9, 10, 9)
            top.setSpacing(10)
            parent = QCheckBox()
            parent.setProperty("groupSelection", True)
            parent.setAccessibleName(f"Select folder group {folder}")
            parent.setTristate(True)
            chosen = sum(identifier in selected for identifier, _, _ in rows)
            parent.setCheckState(Qt.CheckState.Checked if chosen == len(rows) else
                                 Qt.CheckState.PartiallyChecked if chosen else Qt.CheckState.Unchecked)
            parent.setEnabled(active)
            icon = QLabel()
            icon.setTextFormat(Qt.TextFormat.PlainText)
            icon.setProperty("folderIcon", True)
            icon.setFixedSize(22, 22)
            top.addWidget(icon)
            path_label = self._label(folder, "destinationPath")
            path_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            folder_info = QVBoxLayout()
            folder_info.setSpacing(2)
            folder_info.addWidget(path_label)
            group_status = self._label(f"{chosen}/{len(rows)} selected \u00b7 " + ("Existing" if key in existing else "New"), "muted")
            group_status.setWordWrap(False)
            folder_info.addWidget(group_status)
            top.addLayout(folder_info, 1)
            ids = tuple(identifier for identifier, _, _ in rows)
            bulk = self._button("Exclude all" if chosen == len(rows) else "Include all", lambda: None)
            bulk.setProperty("kind", "groupAction")
            bulk.setAccessibleName(f"{'Exclude' if chosen == len(rows) else 'Include'} all files in {folder}")
            bulk.setEnabled(active)
            bulk.clicked.connect(lambda checked=False, ids=ids, revision=c.revision,
                plan_id=card.plan.plan_id, card=card, bulk=bulk, key=key:
                self._select_review_group(card, plan_id, revision, ids, bulk, key))
            top.addWidget(bulk)
            top.addWidget(parent)
            use_bulk = getattr(self, "_group_focus", None) == (id(card), key, True)
            self._review_checks[id(card), "group:" + key] = bulk if use_bulk else parent
            expansion_key = (id(card), key)
            toggle = self._button("", lambda: None)
            toggle.setProperty("folderHeader", True)
            toggle.setObjectName("folderToggle")
            toggle.setFixedSize(32, 32)
            toggle.setIconSize(QSize(22, 22))
            toggle.setProperty("kind", "disclosure")
            toggle.setCheckable(True)
            toggle.setChecked(self._review_expansion.get(expansion_key, False))
            toggle.setAccessibleName(f"Expand or collapse folder {folder}")
            top.addWidget(toggle)
            self._review_checks[id(card), "folder:" + key] = toggle
            group_layout.addWidget(group_header)
            contents = QWidget(group)
            files_layout = QVBoxLayout(contents)
            files_layout.setContentsMargins(4, 4, 4, 4)
            files_layout.setSpacing(0)
            for identifier, source, destination in rows:
                check = FileSelection(source, identifier in selected)
                check.setAccessibleName(f"Select move {source} to {destination}")
                check.setChecked(identifier in selected)
                check.setEnabled(active)
                self._review_checks[id(card), identifier] = check
                files_layout.addWidget(check)
                check.toggled.connect(lambda checked, identifier=identifier, revision=c.revision,
                    plan_id=card.plan.plan_id, card=card, check=check:
                    self._select_review_item(card, plan_id, revision, identifier, checked, check))
            def expand(expanded, contents=contents, toggle=toggle, key=expansion_key, folder_icon=icon, *, anchor=True):
                if anchor:
                    # Snapshot the clicked header before changing only its own
                    # body. No controller notification or conversation render.
                    self._scroll_timer.stop()
                    self._scroll_to_newest = False
                    self._review_anchor = None
                    target_y = (self._folder_anchor[1] if self._folder_anchor is not None
                                and self._folder_anchor[0] is toggle else
                                toggle.mapTo(self.scroll.viewport(), toggle.rect().center()).y())
                    self._folder_anchor = (toggle, target_y)
                    self._folder_layout_signature = None
                    self._folder_stable_passes = 0
                self._review_expansion[key] = expanded
                contents.setVisible(expanded)
                toggle.setIcon(review_icon("chevron-down" if expanded else "chevron-right"))
                folder_icon.setPixmap(review_icon("folder-open" if expanded else "folder").pixmap(22, 22))
                if anchor:
                    self._schedule_scroll()
            toggle.toggled.connect(expand)
            expand(toggle.isChecked(), anchor=False)
            group_layout.addWidget(contents)
            ids = tuple(identifier for identifier, _, _ in rows)
            parent.clicked.connect(lambda checked, ids=ids, revision=c.revision,
                plan_id=card.plan.plan_id, card=card, parent=parent, key=key:
                self._select_review_group(card, plan_id, revision, ids, parent, key))
            layout.addWidget(group)
        button = self._button("Review and apply", lambda plan_id=card.plan.plan_id, revision=c.revision:
                              c.open_confirmation(plan_id) if c.revision == revision else False, "primary")
        button.setEnabled(active and bool(card.selected) and c.state == "reviewable")
        layout.addWidget(button, alignment=Qt.AlignmentFlag.AlignRight)

    def _select_review_item(self, card, plan_id, revision, identifier, checked, check):
        if self.c.revision != revision or self.c.plan is not card.plan:
            return
        self._review_anchor = (id(card), identifier,
                               check.mapTo(self.scroll.viewport(), check.rect().center()).y(), check.hasFocus())
        selected = set(card.selected)
        selected.add(identifier) if checked else selected.discard(identifier)
        self.c.select_moves(plan_id, tuple(move["file_id"] for move in card.proposal["moves"] if move["file_id"] in selected))

    def _select_review_group(self, card, plan_id, revision, identifiers, parent, key):
        if self.c.revision != revision or self.c.plan is not card.plan:
            return
        self._group_focus = (id(card), key, parent.property("kind") == "groupAction")
        self._review_anchor = (id(card), "group:" + key,
                               parent.mapTo(self.scroll.viewport(), parent.rect().center()).y(), parent.hasFocus())
        selected = set(card.selected)
        # Partial -> all; all -> none, independent of Qt's three-state cycle.
        if all(identifier in selected for identifier in identifiers):
            selected.difference_update(identifiers)
        else:
            selected.update(identifiers)
        self.c.select_moves(plan_id, tuple(move["file_id"] for move in card.proposal["moves"] if move["file_id"] in selected))

    def _actions(self, layout, title, confirm, cancel):
        actions = QHBoxLayout()
        actions.addStretch()
        actions.addWidget(self._button("Cancel", cancel))
        button = self._button(title, confirm, "primary")
        actions.addWidget(button)
        layout.addLayout(actions)

    def render(self):
        # A new controller result supersedes any pending local disclosure layout.
        self._folder_anchor = None
        c = self.c
        if self._chat_generation != c.chat_generation:
            self._chat_generation = c.chat_generation
            self.input.clear()
            if self.developer_details is not None:
                self.developer_details.refresh(force=True)
            self._review_expansion.clear()
            self._review_sources.clear()
            self._review_destinations.clear()
            self._review_existing.clear()
            self._review_anchor = None
            self._rendered_timeline_length = 0
        # A subset edit changes the plan inside its existing timeline card.
        # Replies and newly opened confirmation instead reveal the newest content.
        self._scroll_to_newest = (
            len(c.timeline) != self._rendered_timeline_length
            or c.confirmation is not None and c.confirmation is not self._rendered_confirmation
            or c.recovery_confirmation is not None and c.recovery_confirmation is not self._rendered_recovery_confirmation
        )
        if self._scroll_to_newest:
            self._review_anchor = None
            self._newest_layout_signature = None
            self._newest_stable_passes = 0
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
        self.welcome.tidy_button.setEnabled(c.root is not None and c.state == "ready" and not c.recovery_blocked
                                            and not c.closing and not c.busy)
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
        self.reset_chat_button.setEnabled(not frozen)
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
        self._update_review_debug()
        self._review_checks = {}
        while self.messages.count():
            widget = self.messages.takeAt(0).widget()
            widget.setEnabled(False)
            widget.hide()
            widget.deleteLater()
        hidden_noop_feedback = set()
        for index, (kind, value) in enumerate(c.timeline):
            if index in hidden_noop_feedback:
                continue
            if kind == "message":
                if index == 0 and len(c.timeline) > 1:
                    continue  # The welcome screen already explained how to begin.
                role, text = value
                if (role.startswith("Local model") and index + 1 < len(c.timeline)
                        and c.timeline[index + 1][0] == "message"):
                    next_role, feedback = c.timeline[index + 1][1]
                    if next_role == "Application" and feedback.startswith(PROPOSAL_STATUS):
                        # Empty/all-rejected proposals retain their existing ready
                        # state and no plan; only their duplicated presentation changes.
                        layout = self._panel("Assistant", review=True)
                        self._text(layout, "I don't have any moves to suggest. You can refine your request.")
                        layout.addWidget(self._label("Suggested organization", "heading"))
                        layout.addWidget(self._label("No changes applied yet", "muted"))
                        self._why_changes(layout, text, ("empty", index, c.chat_generation))
                        useful_feedback = feedback.split("\nUnchanged files:", 1)[0]
                        useful_feedback = useful_feedback.removeprefix(PROPOSAL_STATUS).strip()
                        self._review_section(layout, "Files stay where they are", useful_feedback)
                        hidden_noop_feedback.add(index + 1)
                        continue
                if (role.startswith("Local model") and index + 1 < len(c.timeline)
                        and c.timeline[index + 1][0] == "card"):
                    continue  # The following card contains the concise Assistant summary.
                label = "Assistant" if role.startswith("Local model") else role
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
        if self._folder_anchor is not None:
            header, target_y = self._folder_anchor
            current_y = header.mapTo(self.scroll.viewport(), header.rect().center()).y()
            scrollbar.setValue(scrollbar.value() + current_y - target_y)
            # Qt can first lay out a collapsed group at the old body height,
            # then resize the scroll area's body on a later LayoutRequest.
            # Keep the anchor through those passes instead of correcting once
            # against transient geometry and then dropping it.
            signature = (self.body.height(), scrollbar.maximum(),
                         header.mapTo(self.body, header.rect().center()).y())
            if signature == self._folder_layout_signature:
                self._folder_stable_passes += 1
            else:
                self._folder_layout_signature = signature
                self._folder_stable_passes = 0
            if self._folder_stable_passes >= 2:
                self._folder_anchor = None
            else:
                self._schedule_scroll()
            return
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
            # New replies also need Qt's final body size before this one-shot
            # action is consumed, or confirmation can remain below the viewport.
            signature = (self.body.height(), scrollbar.maximum())
            if signature == self._newest_layout_signature:
                self._newest_stable_passes += 1
            else:
                self._newest_layout_signature = signature
                self._newest_stable_passes = 0
            if self._newest_stable_passes >= 2:
                self._scroll_to_newest = False
            else:
                self._schedule_scroll()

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
