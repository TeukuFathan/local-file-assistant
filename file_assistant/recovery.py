"""App-owned execution evidence and a Windows process lock; never an executor.

T9 must hold ONE ExecutionLock (using the same state directory in every app
instance) across recovery checks, intent persistence, execution and outcome
writes. A successful journal call is not approval or path revalidation. Never
retry an interrupted operation based on an inspection finding.

Each batch has one bounded version-1 (one-level) or version-2 (nested) JSON file,
retained even after success. Version 2 records up to six observations per move:
root, source, three destination ancestors and the absent destination. Version 1
retains its original path/evidence shape. Byte, batch and journal-count limits
are unchanged; old files are read without migration.
Updates flush/fsync a temporary file in the same directory, close it and use
os.replace. This avoids partial JSON on ordinary process interruption. Windows
does not offer a portable directory-fsync guarantee here: rename metadata,
hardware caches and sudden power loss remain limitations. There is no claim of
a filesystem transaction or hostile-process isolation. Failed persistence stops
this lock session; an outcome failure leaves the previous durable intent.
"""

import json
import os
import re
import stat
import tempfile
from dataclasses import asdict, dataclass, fields, replace
from pathlib import Path, PureWindowsPath

from . import recovery_messages as messages
from .config import default_config_path
from .models import OperationPlan, OperationRequest, OrganizationPlan, PathObservation
from .protection import ProtectionPolicy
from .workspace import _inspect_component, _validate_windows_component, validate_path, validate_workspace

if os.name == "nt":
    import msvcrt


MAX_JOURNAL_BYTES = 8 * 1024 * 1024
MAX_OPERATIONS = 2_000  # Unchanged; nested creation chains may require smaller batches.
MAX_JOURNALS = 1_000  # Exceeding this requires explicit maintenance, never truncation.
_ID = re.compile(r"[0-9a-f]{32}\Z")
_STATUSES = {"pending", "intent", "success", "failed", "recovery_required", "not_executed"}
_TERMINAL = {"success", "not_executed"}


class RecoveryRequired(Exception):
    """Evidence is incomplete, unsupported or unsafe; do not execute."""


class PersistenceError(RecoveryRequired):
    """Intent must not start, or an already attempted operation is uncertain."""


class LockUnavailable(RecoveryRequired):
    """Another process owns the app's execution lock (or locking failed)."""


@dataclass(frozen=True)
class JournalRecord:
    operation_id: str
    status: str = "pending"
    intent_observations: tuple[PathObservation, ...] = ()
    outcome_observations: tuple[PathObservation, ...] = ()
    message: str = ""


@dataclass(frozen=True)
class Journal:
    plan: OrganizationPlan
    records: tuple[JournalRecord, ...]
    resolution: "RecoveryResolution | None" = None


@dataclass(frozen=True)
class RecoveryFinding:
    batch_id: str
    operation_id: str
    conclusion: str
    detail: str
    observations: tuple[PathObservation, ...] = ()


@dataclass(frozen=True)
class RecoveryResolution:
    """Explicit acknowledgement; original operation outcomes remain unchanged."""

    message: str
    findings: tuple[RecoveryFinding, ...]


def is_complete(journal: Journal) -> bool:
    """Terminal evidence permits a NEW plan, never replay of the recorded one."""
    return journal.resolution is not None or all(record.status in _TERMINAL for record in journal.records)


def _require(condition, message=messages.MALFORMED_JOURNAL):
    if not condition:
        raise RecoveryRequired(message)


def _identifier(value):
    _require(isinstance(value, str) and _ID.fullmatch(value) is not None,
             messages.INVALID_JOURNAL_ID)
    return value


def _root_path(value):
    _require(isinstance(value, str) and bool(value), messages.INVALID_ROOT)
    path = Path(value)
    windows = PureWindowsPath(value)
    _require(path.is_absolute() and len(windows.drive) == 2
             and windows.drive[0].isalpha() and windows.drive[1] == ":"
             and ".." not in windows.parts and str(path) == value,
             messages.ROOT_MUST_BE_LOCAL)
    for part in windows.parts[1:]:
        _validate_windows_component(part)
    return path


def _relative(value, *, root=False):
    _require(isinstance(value, str) and bool(value), messages.INVALID_RELATIVE_PATH)
    if root and value == ".":
        return ()
    parts = value.split("/")
    _require(len(parts) <= 4 and "\\" not in value
             and all(part not in ("", ".", "..") for part in parts)
             and parts[0].casefold() != "trash", messages.UNSAFE_PATH)
    for part in parts:
        _validate_windows_component(part)
    return tuple(parts)


