"""Organization requests and read-only explanation routing; no execution authority."""

import copy
import json
import re
import threading
from typing import TYPE_CHECKING

from ... import ollama_client
from ...diagnostics import emit, report_error
from ..formatting import PROPOSAL_STATUS, attribute_destination_conflict, proposal_explanation, rejection_summary, request_feedback, scan_notice

if TYPE_CHECKING:
    from ..controller import ConversationController


FOLDER_IDEAS_REQUEST = "Suggest folders for these filenames and ask how I want them grouped."


def _observe_processing(controller, diagnostic):
    """Forward existing diagnostics while observing only app-owned event/path pairs."""
    if diagnostic is None:
        return None  # Preserve disabled capture and its HTTP body-read behavior.

    def observe(event, **fields):
        try:
            stage = {
                ("request", "/api/show"): "model_check",
                ("sent", "/api/chat"): "model_wait",
                ("response", "/api/chat"): "response_check",
            }.get((event, fields.get("path")))
            if stage is not None:
                controller._set_processing_stage(stage)
        except Exception:
            pass
        emit(diagnostic, event, **fields)

    return observe


def _request_intent(request, *, after_execution):
    """Conservative phrase/grammar routing; unknown result follow-ups ask first.

    This is not a general language classifier. An explicit explanation control
    also exists; mixed questions/directives never dispatch organization work.
    """
    try:
        ollama_client._conversation_text(request, ollama_client.MAX_USER_MESSAGE_CHARS)
    except ollama_client.ProposalError:
        return "organize"  # Normal input validation supplies the error.
    text = " ".join(request.casefold().split())
    verbs = r"(?:organize|organise|reorganize|reorganise|sort|group|move|put|place|keep|leave|use)\b"
    polite = r"(?:please\s+)?(?:(?:can|could|would) you\s+|i want you to\s+|i'd like you to\s+)?"
    explain = any(re.match(pattern, text) for pattern in (
        r"(?:please\s+)?(?:explain|describe|summari[sz]e)\b",
        r"why\b.*\b(?:together|group\w*|put|mov\w*|folders?|organiz\w*)\b",
        r"(?:how|where)\s+(?:did|were|was|have|has)\b.*\b(?:group\w*|mov\w*|put|go|files?)\b",
        r"(?:which|what)\s+(?:files?|folders?|operations?)\b",
        r"what\s+(?:happened|changed)\b",
    ))
    mixed = explain and re.search(r"(?:[.!?;]\s*|\band\s+|,\s*then\s+)" + polite + verbs, text)
    prospective = re.match(r"(?:which|what)\s+(?:files?|folders?|operations?)\s+(?:should|would|could|can|will)\b", text)
    if mixed or prospective:
        return "clarify"
    if explain:
        return "explain"
    if re.match(polite + verbs, text):
        return "organize"
    return "clarify" if after_execution else "organize"


