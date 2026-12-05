"""Explicit approval, storage preflight and journaled organization execution.

Read-only planning and scan APIs are re-exported for existing callers.
Validation reduces mistakes but cannot prevent concurrent path substitution
by other processes.
"""

import copy
import ctypes
import os
import stat
import weakref
from ctypes import wintypes
from dataclasses import dataclass, replace
from pathlib import Path
from threading import Event

from . import operation_messages as messages
from .protection import ProtectionPolicy
from .models import (
    OperationPlan, OperationRequest, OperationResult, OrganizationPlan,
    PathObservation, MoveCandidate, RejectedMove, ProposalAssessment,
)
# Compatibility exports and the single planner provenance boundary. Approval
# capabilities remain owned here; sharing the lock preserves atomic checks.
from .planning import (
    _BUILT_PLANS, _PLAN_LOCK as _APPROVAL_LOCK,
    assess_organization_proposal, build_organization_plan,
)
# Compatibility exports: one scan implementation and one set of snapshot types.
from .scanning import (
    MAX_MANIFEST_BYTES, MAX_SCAN_ENTRIES, ManifestFile, ScanSnapshot,
    _observe, list_entries, scan_files, search_names,
)
from .recovery import (
    ExecutionLock, RecoveryRequired, begin_batch, finish_unexecuted, is_complete,
    load_journals, mark_attempted, record_intent, record_outcome, MAX_OPERATIONS,
)
from .workspace import (
    _inspect_component, validate_destination, validate_path, validate_workspace,
)


# Approval capabilities are local to this process, never deserialized from AI
# output or journals. Weak references avoid retaining discarded reviews.
_ISSUED_PLANS = weakref.WeakValueDictionary()
_APPROVALS = weakref.WeakKeyDictionary()


class PlanApproval:
    """Opaque one-use capability; only approve_organization_plan can issue it.

    This is a trusted Python/UI boundary, not isolation from code running in the
    same interpreter. Constructing this class directly confers no authority.
    """

    __slots__ = ("__weakref__",)


@dataclass(frozen=True)
class ExecutionReport:
    """Durable successes, the stopped operation, and mutations never submitted.

    not_started includes a stopped operation when intent/validation/cancellation
    prevented its native call. created_folders includes acknowledged mkdirs
    even when their outcome could not be persisted. No rollback is attempted.
    """

    plan_id: str | None
    status: str
    completed: tuple[OperationResult, ...]
    stopped: OperationResult | None
    not_started: tuple[str, ...]
    created_folders: tuple[str, ...]
    recovery_required: bool
    message: str


def approve_organization_plan(
    plan: OrganizationPlan, *, workspace: Path, scan_id: str, confirmed: bool,
    policy: ProtectionPolicy = ProtectionPolicy(),
) -> PlanApproval:
    """Call ONLY for an explicit trusted user confirmation of the current review.

    Root, scan, subset or proposal changes require a newly built plan and fresh
    confirmation. Neither approval nor execution accepts AI approval fields.
    One confirmation is issued per review, and each capability is consumed once.
    """
    with _APPROVAL_LOCK:
        owned = _BUILT_PLANS.get(plan.plan_id) if type(plan) is OrganizationPlan else None
        if (confirmed is not True or owned is None or owned[0]() is not plan
                or plan != owned[1] or policy != owned[2] or workspace != plan.root or scan_id != plan.scan_id
                or plan.plan_id in _ISSUED_PLANS):
            raise ValueError(messages.CONFIRMATION_REQUIRED)
        approval = PlanApproval()
        _APPROVALS[approval] = (plan, copy.deepcopy(plan), policy)
        _ISSUED_PLANS[plan.plan_id] = plan
        return approval