def _identity(value):
    _require(isinstance(value, (tuple, list)) and len(value) == 2
             and all(type(item) is int and item >= 0 for item in value),
             messages.INVALID_IDENTITY)
    return tuple(value)


def _separate(root, state):
    _require(not (state.is_relative_to(root) or root.is_relative_to(state)),
             messages.STATE_OVERLAP)


def _state_directory(path, *, create=False, workspace=None):
    """Validate existing ancestors before creating app-owned state directories."""
    _root_path(str(path))
    missing = []
    for component in (*reversed(path.parents), path):
        try:
            details = _inspect_component(component)
        except FileNotFoundError:
            _require(create, messages.STATE_DISAPPEARED)
            missing.append(component)
            continue
        _require(stat.S_ISDIR(details.st_mode), messages.STATE_NOT_DIRECTORY)
    if workspace is not None:
        _separate(workspace, path.resolve(strict=False))
    for component in missing:
        try:
            component.mkdir()  # Only app-owned state, after ancestor/overlap checks.
        except FileExistsError:
            pass  # A competing first launch may have created the same directory.
        _require(stat.S_ISDIR(_inspect_component(component).st_mode))
    return path.resolve(strict=True)


def _state_file(path):
    details = _inspect_component(path)
    _require(stat.S_ISREG(details.st_mode) and details.st_nlink == 1,
             messages.INVALID_STATE_FILE)
    return details


class ExecutionLock:
    """Nonblocking Windows byte-range lock, released on close or process exit.

    Every instance MUST use the same trusted app-state directory, normally
    default_config_path().parent. An explicit directory is for configured app
    state/tests, never an AI-provided path. The empty lock file is retained:
    deleting or replacing it could split the coordination boundary.
    """

    def __init__(self, workspace: Path, state_directory: Path | None = None):
        self.workspace = _root_path(str(workspace))
        self.state_directory = Path(state_directory) if state_directory is not None else default_config_path().parent
        _root_path(str(self.state_directory))
        _separate(self.workspace, self.state_directory)
        self._fd = None
        self._poisoned = False
        self._batch_id = None
        self._attempted = set()

    def __enter__(self):
        _require(os.name == "nt", messages.WINDOWS_REQUIRED)
        _require(self._fd is None, messages.LOCK_ALREADY_HELD)
        try:
            try:
                self.workspace = validate_workspace(self.workspace)
            except FileNotFoundError:
                # Shared validation checked every existing ancestor first. A
                # missing historical root must still permit recovery inspection.
                self.workspace = self.workspace.resolve(strict=False)
            self.state_directory = _state_directory(self.state_directory, create=True, workspace=self.workspace)
            _separate(self.workspace, self.state_directory)
            path = self.state_directory / "execution.lock"
            try:
                _state_file(path)
            except FileNotFoundError:
                pass
            descriptor = os.open(path, os.O_CREAT | os.O_RDWR | os.O_BINARY, 0o600)
            try:
                os.set_inheritable(descriptor, False)
                os.lseek(descriptor, 0, os.SEEK_SET)
                msvcrt.locking(descriptor, msvcrt.LK_NBLCK, 1)
            except OSError as exc:
                os.close(descriptor)
                raise LockUnavailable(messages.LOCK_UNAVAILABLE) from exc
            self._fd = descriptor
            self._poisoned = False
            self._batch_id = None
            self._attempted = set()
            self.check()
            return self
        except (OSError, ValueError) as exc:
            self.__exit__(None, None, None)
            raise RecoveryRequired(messages.LOCK_ACQUISITION_FAILED.format(error=exc)) from exc
        except RecoveryRequired:
            self.__exit__(None, None, None)
            raise

    def check(self, *, writing=False):
        _require(self._fd is not None, messages.LOCK_REQUIRED)
        if writing:
            _require(not self._poisoned, messages.PERSISTENCE_SESSION_FAILED)
        try:
            _state_directory(self.state_directory)
            actual = _state_file(self.state_directory / "execution.lock")
            held = os.fstat(self._fd)
            _require((actual.st_dev, actual.st_ino) == (held.st_dev, held.st_ino),
                     messages.LOCK_IDENTITY_CHANGED)
        except (OSError, ValueError) as exc:
            raise RecoveryRequired(messages.LOCK_VALIDATION_FAILED.format(error=exc)) from exc

    def __exit__(self, *exc):
        if self._fd is not None:
            descriptor, self._fd = self._fd, None
            try:
                os.lseek(descriptor, 0, os.SEEK_SET)
                msvcrt.locking(descriptor, msvcrt.LK_UNLCK, 1)
            finally:
                os.close(descriptor)


