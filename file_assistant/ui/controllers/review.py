"""Selected-plan review, explicit confirmation and executor-result presentation."""

import copy
import threading
from typing import TYPE_CHECKING

from ..formatting import attribute_destination_conflict, format_report, request_feedback
from .state import LastOrganization

if TYPE_CHECKING:
    from ..controller import ConversationController


def select_moves(controller: "ConversationController", plan_id, selected):
    if (controller.busy or controller.closing or controller.plan is None or controller.plan.plan_id != plan_id
            or controller.state not in ("reviewable", "confirming")):
        return False
    card = controller.cards[-1]
    try:
        selected = tuple(selected)
    except TypeError:
        return False
    allowed = {move["file_id"] for move in card.proposal["moves"]}
    if (any(not isinstance(item, str) for item in selected)
            or len(set(selected)) != len(selected) or not set(selected) <= allowed):
        controller._invalidate()
        controller.state = "blocked"
        controller._message("Application", "Invalid move selection. Request a fresh proposal.")
        controller._changed()
        return False
    # Keep the last validated proposal as display evidence only. Checkbox edits
    # retire confirmation immediately but do not perform filesystem/model work.
    controller.revision += 1
    controller.confirmation = None
    card.selected = selected
    card.selection_dirty = True
    controller.state = "reviewable"
    controller._changed()
    return True


def open_confirmation(controller: "ConversationController", plan_id):
    if (controller.busy or controller.closing or controller.recovery_blocked or controller.state != "reviewable"
            or controller.plan is None or controller.plan.plan_id != plan_id or not controller.plan.operations):
        return False
    card = controller.cards[-1]
    if not card.selected:
        return False
    if not card.selection_dirty:
        controller.confirmation = controller.plan
        controller.state = "confirming"
        controller._changed()
        return True

    root, snapshot, proposal = controller.root, controller.snapshot, copy.deepcopy(controller.proposal)
    selected = card.selected
    scan_id = snapshot.scan_id
    controller._invalidate()
    card.status = "Updating selection"
    controller.state = "thinking"

    def work():
        controller._set_processing_stage("plan")
        return controller.services.plan(
            root, snapshot, proposal, proposal_scan_id=scan_id, selected_file_ids=selected,
        )

    def accept(plan):
        controller._review(plan, proposal, selected, card=card)
        # Show the exact newly validated plan. This does not grant approval or
        # execute; the separate Confirm moves action is still mandatory.
        if plan.operations:
            controller.confirmation = plan
            controller.state = "confirming"
        # _start publishes this result once, so the new confirmation receives
        # one layout/scroll update rather than two competing render passes.

    def failure(error):
        card.status = "Superseded"
        controller.state = "blocked"
        controller._message("Application", request_feedback(attribute_destination_conflict(error, snapshot, proposal)))

    return controller._start(work, accept, failure=failure)


def cancel_confirmation(controller: "ConversationController"):
    if controller.state == "confirming":
        controller.confirmation = None
        controller.state = "reviewable"
        controller._changed()


def confirm_moves(controller: "ConversationController", plan_id):
    plan = controller.confirmation
    if (
        controller.busy or controller.closing or controller.recovery_blocked
        or controller.state != "confirming"
        or plan is None or plan is not controller.plan or plan.plan_id != plan_id
        or controller.cards[-1].selection_dirty
        or controller.snapshot is None or plan.scan_id != controller.snapshot.scan_id
        or plan.root != controller.root
    ):
        return False
    root, scan_id = controller.root, controller.snapshot.scan_id
    explanation = controller.cards[-1].explanation
    try:
        approval = controller.services.approve(plan, workspace=root, scan_id=scan_id, confirmed=True)
    except Exception as exc:
        controller._invalidate()
        controller.state = "blocked"
        controller._message("Application", f"Approval rejected: {exc}")
        controller._changed()
        return False
    controller.confirmation = None
    controller.state = "applying"
    for card in controller.cards:
        if card.plan is plan:
            card.status = "Submitted"
    event = threading.Event()

    def work():
        controller._set_processing_stage("apply")
        return controller.services.execute(root, plan, scan_id=scan_id, approval=approval, cancel_event=event)

    def accept(report):
        controller.report, controller.result_plan = report, plan
        text = format_report(report, plan)
        controller.last_organization = LastOrganization(explanation, text)
        controller._invalidate(clear_scan=True)
        controller.state = "blocked" if report.recovery_required else "finished"
        controller.recovery_blocked = report.recovery_required
        controller._message("Application result", text)

    def failure(error):
        controller.last_organization = LastOrganization(
            explanation, "Execution outcome unavailable. No completed moves can be confirmed. "
            "Recovery inspection is required; nothing is automatically retried.")
        controller._invalidate(clear_scan=True)
        controller.recovery_blocked = True
        controller.state = "blocked"
        controller._message(
            "Application", f"Execution outcome could not be obtained: {error}. "
            "Inspect recovery before further work. Records are retained; no automatic retry.",
        )

    result = controller._start(work, accept, failure=failure)
    controller.cancel_event = event
    return result
