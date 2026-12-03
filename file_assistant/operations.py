"""Review planning and explicitly approved organization.

Read-only scan APIs are re-exported from scanning for existing callers.
Validation reduces mistakes but cannot prevent concurrent path substitution
by other processes.
"""

import json
import copy
import ctypes
import os
import stat
import weakref
from ctypes import wintypes
from dataclasses import dataclass, replace
from pathlib import Path
from threading import Event, Lock
from uuid import uuid4

from . import operation_messages as messages
from .models import (
    OperationPlan, OperationRequest, OperationResult, OrganizationPlan,
    PathObservation,
)
from .ollama_client import parse_proposal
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
    DestinationConflictError, _inspect_component, destination_components,
    validate_destination, validate_path, validate_workspace,
)


# Review/approval capabilities are local to this process, never deserialized
# from AI output or journals. Weak references avoid retaining discarded reviews.
_APPROVAL_LOCK = Lock()
_BUILT_PLANS = {}
_ISSUED_PLANS = weakref.WeakValueDictionary()
_APPROVALS = weakref.WeakKeyDictionary()


def _review_child(
    root: Path, expected: PathObservation, root_details: os.stat_result,
) -> tuple[Path, os.stat_result]:
    """Revalidate one observed root child without reading its contents."""
    path = validate_path(root, expected.relative_path)
    if path.parent != root or path.name != expected.relative_path:
        raise ValueError(messages.CHANGED_SCANNED_PATH.format(path=expected.relative_path))
    details = _inspect_component(path)
    if _observe(expected.relative_path, details, root_details) != expected:
        raise ValueError(messages.CHANGED_SCANNED_OBJECT.format(path=expected.relative_path))
    if details.st_dev != root_details.st_dev:
        raise ValueError(messages.CROSS_VOLUME)
    return path, details