def _keys(data, names):
    _require(type(data) is dict and set(data) == set(names), messages.INVALID_FIELDS)


def _observations(data):
    _require(type(data) is list and len(data) <= 6, messages.INVALID_OBSERVATIONS)
    result = []
    for raw in data:
        _keys(raw, (field.name for field in fields(PathObservation)))
        _relative(raw["relative_path"], root=True)
        _require(type(raw["present"]) is bool)
        for name in ("device", "file_id", "size", "link_count", "parent_device", "parent_file_id"):
            value = raw[name]
            _require(value is None or (type(value) is int and value >= 0))
        _require(raw["modified_ns"] is None or type(raw["modified_ns"]) is int)
        _require((raw["parent_device"] is None) == (raw["parent_file_id"] is None))
        metadata = ("device", "file_id", "size", "modified_ns", "kind", "link_count")
        if raw["present"]:
            _require(all(raw[name] is not None for name in metadata)
                     and raw["kind"] in ("file", "directory") and raw["link_count"] >= 1)
        else:
            _require(all(raw[name] is None for name in metadata))
        result.append(PathObservation(**raw))
    _require(len({item.relative_path.casefold() for item in result}) == len(result),
             messages.DUPLICATE_OBSERVATIONS)
    return tuple(result)


def _evidence(operation, observations, *, intent=False):
    """Validate metadata relationships without accessing managed paths."""
    by_path = {item.relative_path: item for item in observations}
    request = operation.request
    destination = request.destination
    parts = destination.split("/")
    ancestors = ["/".join(parts[:depth]) for depth in range(1, len(parts))]
    required = {".", destination, *ancestors} | ({request.source} if request.action == "move" else set())
    _require(set(by_path) == required, messages.INCOMPLETE_OBSERVATIONS)
    root = by_path["."]
    _require(root.present and root.kind == "directory"
             and (root.device, root.file_id) == operation.root_identity
             and root.parent_device is None, messages.INCONSISTENT_ROOT)
    _require(not by_path[destination].present, messages.INTENT_DESTINATION_PRESENT)
    folder = root
    for relative in [*ancestors, destination]:
        item = by_path[relative]
        _require((item.parent_device, item.parent_file_id)
                 == ((folder.device, folder.file_id) if folder.present else (None, None)),
                 messages.INVALID_DESTINATION_ANCESTRY)
        if relative != destination:
            if item.present:
                _require(folder.present and item.kind == "directory" and item.device == root.device,
                         messages.INVALID_FOLDER_ANCESTRY)
            if intent:
                _require(item.present, messages.PARENT_IDENTITY_REQUIRED)
            folder = item
    if request.action == "move":
        source = by_path[request.source]
        _require(source.present and source.kind == "file" and source.link_count == 1
                 and source.device == root.device
                 and (source.parent_device, source.parent_file_id) == operation.root_identity,
                 messages.INVALID_SOURCE_EVIDENCE)
    return by_path


def _same_file(observation, expected):
    return (observation.present and observation.kind == expected.kind
            and (observation.device, observation.file_id, observation.size,
                 observation.modified_ns, observation.link_count)
            == (expected.device, expected.file_id, expected.size,
                expected.modified_ns, expected.link_count))