def _windows_api():
    if os.name != "nt":
        raise ValueError(messages.WINDOWS_REQUIRED)
    api = ctypes.WinDLL("kernel32", use_last_error=True)
    api.MoveFileExW.argtypes = (wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD)
    api.MoveFileExW.restype = wintypes.BOOL
    api.GetVolumePathNameW.argtypes = (wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD)
    api.GetVolumePathNameW.restype = wintypes.BOOL
    api.GetDriveTypeW.argtypes = (wintypes.LPCWSTR,)
    api.GetDriveTypeW.restype = wintypes.UINT
    api.GetVolumeInformationW.argtypes = (
        wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(wintypes.DWORD),
        ctypes.POINTER(wintypes.DWORD), wintypes.LPWSTR, wintypes.DWORD,
    )
    api.GetVolumeInformationW.restype = wintypes.BOOL
    return api


def _volume_info(root):
    api = _windows_api()
    volume, filesystem = ctypes.create_unicode_buffer(32768), ctypes.create_unicode_buffer(32)
    flags = wintypes.DWORD()
    if not api.GetVolumePathNameW(str(root), volume, len(volume)):
        raise ctypes.WinError(ctypes.get_last_error())
    if Path(volume.value) != Path(root.anchor):
        raise ValueError(messages.UNSUPPORTED_MOUNT)
    drive_type = api.GetDriveTypeW(volume.value)
    if not api.GetVolumeInformationW(volume.value, None, 0, None, None,
                                     ctypes.byref(flags), filesystem, len(filesystem)):
        raise ctypes.WinError(ctypes.get_last_error())
    return drive_type, filesystem.value, flags.value


def _preflight_storage(root):
    """Query actual Windows fixed NTFS storage, after shared redirect validation.

    GetDriveTypeW/GetVolumeInformationW establish media/filesystem type. They
    cannot certify the absence of synchronization software or hostile filters.
    """
    root = validate_workspace(root)
    media, filesystem, flags = _volume_info(root)
    if media != 3 or filesystem != "NTFS" or flags & 0x80000:
        raise ValueError(messages.UNSUPPORTED_STORAGE)


def _move_no_replace(source, destination):
    """MoveFileExW flags=0: no replacement, cross-volume copy or delayed action.

    https://learn.microsoft.com/en-us/windows/win32/api/winbase/nf-winbase-movefileexw
    Python validators narrow scope but do not close concurrent substitution races.
    """
    if not _windows_api().MoveFileExW("\\\\?\\" + str(source), "\\\\?\\" + str(destination), 0):
        raise ctypes.WinError(ctypes.get_last_error())


def _create_directory(destination):
    destination.mkdir()  # No parents/exist_ok: an appeared folder is a conflict.


def _entry_signature(details):
    return (details.st_dev, details.st_ino, details.st_mode, details.st_size,
            details.st_mtime_ns, details.st_nlink, getattr(details, "st_file_attributes", 0))


def _directory_identity(details):
    return details.st_dev, details.st_ino, details.st_mode, getattr(details, "st_file_attributes", 0)


def _directory_view(path):
    """Capture immediate entry metadata only; never follow child redirects."""
    with os.scandir(path) as entries:
        # Windows DirEntry.stat may omit identity/link-count fields. lstat
        # obtains them without following the child or opening its contents.
        return {entry.name: _entry_signature((path / entry.name).lstat()) for entry in entries}


def _execution_observation(root, relative, policy):
    path = validate_path(root, relative, policy=policy)
    if path.relative_to(root).as_posix() != relative:
        raise ValueError(messages.CHANGED_PATH)
    details = _inspect_component(path)
    if not (stat.S_ISDIR(details.st_mode) or stat.S_ISREG(details.st_mode)):
        raise ValueError(messages.UNSUPPORTED_OBJECT)
    parent = _inspect_component(path.parent) if relative != "." else None
    return _observe(relative, details, parent), details