def send(controller: "ConversationController", request, *, folder_ideas=False):
    if controller.busy or controller.closing or controller.state == "applying":
        return False
    controller.draft = request
    intent = _request_intent(request, after_execution=controller.last_organization is not None)
    if intent == "explain":
        controller._message("You", request)
        controller.draft = ""
        return controller.explain_last_result()
    if controller.recovery_blocked:
        return False
    if intent == "clarify":
        controller._invalidate()
        controller._message("You", request)
        controller._message(
            "Application", "Would you like me to explain the last result or organize files? "
            "Please ask for an explanation or state a new organization request explicitly.",
        )
        controller.state = "clarification"
        controller.draft = ""
        controller._changed()
        return True
    if controller.root is None:
        controller._message("Application", "Choose a folder first. Your unsent request stays here.")
        controller._changed()
        return False
    # Preserve only inert draft data; retire the plan and its confirmation now.
    previous_card = controller.cards[-1] if controller.cards and controller.cards[-1].status in ("Current", "Draft") else None
    baseline = copy.deepcopy(controller.proposal)
    if previous_card is not None:
        baseline = {"moves": [copy.deepcopy(move) for move in previous_card.proposal["moves"]
                              if move["file_id"] in previous_card.selected]}
    controller._invalidate()
    controller.proposal = baseline
    if previous_card is not None:
        previous_card.status = "Draft"
    try:
        if not controller.model:
            raise ValueError("Select the exact name of an installed local Ollama model first.")
        if (not isinstance(request, str) or not request.strip()
                or len(request) > ollama_client.MAX_USER_MESSAGE_CHARS
                or any(ord(c) < 32 and c not in "\n\r\t" for c in request)):
            raise ValueError("Use a nonempty request of at most 2,000 characters.")
        if len(controller.history) >= ollama_client.MAX_CONVERSATION_EXCHANGES:
            raise ValueError("Conversation is full. Rescan and restate all current preferences.")
        context = {"request": request, "history": controller.history}
        if baseline is not None:
            context["current_proposal"] = baseline
        if len(json.dumps(context, ensure_ascii=True).encode("utf-8")) > ollama_client.MAX_CONTEXT_BYTES:
            raise ValueError("Conversation byte budget is full. Rescan and restate all current preferences.")
    except (ValueError, UnicodeError) as exc:
        controller.state = "blocked"
        controller._message("Application", str(exc))
        controller._changed()
        return False
    root, snapshot, model, revision = (
        controller.root, controller.snapshot, controller.model, controller.revision,
    )
    history = tuple(copy.deepcopy(controller.history))
    guided = controller.filename_tidy
    event = threading.Event()
    controller.state = "thinking"
    controller.model_status = "Scanning / asking local model"
    controller._message("You", request)
    controller.draft = ""

    def work():
        if event.is_set():
            return None  # A reset before dispatch must not recreate diagnostic text.
        diagnostic = _observe_processing(
            controller, controller.services.begin_diagnostic(request, model, revision=revision),
        )
        try:
            controller._set_processing_stage("recovery")
            recovery_review = controller.services.inspect(root)
            if recovery_review[0] or recovery_review[1]:
                return None, None, None, None, False, recovery_review
            if event.is_set():
                return None
            controller._set_processing_stage("scan")
            current = controller.services.scan(root)
            controller._set_processing_stage("scan_check")
            manifest = current.manifest()
            controller.services.validate_snapshot_policy(current)
            if snapshot is not None and snapshot.policy != current.policy:
                raise ValueError("Protection settings changed; choose the folder again for a fresh conversation.")
            changed = snapshot is not None and (
                snapshot.root != current.root or snapshot.observations != current.observations
                or snapshot.manifest() != manifest)
            request_history = () if changed else history
            # Captured BEFORE inference. Repeating IDs cannot bind a late response
            # to a newer scan. Completion additionally checks the UI revision.
            scan_id = current.scan_id
            emit(diagnostic, "binding", scan_id=scan_id)
            if event.is_set():
                return None
            if not manifest["files"]:
                return current, None, None, None, changed, recovery_review
            current_proposal = None if changed else baseline
            if current_proposal is not None:
                # Bind the selected draft to the fresh scan before sending it.
                # This temporary plan grants no approval and is never executed.
                controller._set_processing_stage("plan")
                controller.services.plan(root, current, current_proposal, proposal_scan_id=scan_id)
            controller._set_processing_stage("model")
            ask_folders = folder_ideas or (guided and changed)
            prompt_mode = "filename_tidy" if guided else "standard"
            model_request = request
            if ask_folders:
                prompt_mode = "folder_ideas"
                model_request = FOLDER_IDEAS_REQUEST
            reply = controller.services.converse(
                manifest, model_request, model=model,
                history=request_history, diagnostic=diagnostic, current_proposal=current_proposal,
                prompt_mode=prompt_mode,
            )
            # The real service validates this envelope. Also fail closed for an
            # accidentally malformed service adapter, without interpreting prose.
            controller._set_processing_stage("validate")
            if (type(reply) is not dict or set(reply) != {"kind", "message", "moves"}
                    or reply["kind"] not in ("clarification", "proposal")
                    or not isinstance(reply["message"], str) or not reply["message"].strip()
                    or len(reply["message"]) > ollama_client.MAX_ASSISTANT_MESSAGE_CHARS):
                raise ValueError("Invalid conversation reply.")
            if reply["kind"] == "clarification" and (type(reply["moves"]) is not list or reply["moves"]):
                raise ValueError("Clarifications cannot contain moves.")
            if ask_folders and reply["kind"] != "clarification":
                raise ValueError("The opening folder question cannot propose moves.")
            moves = ollama_client.parse_candidate_proposal(json.dumps({"moves": reply["moves"]}), manifest)
            complete_history = [*request_history, {"request": model_request, "reply": reply}]
            if (
                len(json.dumps({"history": complete_history}, ensure_ascii=True).encode("utf-8"))
                > ollama_client.MAX_CONTEXT_BYTES
            ):
                raise ValueError("Completed reply exceeds the conversation budget. Rescan and restate all preferences.")
            plan = assessment = None
            if reply["kind"] == "proposal" and not event.is_set():
                controller._set_processing_stage("plan")
                try:
                    assessment = controller.services.assess(root, current, moves, proposal_scan_id=scan_id)
                    # Even a successful assessment is only data. Revalidate the
                    # complete retained set in a fresh strict plan before review.
                    plan = controller.services.plan(root, current, assessment.proposal(), proposal_scan_id=scan_id)
                except Exception as exc:
                    attributed = attribute_destination_conflict(exc, current, moves)
                    if attributed is exc:
                        raise
                    raise attributed from exc
            return current, copy.deepcopy(reply), plan, assessment, changed, recovery_review
        except Exception as exc:
            report_error(diagnostic, exc)
            raise
        finally:
            emit(diagnostic, "finished")

    def accept(value):
        if value is None:
            return
        controller.snapshot, reply, plan, assessment, changed, recovery_review = value
        controller._accept_recovery(recovery_review)
        if controller.recovery_blocked:
            return
        if notice := scan_notice(controller.snapshot):
            controller._message("Application", notice)
        if changed:
            controller.proposal = None
            if previous_card is not None:
                previous_card.status = "Superseded"
            controller.history = []
            controller._message("Application", "The folder changed since the last request, so I started fresh AI context. "
                                "Please restate any earlier preferences you still want to keep.")
        if reply is None:
            controller.proposal = None
            if previous_card is not None:
                previous_card.status = "Superseded"
            controller.state = "ready"
            controller.model_status = "No model request needed"
            controller._message("Application", ollama_client.NO_FILES_MESSAGE)
            return
        controller.history.append({"request": FOLDER_IDEAS_REQUEST if guided and changed else request,
                                   "reply": reply})
        if folder_ideas:
            controller.filename_tidy = True
        controller.model_status = "Local Ollama replied"
        controller._message("Local model (unverified suggestion; not an execution report)", reply["message"])
        if reply["kind"] == "proposal":
            if previous_card is not None:
                previous_card.status = "Superseded"
            controller.proposal = assessment.proposal() if assessment is not None else None
        if plan is not None and plan.operations:
            controller._review(
                plan, assessment.proposal(),
                tuple(move.file_id for move in assessment.accepted), rejected=assessment.rejected,
            )
        else:
            controller.state = "clarification" if reply["kind"] == "clarification" else "ready"
            if reply["kind"] == "proposal":
                rejected = rejection_summary(assessment.rejected) if assessment is not None else ""
                title = "No valid moves remain. Nothing to apply." if rejected else "No moves proposed. Nothing to apply."
                controller._message("Application", PROPOSAL_STATUS + "\n" + title + "\n" + rejected + "\n" +
                                    proposal_explanation(plan, controller.snapshot, reply["message"]))

    def failure(error):
        controller.model_status = "Request failed / reply rejected"
        controller.state = "blocked"
        text = request_feedback(error)
        if baseline is not None:
            text += ("\nYour previous draft is kept for reference, with no active confirmation. "
                     "Send a follow-up to validate a fresh proposal before review and confirmation.")
        controller._message("Application", text)

    result = controller._start(work, accept, failure=failure)
    controller.cancel_event = event
    return result


def explain_last_result(controller: "ConversationController"):
    """Read local display text only. Never dispatch a worker or revive a plan."""
    if controller.busy or controller.closing or controller.state == "applying":
        return False
    context = controller.last_organization
    if context is None:
        text = "No previous organization result is available for this folder."
        if controller.plan is not None:
            text += "\nCurrent proposal (not executed):\n" + controller.cards[-1].explanation
    else:
        text = ("Application-confirmed outcome (executor report):\n" + context.outcome
                + "\n\nEarlier proposal explanation (suggestion only; filenames do not prove file contents):\n"
                + context.proposal)
    controller._message("Explanation of last organization", text)
    controller._changed()
    return True