def build_organization_plan(
    workspace: Path, snapshot: ScanSnapshot, proposal: str | dict, *,
    proposal_scan_id: str, selected_file_ids: tuple[str, ...] | None = None,
) -> OrganizationPlan:
    """Build fresh immutable review data, never authorization or filesystem work.

    proposal_scan_id must be retained by trusted caller code when dispatching
    the proposal request. Pass the current scan and selected root here; never
    infer the response's scan ID from that current scan or from model output.
    This rejects delayed responses when file IDs recur in a newer scan.

    JSON text is preferred so duplicate keys remain detectable. Dictionaries
    are serialized and passed through the same T13 parser. All proposed moves
    must validate before selection; malformed/stale operations are not hidden
    by deselection. None selects all moves; an empty collection selects none.

    Checks use metadata only and are not atomic. T9 must revalidate at execution,
    including observing the identity of any newly created parent; absence of
    that parent is recorded here without inventing an identity.
    """
    if (not isinstance(snapshot, ScanSnapshot) or snapshot.root is None
            or snapshot.result.errors or snapshot.result.cancelled):
        raise ValueError(messages.INCOMPLETE_PLAN_SNAPSHOT)
    if (not isinstance(proposal_scan_id, str) or not proposal_scan_id
            or proposal_scan_id != snapshot.scan_id):
        raise ValueError(messages.STALE_PROPOSAL)
    if isinstance(proposal, dict):
        try:
            proposal = json.dumps(proposal, allow_nan=False)
        except (TypeError, ValueError, RecursionError) as exc:
            raise ValueError(messages.NON_JSON_PROPOSAL) from exc
    parsed = parse_proposal(proposal, snapshot.manifest())
    proposed_ids = {move["file_id"] for move in parsed["moves"]}
    if selected_file_ids is None:
        selected = proposed_ids
    else:
        if (not isinstance(selected_file_ids, (tuple, list, set, frozenset))
                or any(not isinstance(item, str) for item in selected_file_ids)):
            raise ValueError(messages.INVALID_SELECTION)
        selected = set(selected_file_ids)
        if len(selected) != len(selected_file_ids) or not selected <= proposed_ids:
            raise ValueError(messages.INVALID_SELECTION)

    # A successful scan must retain its complete, unambiguous local evidence.
    observed = {item.relative_path: item for item in snapshot.observations}
    kinds = {item.filename: "file" for item in snapshot.files}
    kinds.update({name: "directory" for name in snapshot.folders})
    expected_kinds = {".": "directory", **kinds}
    if (len(observed) != len(snapshot.observations) or set(observed) != set(expected_kinds)
            or any(item.present is not True or item.kind != expected_kinds[name]
                   for name, item in observed.items())
            or len(snapshot.result.entries) != len(kinds)
            or {item.relative_path: item.kind for item in snapshot.result.entries} != kinds):
        raise ValueError(messages.INVALID_SCAN_OBSERVATIONS)

    root = validate_workspace(workspace)
    if root != snapshot.root:
        raise ValueError(messages.WRONG_SCAN_ROOT)
    root_details = _inspect_component(root)
    root_observation = observed["."]
    if _observe(".", root_details) != root_observation:
        raise ValueError(messages.CHANGED_SCAN_ROOT)
    root_identity = (root_details.st_dev, root_details.st_ino)
    by_id = {item.file_id: item for item in snapshot.files}
    existing_folders = {name.casefold(): name for name in snapshot.folders}
    folder_states = {}
    new_folders = {}
    source_names, source_identities, destinations = set(), set(), set()
    review_moves = []

    for move in parsed["moves"]:
        item = by_id[move["file_id"]]
        source_observation = observed[item.filename]
        source, details = _review_child(root, source_observation, root_details)
        if not stat.S_ISREG(details.st_mode) or details.st_nlink != 1:
            raise ValueError(messages.INVALID_SOURCE)
        identity = (details.st_dev, details.st_ino)
        if source.name.casefold() in source_names or identity in source_identities:
            raise ValueError(messages.DUPLICATE_SOURCE)
        source_names.add(source.name.casefold())
        source_identities.add(identity)

        chain = []
        folder = ""
        for part in destination_components(move["destination_folder"]):
            proposed = f"{folder}/{part}" if folder else part
            key = proposed.casefold()
            if key not in folder_states:
                parent_observation = chain[-1] if chain else root_observation
                if not folder:
                    # Top-level entries remain bound to the complete scan.
                    existing = existing_folders.get(key)
                    if existing is not None:
                        path, child_details = _review_child(root, observed[existing], root_details)
                    else:
                        path = validate_destination(root, proposed)
                        child_details = None
                elif parent_observation.present:
                    parent_path = root / folder
                    matches = [child for child in parent_path.iterdir() if child.name.casefold() == part.casefold()]
                    if len(matches) > 1:
                        raise ValueError(messages.DESTINATION_COLLISION)
                    if matches:
                        path = validate_path(root, matches[0].relative_to(root).as_posix())
                        child_details = _inspect_component(path)
                    else:
                        path = validate_destination(root, proposed)
                        child_details = None
                else:
                    path = validate_destination(root, proposed, planned_folders=tuple(
                        item.relative_path for item in chain if not item.present
                    ))
                    child_details = None
                canonical = path.relative_to(root).as_posix()
                if child_details is not None:
                    if not stat.S_ISDIR(child_details.st_mode):
                        raise DestinationConflictError(path, canonical,
                            reason="Required destination ancestor is not a directory.")
                    if child_details.st_dev != root_details.st_dev:
                        raise ValueError(messages.CROSS_VOLUME)
                    observation = _observe(canonical, child_details, _inspect_component(path.parent))
                else:
                    observation = PathObservation(
                        canonical, False, parent_device=parent_observation.device,
                        parent_file_id=parent_observation.file_id,
                    )
                    new_folders[canonical] = observation
                folder_states[key] = observation
            observation = folder_states[key]
            chain.append(observation)
            folder = observation.relative_path
        destination = validate_destination(
            root, f"{folder}/{source.name}",
            planned_folders=tuple(item.relative_path for item in chain if not item.present),
        )
        relative = destination.relative_to(root).as_posix()
        if destination.name != source.name:
            raise ValueError(messages.INVALID_DESTINATION_SHAPE)
        if relative.casefold() in destinations:
            raise ValueError(messages.DESTINATION_COLLISION)
        destinations.add(relative.casefold())
        absent_destination = PathObservation(
            relative, False,
            parent_device=chain[-1].device, parent_file_id=chain[-1].file_id,
        )
        request = OperationRequest("move", item.filename, relative)
        review_moves.append((item.file_id, request, (
            root_observation, source_observation, *chain, absent_destination,
        )))

    if _observe(".", _inspect_component(root)) != root_observation:
        raise ValueError(messages.ROOT_CHANGED_DURING_PLANNING)
    selected_moves = [item for item in review_moves if item[0] in selected]
    folder_paths = {item.relative_path.casefold() for item in folder_states.values()}
    if destinations & folder_paths:
        raise ValueError(messages.DESTINATION_COLLISION)
    if len(new_folders) + len(review_moves) > MAX_OPERATIONS:
        raise ValueError(f"Plan exceeds the {MAX_OPERATIONS}-operation journal limit; request a smaller batch.")
    # Revalidate every existing ancestor after assembling the complete batch.
    for observation in folder_states.values():
        if observation.present:
            path = validate_path(root, observation.relative_path)
            if _observe(observation.relative_path, _inspect_component(path), _inspect_component(path.parent)) != observation:
                raise ValueError(messages.CHANGED_IDENTITY.format(path=observation.relative_path))
    needed_folders = {item.relative_path for _, _, evidence in selected_moves
                      for item in evidence if item.relative_path in new_folders}
    operations = []
    for folder in sorted(needed_folders, key=lambda name: (name.count("/"), name.casefold(), name)):
        parts = folder.split("/")
        ancestors = tuple(folder_states["/".join(parts[:index]).casefold()]
                          for index in range(1, len(parts)))
        operations.append(OperationPlan(
            uuid4().hex, root, root_identity, OperationRequest("mkdir", destination=folder),
            (root_observation, *ancestors, new_folders[folder]),
        ))
    for _, request, observations in sorted(
        selected_moves, key=lambda item: (item[1].source.casefold(), item[1].source),
    ):
        operations.append(OperationPlan(uuid4().hex, root, root_identity, request, observations))
    plan = OrganizationPlan(uuid4().hex, snapshot.scan_id, root, root_identity, tuple(operations))
    key = plan.plan_id
    with _APPROVAL_LOCK:
        _BUILT_PLANS[key] = (weakref.ref(plan, lambda ref: _BUILT_PLANS.pop(key, None)), copy.deepcopy(plan))
    return plan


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
) -> PlanApproval:
    """Call ONLY for an explicit trusted user confirmation of the current review.

    Root, scan, subset or proposal changes require a newly built plan and fresh
    confirmation. Neither approval nor execution accepts AI approval fields.
    One confirmation is issued per review, and each capability is consumed once.
    """
    with _APPROVAL_LOCK:
        owned = _BUILT_PLANS.get(plan.plan_id) if type(plan) is OrganizationPlan else None
        if (confirmed is not True or owned is None or owned[0]() is not plan
                or plan != owned[1] or workspace != plan.root or scan_id != plan.scan_id
                or plan.plan_id in _ISSUED_PLANS):
            raise ValueError(messages.CONFIRMATION_REQUIRED)
        approval = PlanApproval()
        _APPROVALS[approval] = (plan, copy.deepcopy(plan))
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