class _ExecutionState:
    """Expected metadata plus exact directory-entry deltas for this batch only."""

    def __init__(self, plan, policy, config_path=None):
        self.policy, self.config_path = policy, config_path
        self.root = plan.root
        self.expected = {}
        for operation in plan.operations:
            request = operation.request
            if (request.action not in ("mkdir", "move") or operation.root != plan.root
                    or operation.root_identity != plan.root_identity):
                raise ValueError(messages.INVALID_BATCH_CONTEXT)
            for item in operation.observations:
                previous = self.expected.setdefault(item.relative_path, item)
                if previous != item:
                    raise ValueError(messages.INVALID_BATCH_OBSERVATIONS)
        creations = {op.request.destination for op in plan.operations if op.request.action == "mkdir"}
        needed = {"/".join(op.request.destination.split("/")[:depth])
                  for op in plan.operations if op.request.action == "move"
                  for depth in range(1, len(op.request.destination.split("/")))}
        if not creations <= needed or "." not in self.expected:
            raise ValueError(messages.INVALID_BATCH_CREATIONS)
        self.views, self.fixed_directories = {}, {}
        self.check()
        for relative, item in self.expected.items():
            if item.present and item.kind == "directory":
                self.fixed_directories[relative] = _directory_identity(_inspect_component(self.root / relative))
                self.views[relative] = _directory_view(self.root / relative)
        self.check()  # Detect changes during capture, before begin_batch or mkdir.

    def check(self):
        if self.config_path is not None:
            from .config import load_config
            if load_config(self.config_path, strict=True).policy != self.policy:
                raise ValueError("Protection settings changed; scan and review again.")
        root = validate_workspace(self.root, policy=self.policy)
        if str(root) != str(self.root):
            raise ValueError(messages.CHANGED_ROOT)
        for relative, expected in self.expected.items():
            if expected.present:
                observed, _ = _execution_observation(root, relative, self.policy)
                if observed != expected or observed.device != self.expected["."].device:
                    raise ValueError(messages.CHANGED_IDENTITY.format(path=relative))
                if observed.kind == "file" and observed.link_count != 1:
                    raise ValueError(messages.HARD_LINKED_SOURCE)
            else:
                parts = relative.split("/")
                planned = tuple("/".join(parts[:depth]) for depth in range(1, len(parts))
                                if not self.expected["/".join(parts[:depth])].present)
                path = validate_destination(root, relative, planned_folders=planned, policy=self.policy)
                if path.relative_to(root).as_posix() != relative:
                    raise ValueError(messages.CHANGED_DESTINATION)
        for relative, expected in self.views.items():
            if _directory_identity(_inspect_component(root / relative)) != self.fixed_directories[relative]:
                raise ValueError(messages.CHANGED_DIRECTORY_IDENTITY.format(path=relative))
            if _directory_view(root / relative) != expected:
                raise ValueError(messages.CHANGED_DIRECTORY_ENTRIES.format(path=relative))

    def intent_observations(self, operation):
        return tuple(self.expected[item.relative_path] for item in operation.observations)

    def finish(self, operation):
        """Prove exact entry deltas and refresh only directories we modified."""
        request = operation.request
        parent_name = request.destination.rsplit("/", 1)[0] if "/" in request.destination else "."
        touched = {parent_name} | ({"."} if request.action == "move" else set())
        directories, directory_details = {}, {}
        for relative in self.views:
            observation, details = _execution_observation(self.root, relative, self.policy)
            previous = self.expected[relative]
            if _directory_identity(details) != self.fixed_directories[relative]:
                raise ValueError(messages.CHANGED_DIRECTORY_IDENTITY.format(path=relative))
            if relative in touched:
                allowed_links = {previous.link_count}
                if request.action == "mkdir":
                    allowed_links.add(previous.link_count + 1)
                if (observation.link_count not in allowed_links or observation != replace(
                    previous, size=observation.size, modified_ns=observation.modified_ns,
                    link_count=observation.link_count,
                )):
                    raise ValueError(messages.CHANGED_IDENTITY.format(path=relative))
            elif observation != previous:
                raise ValueError(messages.CHANGED_IDENTITY.format(path=relative))
            directories[relative], directory_details[relative] = observation, details

        destination, details = _execution_observation(self.root, request.destination, self.policy)
        parent = directories[parent_name]
        expected_views = {relative: dict(view) for relative, view in self.views.items()}
        basename = request.destination.rsplit("/", 1)[-1]
        if request.action == "mkdir":
            if destination.kind != "directory" or destination.device != directories["."].device:
                raise ValueError(messages.UNSAFE_CREATED_DIRECTORY)
            new_view = _directory_view(self.root / request.destination)
            if new_view:
                raise ValueError(messages.CREATED_DIRECTORY_NOT_EMPTY)
            expected_views[request.destination] = new_view
        else:
            source = self.expected[request.source]
            expected_destination = replace(source, relative_path=request.destination,
                                           parent_device=parent.device, parent_file_id=parent.file_id)
            if (destination != expected_destination
                    or _entry_signature(details) != self.views["."][request.source]):
                raise ValueError(messages.MOVED_FILE_CHANGED)
            validate_destination(self.root, request.source, policy=self.policy)
            del expected_views["."][request.source]
        expected_views[parent_name][basename] = _entry_signature(details)
        # A touched directory's metadata appears in its own parent's entry view.
        # This updates the entry signature, not that ancestor's own observation.
        for relative in touched - {"."}:
            container, _, name = relative.rpartition("/")
            expected_views[container or "."][name] = _entry_signature(directory_details[relative])
        for relative, expected_view in expected_views.items():
            if _directory_view(self.root / relative) != expected_view:
                raise ValueError(messages.CHANGED_DIRECTORY_ENTRIES.format(path=relative))

        self.expected.update(directories)
        self.expected[request.destination] = destination
        if request.action == "move":
            root = directories["."]
            self.expected[request.source] = PathObservation(
                request.source, False, parent_device=root.device, parent_file_id=root.file_id,
            )
        else:
            self.fixed_directories[request.destination] = _directory_identity(details)
            # Identity belongs only to direct children of the proved directory.
            for relative, item in tuple(self.expected.items()):
                if relative.rpartition("/")[0] == request.destination and not item.present:
                    self.expected[relative] = replace(item, parent_device=destination.device,
                                                      parent_file_id=destination.file_id)
        self.views = expected_views
        self.check()
        return destination