def _validate_journal(data, state):
    _require(type(data) is dict)
    _keys(data, ("version", "plan", "records") + (("resolution",) if "resolution" in data else ()))
    _require(type(data["version"]) is int and data["version"] in (1, 2), messages.UNSUPPORTED_VERSION)
    version = data["version"]
    raw = data["plan"]
    _keys(raw, (field.name for field in fields(OrganizationPlan)))
    batch_id, scan_id = _identifier(raw["plan_id"]), _identifier(raw["scan_id"])
    root, identity = _root_path(raw["root"]), _identity(raw["root_identity"])
    _separate(root, state)
    _require(type(raw["operations"]) is list and len(raw["operations"]) <= MAX_OPERATIONS)
    operations, operation_ids, sources, destinations, folders = [], {batch_id}, set(), set(), {}
    source_identities = set()
    moved, nested = False, False
    batch_observations = {}
    for item in raw["operations"]:
        _keys(item, (field.name for field in fields(OperationPlan)))
        operation_id = _identifier(item["plan_id"])
        _require(operation_id not in operation_ids)
        operation_ids.add(operation_id)
        _require(item["root"] == str(root) and _identity(item["root_identity"]) == identity)
        request_data = item["request"]
        _keys(request_data, (field.name for field in fields(OperationRequest)))
        request = OperationRequest(**request_data)
        _require(request.action in ("mkdir", "move"), messages.UNSUPPORTED_ACTION)
        parts = _relative(request.destination)
        destination_key = request.destination.casefold()
        _require(destination_key not in destinations, messages.DUPLICATE_DESTINATIONS)
        destinations.add(destination_key)
        if request.action == "mkdir":
            _require(1 <= len(parts) <= (3 if version == 2 else 1) and not moved, messages.INVALID_CREATION_ORDER)
            nested |= len(parts) > 1
        else:
            moved = True
            _require(len(_relative(request.source)) == 1 and 2 <= len(parts) <= (4 if version == 2 else 2)
                     and parts[-1] == request.source, messages.INVALID_MOVE_SHAPE)
            _require(request.source.casefold() not in sources, messages.DUPLICATE_SOURCES)
            sources.add(request.source.casefold())
            nested |= len(parts) > 2
        operation = OperationPlan(operation_id, root, identity, request, _observations(item["observations"]))
        evidence = _evidence(operation, operation.observations)
        for relative, observation in evidence.items():
            _require(batch_observations.setdefault(relative.casefold(), observation) == observation,
                     messages.INCOMPLETE_OBSERVATIONS)
        for depth in range(1, len(parts)):
            relative = "/".join(parts[:depth])
            if not evidence[relative].present:
                _require(folders.get(relative.casefold()) == relative, messages.MISSING_PLANNED_CREATION)
        if request.action == "mkdir":
            folders[destination_key] = request.destination
        if request.action == "move":
            source = evidence[request.source]
            source_identity = (source.device, source.file_id)
            _require(source_identity not in source_identities, messages.DUPLICATE_SOURCE_IDENTITIES)
            source_identities.add(source_identity)
        operations.append(operation)
    _require(version == (2 if nested else 1), messages.UNSUPPORTED_VERSION)
    _require(not sources & (set(folders) | {op.request.destination.split('/')[0].casefold()
                                         for op in operations}), messages.FILE_FOLDER_CONFLICT)
    raw_records = data["records"]
    _require(type(raw_records) is list and len(raw_records) == len(operations))
    records, stopped, created = [], False, {}
    for operation, raw_record in zip(operations, raw_records):
        _keys(raw_record, (field.name for field in fields(JournalRecord)))
        _require(raw_record["operation_id"] == operation.plan_id)
        status = raw_record["status"]
        _require(isinstance(status, str) and status in _STATUSES)
        _require(isinstance(raw_record["message"], str) and len(raw_record["message"]) <= 2_000)
        intent_obs = _observations(raw_record["intent_observations"])
        outcome_obs = _observations(raw_record["outcome_observations"])
        _require({item.relative_path for item in outcome_obs}
                 <= {item.relative_path for item in operation.observations},
                 messages.INVALID_OUTCOME_OBSERVATIONS)
        if status == "pending":
            _require(not intent_obs and not outcome_obs and not raw_record["message"])
        if status == "not_executed":
            _require(not outcome_obs and bool(raw_record["message"].strip()),
                     messages.INVALID_NONEXECUTION)
        if intent_obs or status not in ("pending", "not_executed"):
            _require(not stopped, messages.EXECUTED_AFTER_UNFINISHED)
            evidence = _evidence(operation, intent_obs, intent=True)
            original = {item.relative_path: item for item in operation.observations}
            if operation.request.action == "move":
                source = operation.request.source
                _require(evidence[source] == original[source], messages.SOURCE_EVIDENCE_CHANGED)
            parts = operation.request.destination.split("/")
            for depth in range(1, len(parts)):
                parent = "/".join(parts[:depth])
                expected = original[parent] if original[parent].present else created.get(parent)
                _require(expected is not None and (evidence[parent].device, evidence[parent].file_id)
                         == (expected.device, expected.file_id), messages.CREATED_PARENT_CHANGED)
            if status == "intent":
                _require(not outcome_obs and not raw_record["message"])
            if status == "success":
                _require(len(outcome_obs) == 1 and outcome_obs[0].present
                         and outcome_obs[0].relative_path == operation.request.destination,
                         messages.SUCCESS_IDENTITY_REQUIRED)
                outcome = outcome_obs[0]
                parent = evidence[operation.request.destination.rpartition("/")[0] or "."]
                _require((outcome.parent_device, outcome.parent_file_id) == (parent.device, parent.file_id))
                if operation.request.action == "move":
                    _require(_same_file(outcome, evidence[operation.request.source]), messages.SUCCESS_IDENTITY_MISMATCH)
                else:
                    _require(outcome.kind == "directory" and outcome.device == identity[0])
                    created[operation.request.destination] = outcome
        if status != "success":
            stopped = True
        records.append(JournalRecord(operation.plan_id, status, intent_obs, outcome_obs, raw_record["message"]))
    journal = Journal(OrganizationPlan(batch_id, scan_id, root, identity, tuple(operations)), tuple(records))
    if "resolution" in data:
        resolution = data["resolution"]
        _keys(resolution, ("message", "findings"))
        _reason(resolution["message"])
        _require(type(resolution["findings"]) is list)
        unfinished = [(op, record) for op, record in zip(operations, records) if record.status not in _TERMINAL]
        _require(bool(unfinished) and len(unfinished) == len(resolution["findings"]),
                 messages.INCOMPLETE_RESOLUTION_REVIEW)
        findings = []
        for (operation, record), raw_finding in zip(unfinished, resolution["findings"]):
            _keys(raw_finding, (field.name for field in fields(RecoveryFinding)))
            _require(raw_finding["batch_id"] == batch_id and raw_finding["operation_id"] == operation.plan_id)
            conclusion = raw_finding["conclusion"]
            _require(isinstance(conclusion, str) and conclusion in {
                "not_started", "source_only", "destination_only", "both_present", "neither_present",
                "identity_mismatch", "directory_absent", "uncertain",
            })
            _reason(raw_finding["detail"])
            observations = _observations(raw_finding["observations"])
            paths = {item.relative_path for item in observations}
            if record.status == "pending":
                _require(conclusion == "not_started" and not observations)
            else:
                _require(conclusion != "not_started", messages.INTENT_NOT_PROOF_OF_NONEXECUTION)
                expected_paths = {item.relative_path for item in operation.observations}
                _require(paths == expected_paths or (len(observations) == 1
                         and observations[0].relative_path == "." and not observations[0].present),
                         messages.UNSAFE_RESOLUTION)
            findings.append(RecoveryFinding(batch_id, operation.plan_id, conclusion,
                                             raw_finding["detail"], observations))
        journal = replace(journal, resolution=RecoveryResolution(resolution["message"], tuple(findings)))
    return journal


