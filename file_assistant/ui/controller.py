"""Public controller facade, UI-session state and background-task lifecycle.

Workflows live in controllers/: conversation, review, context and state.
Only the synchronized activity tracker is worker-updated; other state stays on the UI thread.
"""

import threading

from .controllers import context, conversation, review
# Preserve existing module-level import paths for records and the intent helper.
from .controllers.conversation import _request_intent
from .controllers.state import DEFAULT_MODEL, LastOrganization, ProcessingActivity, ReviewCard
from .formatting import proposal_explanation, request_feedback
from ..scanning import IncompleteScanError
from .session_log import SessionChatLog


class ConversationController:
    """Revision-bound session and approval lifecycle, independent of GUI widgets."""

    def __init__(self, services, worker):
        self.services, self.worker = services, worker
        self.state = "no_folder"
        self.root = None
        self._chat_root = None
        self.chat_generation = 0
        self.session_log = SessionChatLog()
        self.model = DEFAULT_MODEL
        self.model_status = "Not checked; verified locally when you send"
        self.snapshot = None
        self.protection_settings = None
        self.history = []
        self.filename_tidy = False
        self.draft = ""
        self.messages = [("Application", "Choose a folder, then tell me how you'd like it organized. "
                          "I use filenames and your description, never file contents. "
                          "Nothing moves until you review and confirm.")]
        self.cards = []
        self.timeline = [("message", self.messages[0])]
        self.plan = None
        self.proposal = None
        self.confirmation = None
        self.recovery_review = None
        self.recovery_confirmation = None
        self.recovery_blocked = False
        self.report = None
        self.result_plan = None
        self.last_organization = None
        self.busy = False
        self._processing = ProcessingActivity()
        self.closing = self.closed = False
        self.cancel_event = threading.Event()
        self.revision = 0
        self._pending = None
        self.on_change = lambda: None

    def _clear_chat(self):
        """Delete session conversation/review text without touching recovery records."""
        self.messages = [self.messages[0]]
        self.timeline = [("message", self.messages[0])]
        self.cards = []
        self.history = []
        self.snapshot = self.plan = self.proposal = self.confirmation = None
        self.report = self.result_plan = self.last_organization = None
        self.draft = ""
        self.session_log.clear()
        try:
            if self.services.diagnostics is not None:
                self.services.diagnostics.clear()
        except Exception:
            pass  # Diagnostics must not prevent chat reset or retire approval.
        self.chat_generation += 1

    def reset_chat(self):
        """Start fresh in the current folder; stale workers cannot restore old chat."""
        if self.closing or self.state == "applying":
            return False
        self.cancel_event.set()
        self._pending = None
        self._invalidate(clear_scan=True)
        self._clear_chat()
        self.state = "blocked" if self.recovery_blocked else ("ready" if self.root else "no_folder")
        self._changed()
        return True

    def _switch_chat_folder(self, root):
        """Called only after validating selection, on the UI thread."""
        if self._chat_root is not None and self._chat_root != root:
            self._clear_chat()
        self._chat_root = root

    def _message(self, role, text):
        pair = (role, str(text))
        self.messages.append(pair)
        self.timeline.append(("message", pair))

    def _changed(self):
        self.on_change()

    def is_processing(self):
        """True only while a dispatched work callable is actually running."""
        return self._processing.snapshot()[0]

    def processing_status(self):
        """Return the current app-owned stage, or empty text when no work runs."""
        return self._processing.snapshot()[1]

    def _set_processing_stage(self, stage):
        try:
            self._processing.set_stage(stage)
        except Exception:
            pass  # Status reporting cannot change work or validation outcomes.

    def _invalidate(self, *, clear_scan=False):
        self.revision += 1
        for card in self.cards:
            if card.status in ("Current", "Updating selection", "Draft"):
                card.status = "Superseded"
        self.plan = self.proposal = self.confirmation = None
        self.recovery_confirmation = None
        if clear_scan:
            self.filename_tidy = False
            self.snapshot = None
            self.history = []

    def _start(self, work, accept, *, deferred=False, failure=None):
        token = self.revision
        if self.busy:
            if deferred:
                self._pending = (work, accept, token, failure)
                self._changed()
                return True
            return False
        self.busy = True
        self.cancel_event = threading.Event()

        def done(value, error):
            self.busy = False
            if token == self.revision and (not self.closing or self.state == "applying"):
                if error is not None:
                    if failure is not None:
                        failure(error)
                    else:
                        self.state = "blocked"
                        text = request_feedback(error) if isinstance(error, IncompleteScanError) else f"Blocked: {error}"
                        self._message("Application", text)
                else:
                    accept(value)
            if self.closing:
                self._pending = None
                self.closed = True
            elif self._pending is not None:
                pending_work, pending_accept, pending_token, pending_failure = self._pending
                self._pending = None
                if pending_token == self.revision:
                    self._start(pending_work, pending_accept, failure=pending_failure)
            self._changed()

        activity = self._processing

        def tracked_work():
            activity.start()
            try:
                return work()
            finally:
                activity.finish()

        self.worker.submit(tracked_work, done)
        self._changed()
        return True

    def open_protected_folders(self):
        return context.open_protected_folders(self)

    def update_protected_folders(self, folders):
        return context.update_protected_folders(self, folders)

    def select_root(self, root):
        return context.select_root(self, root)

    def _accept_recovery(self, review):
        return context._accept_recovery(self, review)

    def select_model(self, model):
        return context.select_model(self, model)

    def rescan(self):
        return context.rescan(self)

    def send(self, request):
        return conversation.send(self, request)

    def start_filename_tidy(self):
        if self.state != "ready" or self.root is None or self.history or self.proposal is not None:
            return False
        return conversation.send(self, conversation.FOLDER_IDEAS_REQUEST, folder_ideas=True)

    def _review(self, plan, proposal, selected, *, card=None, rejected=()):
        self.plan, self.proposal = plan, proposal
        rationale = self.history[-1]["reply"]["message"] if self.history else "No model explanation available."
        explanation = proposal_explanation(plan, self.snapshot, rationale)
        if card is None:
            card = ReviewCard(plan, proposal, tuple(selected), explanation=explanation, rejected=tuple(rejected))
            self.cards.append(card)
            self.timeline.append(("card", card))
        else:
            card.plan, card.proposal, card.selected = plan, proposal, tuple(selected)
            card.status, card.explanation = "Current", explanation
            card.selection_dirty = False
        self.state = "reviewable"

    def explain_last_result(self):
        """Read local display text only. Never dispatch a worker or revive a plan."""
        return conversation.explain_last_result(self)

    def select_moves(self, plan_id, selected):
        return review.select_moves(self, plan_id, selected)

    def open_confirmation(self, plan_id):
        return review.open_confirmation(self, plan_id)

    def cancel_confirmation(self):
        return review.cancel_confirmation(self)

    def confirm_moves(self, plan_id):
        return review.confirm_moves(self, plan_id)

    def open_recovery_confirmation(self):
        return context.open_recovery_confirmation(self)

    def cancel_recovery_confirmation(self):
        return context.cancel_recovery_confirmation(self)

    def confirm_recovery(self, review=None):
        return context.confirm_recovery(self, review)

    def cancel(self):
        if self.busy:
            self.cancel_event.set()
            if self.state != "applying":
                self._invalidate()
                self._pending = None
                self.state = "blocked" if self.recovery_blocked else ("ready" if self.root else "no_folder")
                self._message("Application", "Cancelled. Waiting for the occupied worker; late replies will be discarded.")
            else:
                self._message("Application", "Stop requested. Waiting for the current operation and actual outcome.")
            self._changed()

    def close(self):
        self.session_log.clear()
        self.closing = True
        self._pending = None
        if self.busy:
            self.cancel()
        else:
            self.closed = True
        self._changed()