def execute_organization_plan(
    workspace: Path, plan: OrganizationPlan, *, scan_id: str,
    approval: PlanApproval | None = None, cancel_event: Event | None = None,
    state_directory: Path | None = None,
    policy: ProtectionPolicy = ProtectionPolicy(), verify_saved_policy: bool = False,
) -> ExecutionReport:
    """Execute only an explicitly approved, app-owned, unchanged review batch.

    The trusted UI must pass its CURRENT root/scan context. This synchronous
    function accepts a threading.Event for cancellation, never execution hooks.
    Empty/unapproved/initially cancelled requests make no managed writes.

    Directory mtime/size changes are accepted only on directories touched by our
    operation, after verifying their identities and exact expected entry deltas.
    Other metadata/entries must match. Path checks are not atomic with native
    calls; hostile substitution or change-and-restore within that gap remains
    possible. The app lock coordinates this app, not unrelated software.

    Cancellation closes only work this live executor knows it never submitted.
    Attempted/uncertain operations remain blocking until explicit recovery
    resolution. All records and created folders remain; never retry or resume.
    """
    completed, created = [], []
    plan_id = plan.plan_id if type(plan) is OrganizationPlan else None
    operation_ids = (tuple(op.plan_id for op in plan.operations if type(op) is OperationPlan)
                     if type(plan) is OrganizationPlan and type(plan.operations) is tuple else ())

    def report(status, message, *, stopped=None, remaining=operation_ids, recovery=False):
        return ExecutionReport(plan_id, status, tuple(completed), stopped, remaining,
                               tuple(created), recovery, message)

    with _APPROVAL_LOCK:
        approved = _APPROVALS.pop(approval, None) if type(approval) is PlanApproval else None
        if (approved is None or approved[0] is not plan or plan != approved[1]
                or policy != approved[2] or workspace != plan.root or scan_id != plan.scan_id):
            return report("rejected", messages.INVALID_APPROVAL)
    if cancel_event is not None and type(cancel_event) is not Event:
        return report("rejected", messages.INVALID_CANCELLATION)
    if cancel_event is not None and cancel_event.is_set():
        return report("cancelled", messages.CANCELLED_BEFORE_EXECUTION)
    if not plan.operations:
        return report("success", messages.EMPTY_PLAN)
    try:
        with ExecutionLock(workspace, state_directory) as lock:
            journals = load_journals(lock)
            if (any(journal.plan.plan_id == plan.plan_id for journal in journals)
                    or any(not is_complete(journal) for journal in journals)):
                raise RecoveryRequired(messages.PREVIOUS_BATCH_BLOCKS)
            try:
                _preflight_storage(plan.root)
                state = _ExecutionState(plan, policy,
                    lock.state_directory / "config.json" if verify_saved_policy else None)
            except (OSError, ValueError) as exc:
                return report("rejected", messages.BATCH_VALIDATION_FAILED.format(error=exc))
            if cancel_event is not None and cancel_event.is_set():
                return report("cancelled", messages.CANCELLED_BEFORE_JOURNALING)
            begin_batch(lock, plan)

            def cancelled(remaining):
                try:
                    finished = finish_unexecuted(lock, plan.plan_id, message=messages.CANCELLED_REMAINING)
                except (OSError, ValueError, RecoveryRequired) as exc:
                    return report("recovery_required", messages.CANCELLATION_FAILED.format(error=exc),
                                  remaining=remaining, recovery=True)
                return report("cancelled", messages.CANCELLATION_RECORDED,
                              remaining=remaining, recovery=not is_complete(finished))

            for index, operation in enumerate(plan.operations):
                remaining = operation_ids[index:]
                if cancel_event is not None and cancel_event.is_set():
                    return cancelled(remaining)
                intent, submitted, published = False, False, False
                try:
                    state.check()
                    observations = state.intent_observations(operation)
                    record_intent(lock, plan.plan_id, operation.plan_id, observations=observations)
                    intent = True
                    state.check()  # Journal persistence may have allowed external changes.
                    if cancel_event is not None and cancel_event.is_set():
                        return cancelled(remaining)
                    source = plan.root / operation.request.source if operation.request.action == "move" else None
                    destination = plan.root / operation.request.destination
                    mark_attempted(lock, plan.plan_id, operation.plan_id)
                    submitted = True
                    if operation.request.action == "mkdir":
                        _create_directory(destination)
                        created.append(operation.request.destination)
                    else:
                        _move_no_replace(source, destination)
                    outcome = state.finish(operation)
                    published = True  # From here, never try to replace a failed outcome write.
                    record_outcome(lock, plan.plan_id, operation.plan_id, "success", observations=(outcome,))
                    completed.append(OperationResult(operation.plan_id, "success", messages.OPERATION_COMPLETED))
                except (OSError, ValueError, RecoveryRequired) as exc:
                    if intent and submitted and not published:
                        try:
                            record_outcome(lock, plan.plan_id, operation.plan_id,
                                           "recovery_required", message=str(exc)[:2000])
                        except (OSError, ValueError, RecoveryRequired):
                            pass  # Last durable intent remains the evidence; stop either way.
                    unresolved = True
                    try:
                        finished = finish_unexecuted(lock, plan.plan_id, message=messages.STOPPED_REMAINING)
                        unresolved = not is_complete(finished)
                    except (OSError, ValueError, RecoveryRequired):
                        pass  # Failed publication must retain blocking evidence.
                    status = "recovery_required" if unresolved else "failed"
                    stopped = OperationResult(operation.plan_id, status, str(exc))
                    return report(status, messages.EXECUTION_STOPPED.format(error=exc),
                                  stopped=stopped, remaining=operation_ids[index + int(submitted):], recovery=unresolved)
            return report("success", messages.BATCH_COMPLETED, remaining=())
    except (OSError, ValueError, RecoveryRequired) as exc:
        done = {item.plan_id for item in completed}
        return report("recovery_required", messages.EXECUTION_BLOCKED.format(error=exc),
                      remaining=tuple(item for item in operation_ids if item not in done), recovery=True)