def _payload(journal):
    plan = asdict(journal.plan)
    plan["root"] = str(journal.plan.root)
    for operation in plan["operations"]:
        operation["root"] = str(operation["root"])
    nested = any(len(op.request.destination.split("/")) > (1 if op.request.action == "mkdir" else 2)
                 for op in journal.plan.operations)
    data = {"version": 2 if nested else 1, "plan": plan, "records": [asdict(item) for item in journal.records]}
    if journal.resolution is not None:
        data["resolution"] = asdict(journal.resolution)
    return json.dumps(data,
                      ensure_ascii=True, allow_nan=False, separators=(",", ":")).encode("utf-8")


def _unique_pairs(pairs):
    data = {}
    for key, value in pairs:
        _require(key not in data, messages.DUPLICATE_JSON_KEYS)
        data[key] = value
    return data


def _decode(payload, state):
    try:
        _require(len(payload) <= MAX_JOURNAL_BYTES, messages.JOURNAL_BYTE_LIMIT)
        data = json.loads(payload.decode("utf-8"), object_pairs_hook=_unique_pairs,
                          parse_constant=lambda value: _require(False, messages.NONFINITE_JSON))
        return _validate_journal(data, state)
    except (ValueError, TypeError, OSError, RecursionError, KeyError) as exc:
        raise RecoveryRequired(messages.INVALID_JOURNAL.format(error=exc)) from exc


def load_journals(lock: ExecutionLock) -> tuple[Journal, ...]:
    """Load bounded strict records under the lock; missing state is not success."""
    lock.check()
    try:
        journals = []
        for path in lock.state_directory.iterdir():
            if not path.name.casefold().startswith("journal-"):
                continue
            _require(path.name.endswith(".json"), messages.UNRECOGNIZED_JOURNAL_FILE)
            batch_id = _identifier(path.name[8:-5])
            _require(path.name == f"journal-{batch_id}.json")
            details = _state_file(path)
            _require(details.st_size <= MAX_JOURNAL_BYTES, messages.JOURNAL_BYTE_LIMIT)
            with path.open("rb") as stream:
                actual = os.fstat(stream.fileno())
                _require((actual.st_dev, actual.st_ino) == (details.st_dev, details.st_ino))
                journal = _decode(stream.read(MAX_JOURNAL_BYTES + 1), lock.state_directory)
            _require(journal.plan.plan_id == batch_id, messages.JOURNAL_FILENAME_MISMATCH)
            journals.append(journal)
            _require(len(journals) <= MAX_JOURNALS, messages.JOURNAL_COUNT_EXCEEDED)
        return tuple(sorted(journals, key=lambda item: item.plan.plan_id))
    except (OSError, ValueError) as exc:
        raise RecoveryRequired(messages.UNSAFE_JOURNAL_STATE.format(error=exc)) from exc


