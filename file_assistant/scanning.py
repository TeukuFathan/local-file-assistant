"""Bounded, nonrecursive filesystem metadata scans; no user-file content reads.

Inaccessible/unsafe entries make a scan incomplete. Known child links are
skipped without traversal and reported separately. Top-level Trash, user exclusions
and hidden/system entries are omitted by policy. Observations never authorize execution.
"""

import json
import os
import stat
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from . import operation_messages as messages
from .protection import ProtectionPolicy, hidden_or_system
from .models import Entry, PathObservation, ScanResult
from .workspace import _inspect_component, validate_path, validate_workspace


# Count every enumerated entry, including folders, exclusions and errors.
MAX_SCAN_ENTRIES = 1_000
MAX_MANIFEST_BYTES = 256 * 1024


class IncompleteScanError(ValueError):
    """Rejected scan evidence with bounded, inert diagnostic details."""

    def __init__(self, result: ScanResult):
        lines = [messages.INCOMPLETE_MANIFEST]
        if result.cancelled:
            lines.append(messages.SCAN_CANCELLED)
        # Preserve scanner reasons without overwhelming the chat on large folders.
        lines.extend(f"- {error}" for error in result.errors[:10])
        if len(result.errors) > 10:
            lines.append(messages.SCAN_ERRORS_OMITTED.format(count=len(result.errors) - 10))
        super().__init__("\n".join(lines))


@dataclass(frozen=True)
class ManifestFile:
    file_id: str
    filename: str
    extension: str


@dataclass(frozen=True)
class ScanSnapshot:
    """Local metadata and opaque IDs, kept separate from the inference manifest.

    File IDs are scoped to scan_id and assigned in deterministic filename order.
    Observations include the scanned root and safe immediate children. They are
    observations at scan time, not authorization or an atomic filesystem snapshot.
    """

    scan_id: str
    root: Path | None
    result: ScanResult
    files: tuple[ManifestFile, ...]
    folders: tuple[str, ...]
    observations: tuple[PathObservation, ...]
    policy: ProtectionPolicy = ProtectionPolicy()

    def manifest(self) -> dict:
        """Return only inference fields; partial scans must not supply proposals."""
        if self.result.errors or self.result.cancelled:
            raise IncompleteScanError(self.result)
        return {
            "files": [
                {"file_id": item.file_id, "filename": item.filename,
                 "extension": item.extension}
                for item in self.files
            ],
            "destination_folders": list(self.folders),
        }


def _positive_limit(value: int, name: str) -> None:
    if type(value) is not int or value < 1:
        raise ValueError(messages.INVALID_LIMIT.format(name=name))


def _observe(
    relative_path: str, details: os.stat_result,
    parent: os.stat_result | None = None,
) -> PathObservation:
    return PathObservation(
        relative_path=relative_path, present=True,
        device=details.st_dev, file_id=details.st_ino, size=details.st_size,
        modified_ns=details.st_mtime_ns,
        kind="directory" if stat.S_ISDIR(details.st_mode) else "file",
        link_count=details.st_nlink,
        parent_device=parent.st_dev if parent else None,
        parent_file_id=parent.st_ino if parent else None,
    )


def _read_directory(
    workspace: Path, user_path: str, max_entries: int, policy: ProtectionPolicy,
) -> tuple[Path | None, ScanResult, tuple[PathObservation, ...]]:
    _positive_limit(max_entries, "max_entries")
    root = None
    entries = []
    observations = []
    errors = []
    skipped_links = []
    try:
        root = validate_workspace(workspace, policy=policy)
        directory = validate_path(root, user_path, policy=policy)
        parent_details = _inspect_component(directory)
        if not stat.S_ISDIR(parent_details.st_mode):
            raise NotADirectoryError(messages.NOT_DIRECTORY.format(path=user_path))
        observations.append(_observe(directory.relative_to(root).as_posix(), parent_details))

        with os.scandir(directory) as children:
            for count, child in enumerate(children, start=1):
                if count > max_entries:
                    errors.append(messages.ENTRY_LIMIT.format(limit=max_entries))
                    break
                candidate = directory / child.name
                relative = candidate.relative_to(root).as_posix()
                if directory == root and child.name.casefold() == "trash":
                    continue
                if policy.excludes(candidate):
                    continue
                try:
                    # Classify only the entry itself. Never resolve a skipped link.
                    details = candidate.lstat()
                    if stat.S_ISLNK(details.st_mode) or getattr(details, "st_reparse_tag", 0) in (
                        stat.IO_REPARSE_TAG_SYMLINK, stat.IO_REPARSE_TAG_MOUNT_POINT,
                    ):
                        skipped_links.append(relative)
                        continue
                    # Unknown reparse objects and links appearing after classification
                    # still fail closed through the unchanged strict validator.
                    details = _inspect_component(candidate)
                    if hidden_or_system(details):
                        continue
                    if not (stat.S_ISREG(details.st_mode) or stat.S_ISDIR(details.st_mode)):
                        raise ValueError(messages.UNSUPPORTED_OBJECT)
                    canonical = validate_path(root, relative, policy=policy)
                    if canonical.parent != directory:
                        raise ValueError(messages.CHANGED_CHILD)
                    details = _inspect_component(canonical)
                    if hidden_or_system(details):
                        continue
                    if not (stat.S_ISREG(details.st_mode) or stat.S_ISDIR(details.st_mode)):
                        raise ValueError(messages.UNSUPPORTED_OBJECT)
                    relative = canonical.relative_to(root).as_posix()
                    observed = _observe(relative, details, parent_details)
                    entries.append(Entry(relative, observed.kind))
                    observations.append(observed)
                except (OSError, ValueError) as exc:
                    errors.append(messages.PATH_ERROR.format(path=relative, error=exc))
    except (OSError, ValueError) as exc:
        errors.append(messages.PATH_ERROR.format(path=user_path, error=exc))

    entries.sort(key=lambda item: (item.relative_path.casefold(), item.relative_path))
    observations.sort(key=lambda item: (item.relative_path.casefold(), item.relative_path))
    skipped_links.sort(key=lambda name: (name.casefold(), name))
    return root, ScanResult(tuple(entries), tuple(sorted(errors)), False, tuple(skipped_links)), tuple(observations)