def _execution_observation(root, relative):
    path = validate_path(root, relative)
    if path.relative_to(root).as_posix() != relative:
        raise ValueError(messages.CHANGED_PATH)
    details = _inspect_component(path)
    if not (stat.S_ISDIR(details.st_mode) or stat.S_ISREG(details.st_mode)):
        raise ValueError(messages.UNSUPPORTED_OBJECT)
    parent = _inspect_component(path.parent) if relative != "." else None
    return _observe(relative, details, parent), details


class _ExecutionState:
    """Expected metadata plus exact directory-entry deltas for this batch only."""

    def __init__(self, plan):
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
        root = validate_workspace(self.root)
        if str(root) != str(self.root):
            raise ValueError(messages.CHANGED_ROOT)
        for relative, expected in self.expected.items():
            if expected.present:
                observed, _ = _execution_observation(root, relative)
                if observed != expected or observed.device != self.expected["."].device:
                    raise ValueError(messages.CHANGED_IDENTITY.format(path=relative))
                if observed.kind == "file" and observed.link_count != 1:
                    raise ValueError(messages.HARD_LINKED_SOURCE)
            else:
                parts = relative.split("/")
                planned = tuple("/".join(parts[:depth]) for depth in range(1, len(parts))
                                if not self.expected["/".join(parts[:depth])].present)
                path = validate_destination(root, relative, planned_folders=planned)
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
            observation, details = _execution_observation(self.root, relative)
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

        destination, details = _execution_observation(self.root, request.destination)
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
            validate_destination(self.root, request.source)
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
                or workspace != plan.root or scan_id != plan.scan_id):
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
                state = _ExecutionState(plan)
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