def _persist(lock, journal, *, outcome=False):
    lock.check(writing=True)
    try:
        payload = _payload(journal)
        _decode(payload, lock.state_directory)  # Identical validation on writes/loads.
    except (TypeError, ValueError, AttributeError, RecursionError) as exc:
        raise RecoveryRequired(messages.INVALID_JOURNAL_DATA.format(error=exc)) from exc
    path = lock.state_directory / f"journal-{journal.plan.plan_id}.json"
    temporary = None
    try:
        try:
            _state_file(path)
        except FileNotFoundError:
            pass
        with tempfile.NamedTemporaryFile(mode="w+b", dir=lock.state_directory,
                                         prefix=".journal-", suffix=".tmp", delete=False) as stream:
            temporary = Path(stream.name)
            if stream.write(payload) != len(payload):
                raise OSError(messages.INCOMPLETE_WRITE)
            stream.flush()
            os.fsync(stream.fileno())
        lock.check(writing=True)
        os.replace(temporary, path)
        temporary = None
    except (OSError, ValueError, RecoveryRequired) as exc:
        lock._poisoned = True
        message = (messages.OUTCOME_PERSISTENCE_FAILED
                   if outcome else messages.INTENT_PERSISTENCE_FAILED)
        raise PersistenceError(message) from exc
    finally:
        if temporary is not None:
            try:
                temporary.unlink()
            except OSError:
                pass  # An app-owned unpublished temp is never an execution authorization.


def begin_batch(lock: ExecutionLock, plan: OrganizationPlan) -> Journal:
    """Persist a pending batch. Never overwrite previous or unresolved evidence."""
    lock.check(writing=True)
    journals = load_journals(lock)
    _require(isinstance(plan, OrganizationPlan) and plan.root == lock.workspace,
             messages.BATCH_ROOT_MISMATCH)
    _require(not any(item.plan.plan_id == plan.plan_id for item in journals), messages.BATCH_ALREADY_RECORDED)
    _require(all(is_complete(item) for item in journals),
             messages.UNRESOLVED_JOURNAL)
    _require(len(journals) < MAX_JOURNALS, messages.JOURNAL_COUNT_REACHED)
    journal = Journal(plan, tuple(JournalRecord(operation.plan_id) for operation in plan.operations))
    _persist(lock, journal)
    lock._batch_id = plan.plan_id
    lock._attempted = set()
    return journal


def _operation(lock, batch_id, operation_id):
    lock.check(writing=True)
    _identifier(batch_id)
    _identifier(operation_id)
    _require(lock._batch_id == batch_id, messages.INTERRUPTED_BATCH)
    journals = load_journals(lock)
    _require(all(is_complete(journal) for journal in journals if journal.plan.plan_id != batch_id),
             messages.OTHER_UNRESOLVED_BATCH)
    journal = next((item for item in journals if item.plan.plan_id == batch_id), None)
    _require(journal is not None, messages.MISSING_BATCH_JOURNAL)
    _require(journal.resolution is None, messages.RESOLVED_BATCH)
    index = next((i for i, item in enumerate(journal.records) if item.operation_id == operation_id), None)
    _require(index is not None, messages.UNKNOWN_OPERATION)
    _require(all(item.status == "success" for item in journal.records[:index]),
             messages.PREVIOUS_UNFINISHED)
    return journal, index


def record_intent(lock: ExecutionLock, batch_id: str, operation_id: str, *,
                  observations: tuple[PathObservation, ...] | None = None) -> Journal:
    """Persist intent BEFORE an effect. T9 supplies fresh metadata after mkdir.

    Original plan observations can be used only while sufficient. A move into
    a planned folder requires its observed identity, not T6's absent placeholder.
    This function validates evidence shape, not the current filesystem or approval.
    """
    journal, index = _operation(lock, batch_id, operation_id)
    _require(journal.records[index].status == "pending", messages.OPERATION_ALREADY_ATTEMPTED)
    operation = journal.plan.operations[index]
    record = JournalRecord(operation_id, "intent", tuple(observations) if observations is not None else operation.observations)
    updated = replace(journal, records=journal.records[:index] + (record,) + journal.records[index + 1:])
    _persist(lock, updated)
    return updated