def list_entries(
    workspace: Path, user_path: str = ".", *, max_entries: int = MAX_SCAN_ENTRIES,
    policy: ProtectionPolicy = ProtectionPolicy(),
) -> ScanResult:
    """List safe immediate children in stable casefolded relative-path order.

    Errors describe incomplete results, including an inaccessible directory or
    entry, disappearing files, invalid paths and unsupported objects. Known
    child links are skipped; redirects in the selected directory remain errors.
    An invalid root never falls back to a different directory.
    """
    return _read_directory(workspace, user_path, max_entries, policy)[1]


def search_names(
    workspace: Path, query: str, user_path: str = ".", *,
    max_entries: int = MAX_SCAN_ENTRIES,
    policy: ProtectionPolicy = ProtectionPolicy(),
) -> ScanResult:
    """Match casefolded filename fragments among immediate files/directories.

    An empty query matches every eligible child. Search retains all scan errors,
    even when the inaccessible entry might not have matched the query.
    """
    if not isinstance(query, str):
        raise ValueError(messages.INVALID_SEARCH_QUERY)
    result = list_entries(workspace, user_path, max_entries=max_entries, policy=policy)
    entries = tuple(item for item in result.entries
                    if query.casefold() in Path(item.relative_path).name.casefold())
    return ScanResult(entries, result.errors, result.cancelled, result.skipped_links)


def scan_files(
    workspace: Path, *, max_entries: int = MAX_SCAN_ENTRIES,
    max_manifest_bytes: int = MAX_MANIFEST_BYTES,
    policy: ProtectionPolicy = ProtectionPolicy(),
) -> ScanSnapshot:
    """Capture eligible root files and safe child folder names for later review.

    Defaults allow at most 1,000 enumerated entries and a 256 KiB manifest,
    measured as UTF-8 json.dumps(..., ensure_ascii=True). Partial/oversized scans
    retain diagnostics but cannot produce a manifest. Multiply-linked files are
    excluded from move proposals. No source contents are opened or hashed.
    """
    _positive_limit(max_manifest_bytes, "max_manifest_bytes")
    root, result, observations = _read_directory(workspace, ".", max_entries, policy)
    by_path = {item.relative_path: item for item in observations}
    files = []
    folders = []
    entries = []
    errors = list(result.errors)
    for entry in result.entries:
        if entry.kind == "directory":
            folders.append(entry.relative_path)
        else:
            if by_path[entry.relative_path].link_count != 1:
                errors.append(messages.SCAN_HARD_LINKS.format(path=entry.relative_path))
                continue
            files.append(ManifestFile(f"f{len(files) + 1}", entry.relative_path,
                                      Path(entry.relative_path).suffix))
        entries.append(entry)
    result = ScanResult(tuple(entries), tuple(sorted(errors)), result.cancelled, result.skipped_links)
    snapshot = ScanSnapshot(uuid4().hex, root, result, tuple(files), tuple(folders), observations, policy)
    if not result.errors:
        size = len(json.dumps(snapshot.manifest(), ensure_ascii=True).encode("utf-8"))
        if size > max_manifest_bytes:
            result = ScanResult(result.entries, (messages.MANIFEST_LIMIT.format(limit=max_manifest_bytes),),
                                result.cancelled, result.skipped_links)
            snapshot = ScanSnapshot(snapshot.scan_id, root, result, snapshot.files,
                                    snapshot.folders, observations, policy)
    return snapshot
