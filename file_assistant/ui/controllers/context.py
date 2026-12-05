"""Folder/model selection, complete scans and separate recovery confirmation."""

from pathlib import Path
from typing import TYPE_CHECKING

from ..formatting import scan_notice

if TYPE_CHECKING:
    from ..controller import ConversationController


def select_root(controller: "ConversationController", root):
    if controller.state == "applying" or controller.closing:
        return False
    controller._invalidate(clear_scan=True)
    controller.last_organization = None
    controller.root = None
    controller.recovery_review = None
    controller.recovery_blocked = True
    controller.state = "thinking"
    picked = Path(root)

    def work():
        controller._set_processing_stage("folder")
        validated = controller.services.choose_root(picked)
        try:
            controller._set_processing_stage("recovery")
            review = controller.services.inspect(validated)
        except Exception as exc:
            return validated, None, exc
        return validated, review, None

    def accept(value):
        controller.root, review, error = value
        controller._switch_chat_folder(controller.root)
        if error:
            controller.recovery_blocked = True
            controller.state = "blocked"
            controller._message("Application", f"Recovery inspection blocked: {error}. Records are retained.")
        else:
            controller._accept_recovery(review)

    return controller._start(work, accept, deferred=True)


def _accept_recovery(controller: "ConversationController", review):
    controller.recovery_review = review if review[0] or review[1] else None
    controller.recovery_blocked = controller.recovery_review is not None
    controller.state = "blocked" if controller.recovery_blocked else "ready"
    if controller.recovery_blocked:
        controller._message(
            "Application", "Recovery evidence blocks new work. Inspect it and explicitly acknowledge "
            "the current findings using the separate recovery controls. Nothing is retried or resumed.",
        )


def select_model(controller: "ConversationController", model):
    if controller.busy or controller.closing or controller.state == "applying":
        return False
    if controller.model != model:
        controller._invalidate(clear_scan=True)
        controller.model = model.strip()
        controller.model_status = "Not checked; verified locally when you send"
        controller.state = "blocked" if controller.recovery_blocked else ("ready" if controller.root else "no_folder")
        controller._changed()
    return True


def rescan(controller: "ConversationController"):
    if controller.root is None or controller.closing or controller.state == "applying":
        return False
    controller._invalidate(clear_scan=True)
    controller.recovery_blocked = True
    controller.recovery_review = None
    controller.state = "thinking"
    root = controller.root

    def work():
        controller._set_processing_stage("recovery")
        review = controller.services.inspect(root)
        snapshot = None
        if not (review[0] or review[1]):
            controller._set_processing_stage("scan")
            snapshot = controller.services.scan(root)
        if snapshot is not None:
            controller._set_processing_stage("scan_check")
            snapshot.manifest()  # Fail closed on partial/oversize scans.
        return review, snapshot

    def accept(value):
        review, snapshot = value
        controller._accept_recovery(review)
        controller.snapshot = snapshot
        if snapshot is not None and (notice := scan_notice(snapshot)):
            controller._message("Application", notice)

    return controller._start(work, accept, deferred=True)


def open_recovery_confirmation(controller: "ConversationController"):
    if controller.busy or controller.closing or controller.recovery_review is None:
        return False
    controller.recovery_confirmation = controller.recovery_review
    controller._changed()
    return True


def cancel_recovery_confirmation(controller: "ConversationController"):
    controller.recovery_confirmation = None
    controller._changed()


def confirm_recovery(controller: "ConversationController", review=None):
    if (controller.busy or controller.closing or review is None or review is not controller.recovery_confirmation
            or review is not controller.recovery_review):
        return False
    root = controller.root
    controller._invalidate(clear_scan=True)
    controller.recovery_review = None
    controller.state = "thinking"

    def work():
        controller._set_processing_stage("recovery")
        controller.services.acknowledge(root, review)
        return controller.services.inspect(root)

    return controller._start(work, controller._accept_recovery)


def open_protected_folders(controller: "ConversationController"):
    if controller.busy or controller.closing or controller.state == "applying":
        return False

    def accept(folders):
        controller.protection_settings = folders

    return controller._start(controller.services.get_protected_folders, accept)


def update_protected_folders(controller: "ConversationController", folders):
    if controller.busy or controller.closing or controller.state == "applying":
        return False
    # Retire capabilities immediately, even if persistence subsequently fails.
    controller._invalidate(clear_scan=True)
    controller.last_organization = None
    controller.root = None
    controller.recovery_review = None
    controller.recovery_blocked = True
    controller.protection_settings = None
    controller.state = "thinking"
    folders = tuple(folders)

    def accept(saved):
        controller.state = "no_folder"
        controller._message("Application", "Protected folders saved. Previous reviews are retired. "
                            "Choose the folder to organize again for a fresh scan and review.")

    return controller._start(lambda: controller.services.set_protected_folders(folders), accept)