def record_outcome(lock: ExecutionLock, batch_id: str, operation_id: str, status: str, *,
                   observations: tuple[PathObservation, ...] = (), message: str = "") -> Journal:
    """Record a reported outcome; failure/uncertainty stops this batch.

    Success requires destination identity evidence, including a newly created
    directory's identity. Failed/uncertain outcomes remain unresolved; neither
    reporting nor inspection clears evidence or permits a retry.
    """
    journal, index = _operation(lock, batch_id, operation_id)
    _require(journal.records[index].status == "intent", messages.NO_DURABLE_INTENT)
    _require(isinstance(status, str) and status in ("success", "failed", "recovery_required"), messages.UNSUPPORTED_OUTCOME)
    lock._attempted.add(operation_id)  # Even an unpublished outcome must remain uncertain.
    record = replace(journal.records[index], status=status, outcome_observations=tuple(observations), message=message)
    updated = replace(journal, records=journal.records[:index] + (record,) + journal.records[index + 1:])
    _persist(lock, updated, outcome=True)
    return updated


def _reason(message):
    _require(isinstance(message, str) and bool(message.strip()) and len(message) <= 2_000,
             messages.INVALID_REASON)


def mark_attempted(lock: ExecutionLock, batch_id: str, operation_id: str) -> None:
    """Call immediately BEFORE the native mutation, even if that call may fail.

    Process-local submission knowledge can prove nonexecution only while this
    executor still owns its lock session. After restart, intent stays uncertain.
    """
    journal, index = _operation(lock, batch_id, operation_id)
    _require(journal.records[index].status == "intent" and operation_id not in lock._attempted,
             messages.UNSUBMITTED_INTENT_REQUIRED)
    lock._attempted.add(operation_id)


def finish_unexecuted(lock: ExecutionLock, batch_id: str, *, message: str) -> Journal:
    """Close only pending/unsubmitted work known to this live executor.

    Keep success, attempted intent and failed/uncertain outcomes unchanged.
    This is not a recovery inference, retry or permission to reuse the plan.
    A persistence failure leaves the preceding journal blocking new execution.
    """
    lock.check(writing=True)
    _reason(message)
    _require(lock._batch_id == batch_id, messages.LIVE_EXECUTOR_REQUIRED)
    journal = next((item for item in load_journals(lock) if item.plan.plan_id == batch_id), None)
    _require(journal is not None and journal.resolution is None, messages.INACTIVE_JOURNAL)
    records = tuple(replace(record, status="not_executed", message=message)
                    if record.status == "pending" or (record.status == "intent"
                        and record.operation_id not in lock._attempted) else record
                    for record in journal.records)
    updated = replace(journal, records=records)
    if updated != journal:
        _persist(lock, updated)
    lock._batch_id = None  # This executor may never resume the stopped batch.
    return updated


def resolve_recovery(
    lock: ExecutionLock, journal: Journal, findings: tuple[RecoveryFinding, ...], *,
    confirmed: bool, message: str, policy: ProtectionPolicy = ProtectionPolicy(),
) -> Journal:
    """Record explicit trusted acknowledgement of an exact recovery review.

    Caller supplies the loaded journal and inspect_recovery findings for this
    batch after user review. Recheck both the record and live metadata under
    the app lock. Acknowledgement retains original uncertainty and all evidence;
    it permits a fresh reviewed plan, never retries/repairs/resumes this batch.
    Unsafe/inaccessible paths must be made inspectable before resolution.
    """
    lock.check(writing=True)
    _require(confirmed is True and isinstance(journal, Journal), messages.RECOVERY_CONFIRMATION_REQUIRED)
    _reason(message)
    _require(lock.workspace == journal.plan.root, messages.RECOVERY_ROOT_MISMATCH)
    current = next((item for item in load_journals(lock) if item.plan.plan_id == journal.plan.plan_id), None)
    _require(current == journal and not is_complete(journal), messages.RECOVERY_JOURNAL_CHANGED)
    fresh = tuple(item for item in inspect_recovery(lock, policy=policy) if item.batch_id == journal.plan.plan_id)
    _require(type(findings) is tuple and bool(fresh) and findings == fresh,
             messages.RECOVERY_FINDINGS_CHANGED)
    updated = replace(journal, resolution=RecoveryResolution(message, fresh))
    _persist(lock, updated)
    if lock._batch_id == journal.plan.plan_id:
        lock._batch_id = None
    return updated


def _current(root, relative, policy):
    """Validate ancestors first; a missing path is absence, never a redirect."""
    try:
        path = validate_path(root, relative, policy=policy)
    except FileNotFoundError:
        return None
    _require(path.relative_to(root).as_posix() == relative, messages.PATH_CHANGED)
    details = _inspect_component(path)
    _require(stat.S_ISREG(details.st_mode) or stat.S_ISDIR(details.st_mode), messages.UNSUPPORTED_OBJECT)
    return details


def _matches(details, expected):
    return (details is not None and (details.st_dev, details.st_ino, details.st_size,
                                    details.st_mtime_ns, details.st_nlink)
            == (expected.device, expected.file_id, expected.size, expected.modified_ns, expected.link_count)
            and stat.S_ISREG(details.st_mode))


def _inspect_operation(operation, record, policy):
    try:
        root = validate_workspace(operation.root, policy=policy)
    except FileNotFoundError:
        # Existing ancestors were validated before the missing component.
        return "uncertain", messages.ROOT_MISSING, (PathObservation(".", False),)
    details = _inspect_component(root)
    _require(root == operation.root, messages.ROOT_PATH_CHANGED)
    observed = {item.relative_path: item for item in record.intent_observations}
    current = {item.relative_path: _current(root, item.relative_path, policy)
               for item in operation.observations if item.relative_path != "."}
    current["."] = details
    destination = current[operation.request.destination]
    parent_name = operation.request.destination.rpartition("/")[0] or "."

    def finding(conclusion, detail):
        evidence = []
        for item in operation.observations:
            relative = item.relative_path
            actual = current[relative]
            parent = current.get(relative.rsplit('/', 1)[0] if '/' in relative else ".") if relative != "." else None
            ancestry = {"parent_device": parent.st_dev if parent else None,
                        "parent_file_id": parent.st_ino if parent else None}
            if actual is None:
                evidence.append(PathObservation(relative, False, **ancestry))
            else:
                evidence.append(PathObservation(
                    relative, True, actual.st_dev, actual.st_ino, actual.st_size,
                    actual.st_mtime_ns, "directory" if stat.S_ISDIR(actual.st_mode) else "file",
                    actual.st_nlink, **ancestry,
                ))
        return conclusion, detail, tuple(evidence)

    if (details.st_dev, details.st_ino) != operation.root_identity:
        return finding("uncertain", messages.ROOT_IDENTITY_CHANGED)
    # Every recorded ancestor matters, even when the immediate parent survives.
    parts = operation.request.destination.split("/")
    for depth in range(1, len(parts)):
        relative = "/".join(parts[:depth])
        ancestor, expected = current[relative], observed[relative]
        if not (ancestor is not None and stat.S_ISDIR(ancestor.st_mode)
                and (ancestor.st_dev, ancestor.st_ino) == (expected.device, expected.file_id)):
            return finding("uncertain", messages.DESTINATION_PARENT_CHANGED)
    if operation.request.action == "mkdir":
        if destination is None:
            return finding("directory_absent", messages.DIRECTORY_ABSENT)
        return finding("uncertain", messages.UNATTRIBUTED_CREATION)
    parent = current[parent_name]
    expected_parent = observed[parent_name]
    if not (parent is not None and stat.S_ISDIR(parent.st_mode)
            and (parent.st_dev, parent.st_ino) == (expected_parent.device, expected_parent.file_id)):
        return finding("uncertain", messages.DESTINATION_PARENT_CHANGED)
    source = current[operation.request.source]
    if source is not None and destination is not None:
        return finding("both_present", messages.BOTH_PRESENT)
    if source is None and destination is None:
        return finding("neither_present", messages.NEITHER_PRESENT)
    expected = observed[operation.request.source]
    if not _matches(source if source is not None else destination, expected):
        return finding("identity_mismatch", messages.FILE_IDENTITY_MISMATCH)
    if source is not None:
        return finding("source_only", messages.SOURCE_ONLY)
    return finding("destination_only", messages.DESTINATION_ONLY)


def inspect_recovery(lock: ExecutionLock, *, policy: ProtectionPolicy = ProtectionPolicy()) -> tuple[RecoveryFinding, ...]:
    """Inspect unfinished evidence using metadata only, without changing state.

    Findings are observations, never authorization, automatic repair or proof
    against hostile concurrent changes. Corrupt/inaccessible journals raise
    RecoveryRequired; inaccessible/redirected managed paths yield uncertainty.
    """
    findings = []
    for journal in load_journals(lock):
        if journal.resolution is not None:
            continue
        for operation, record in zip(journal.plan.operations, journal.records):
            if record.status in _TERMINAL:
                continue
            observations = ()
            if record.status == "pending":
                conclusion, detail = "not_started", messages.NOT_STARTED
            else:
                try:
                    conclusion, detail, observations = _inspect_operation(operation, record, policy)
                except (OSError, ValueError, RecoveryRequired) as exc:
                    conclusion, detail = "uncertain", str(exc)
            findings.append(RecoveryFinding(journal.plan.plan_id, operation.plan_id, conclusion, detail, observations))
    return tuple(findings)
