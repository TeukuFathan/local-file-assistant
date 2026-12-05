import os
import stat
from pathlib import Path, PureWindowsPath

from .protection import ProtectionPolicy, check_attributes

# Define the sandbox directory
SANDBOX_DIR = Path("C:/AssistantSandbox")


class DestinationConflictError(FileExistsError):
    """An occupied validated target, with relative context for inert UI feedback."""

    def __init__(self, destination: Path, relative_destination: str, *, reason: str | None = None):
        super().__init__(f"{reason or 'Destination already exists'}: {destination}")
        self.relative_destination = relative_destination
        self.reason = reason or "Destination already exists; overwriting is not allowed."


def check_sandbox(directory_path: Path) -> bool:
    """
    Check whether the supplied path exists and is a directory
    """
    return directory_path.exists() and directory_path.is_dir()


def _validate_windows_component(part: str) -> None:
    """Reject names that Windows treats as invalid or special devices."""
    base = part.split(".", 1)[0].rstrip(" ").casefold()
    device_name = base in {"con", "prn", "aux", "nul", "conin$", "conout$"}
    device_name |= (
        len(base) == 4
        and base[:3] in {"com", "lpt"}
        and base[3] in "123456789¹²³"
    )
    if len(part.encode("utf-16-le")) > 510:
        raise ValueError("Windows path component is too long.")
    if (
        part.endswith((".", " "))
        or any(ord(character) < 32 or character in '<>:"|?*' for character in part)
        or device_name
    ):
        raise ValueError(f"Invalid Windows path component: {part!r}")


def destination_components(value: str, *, max_depth: int = 3) -> tuple[str, ...]:
    """Parse canonical root-relative destinations before Path normalizes them."""
    if not isinstance(value, str) or not value or "\\" in value:
        raise ValueError("Destination must use nonempty root-relative folder names separated by '/'.")
    windows = PureWindowsPath(value)
    if windows.drive or windows.root:
        raise ValueError("Destination must be relative; rooted and drive paths are not allowed.")
    parts = tuple(value.split("/"))
    if len(parts) > max_depth:
        raise ValueError(f"Destination allows at most {max_depth} components.")
    if any(part in {"", ".", ".."} for part in parts):
        raise ValueError("Empty, dot and parent traversal components are not allowed.")
    for part in parts:
        _validate_windows_component(part)
    if parts[0].casefold() == "trash":
        raise ValueError("Trash is reserved")
    return parts


def _inspect_component(component: Path) -> os.stat_result:
    """Inspect a path entry without accepting a filesystem redirect."""
    if component.is_symlink():
        raise ValueError("Symbolic links are not allowed.")
    if component.is_junction():
        raise ValueError("Junctions are not allowed.")
    details = component.lstat()
    attributes = getattr(details, "st_file_attributes", 0)
    if attributes & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0):
        raise ValueError("Reparse points are not allowed.")
    return details


def validate_workspace(root: Path, *, policy: ProtectionPolicy = ProtectionPolicy()) -> Path:
    """Return a canonical existing drive-letter directory without redirects.

    Drive-letter syntax does not certify fixed NTFS storage or exclude cloud
    providers. Validation cannot prevent concurrent path substitution.
    """
    if not root.is_absolute():
        raise ValueError("Workspace must be absolute.")
    if os.name == "nt" and not (
        len(root.drive) == 2 and root.drive[0].isalpha() and root.drive[1] == ":"
    ):
        raise ValueError("Workspace must be on a local drive.")

    policy.check_root(root)

    for part in root.parts[1:]:
        if part != "..":
            _validate_windows_component(part)

    # Inspect from the volume root down, before any operation follows a redirect.
    for component in (*reversed(root.parents), root):
        details = _inspect_component(component)
        if component != Path(component.anchor):
            check_attributes(component, details)

    if not stat.S_ISDIR(details.st_mode):
        raise NotADirectoryError(f"Workspace is not a directory: {root}")

    canonical = root.resolve(strict=True)
    policy.check_root(canonical)
    return canonical


def validate_path(workspace: Path, user_path: str, *, policy: ProtectionPolicy = ProtectionPolicy()) -> Path:
    """Return a canonical existing path within a validated workspace.

    Callers must revalidate before use; concurrent substitution remains possible.
    """
    if user_path == "":
        raise ValueError("User path must not be empty.")
    path_object = Path(user_path)

    if path_object.drive or path_object.root:
        raise ValueError("Path must be relative.")

    if ".." in path_object.parts:
        raise ValueError("Parent traversal is not allowed.")

    for part in path_object.parts:
        _validate_windows_component(part)
    if path_object.parts and path_object.parts[0].casefold() == "trash":
        raise ValueError("Trash is reserved")

    canonical_root = validate_workspace(workspace, policy=policy)
    candidate = workspace / user_path
    policy.check_path(candidate)

    current = workspace
    for part in path_object.parts:
        current = current / part
        check_attributes(current, _inspect_component(current))

    canonical_path = candidate.resolve(strict=True)
    try:
        relative = canonical_path.relative_to(canonical_root)
    except ValueError as exc:
        raise ValueError("Path resolves outside the workspace.") from exc
    if relative.parts and relative.parts[0].casefold() == "trash":
        raise ValueError("Trash is reserved")
    policy.check_path(canonical_path)
    return canonical_path


def validate_destination(
    workspace: Path, user_path: str, *, planned_folder: str | None = None,
    planned_folders: tuple[str, ...] | None = None,
    policy: ProtectionPolicy = ProtectionPolicy(),
) -> Path:
    """Validate an absent destination without creating or reserving it.

    Normally the parent must exist. An explicitly supplied planned_folder is
    one absent child of the root, and user_path must name a file directly in
    that folder. An occupied planned folder requires fresh validation without
    this option. The caller supplies reviewed intent; this option does not
    confer execution authorization. validate_path remains existing-only.

    For bounded nested targets, planned_folders explicitly lists every absent
    ancestor (canonical '/' paths, at most three levels). Existing ancestors
    remain existing-only; listed ancestors must still be absent. No future
    object is resolved or assigned an identity. The singular option retains
    its original one-new-root-child contract for existing callers.

    Later execution must revalidate root/parent identity, destination absence,
    and source identity, type, size, timestamps and link count. Returning a
    Path does not prevent concurrent substitution or authorize an overwrite.
    """
    # Reject excluded destinations before querying them, including missing chains.
    policy.check_path(workspace / user_path)
    if planned_folders is not None:
        if planned_folder is not None or not isinstance(planned_folders, tuple):
            raise ValueError("Supply one explicit planned ancestor collection.")
        parts = destination_components(user_path, max_depth=4)
        ancestors = {"/".join(parts[:index]) for index in range(1, len(parts))}
        if len(planned_folders) != len(set(planned_folders)):
            raise ValueError("Duplicate planned ancestor.")
        for folder in planned_folders:
            destination_components(folder)
            if folder not in ancestors:
                raise ValueError("Planned folder must be an ancestor of this destination.")
        root = validate_workspace(workspace, policy=policy)
        current = root
        for index, part in enumerate(parts[:-1], 1):
            relative = "/".join(parts[:index])
            if relative in planned_folders:
                current = validate_destination(root, relative, policy=policy, planned_folders=tuple(
                    folder for folder in planned_folders if folder in {
                        "/".join(parts[:depth]) for depth in range(1, index)
                    }
                ))
            else:
                current = validate_path(root, relative, policy=policy)
                if not stat.S_ISDIR(_inspect_component(current).st_mode):
                    raise NotADirectoryError(f"Destination parent is not a directory: {current}")
        destination = current / parts[-1]
        if len(str(destination).encode("utf-16-le")) > 65520:
            raise ValueError("Destination path is too long.")
        # A missing explicit parent is still absent, never resolved as existing.
        if "/".join(parts[:-1]) not in planned_folders:
            return validate_destination(root, destination.relative_to(root).as_posix(), policy=policy)
        return destination

    if user_path == "":
        raise ValueError("User path must not be empty.")
    # Inspect raw components before Path can normalize dots/repeated separators.
    if any(part in {"", ".", ".."} for part in user_path.replace("\\", "/").split("/")):
        raise ValueError("Destination must name a new child without empty, dot or traversal components.")
    path_object = Path(user_path)
    if path_object.drive or path_object.root:
        raise ValueError("Path must be relative.")
    if ".." in path_object.parts:
        raise ValueError("Parent traversal is not allowed.")
    for part in path_object.parts:
        _validate_windows_component(part)
    if path_object.parts[0].casefold() == "trash":
        raise ValueError("Trash is reserved")

    if planned_folder is not None:
        if (planned_folder in {"", ".", ".."}
                or any(separator in planned_folder for separator in "/\\")):
            raise ValueError("Planned folder must be one new root child.")
        _validate_windows_component(planned_folder)
        if (len(path_object.parts) != 2
                or path_object.parts[0].casefold() != planned_folder.casefold()):
            raise ValueError("Destination must be directly inside the planned folder.")
        # Validate the proposed folder itself against the existing root. Do not
        # resolve the missing folder/file or relax existing-path validation.
        folder = validate_destination(workspace, planned_folder, policy=policy)
        return folder / path_object.name

    parent = validate_path(workspace, str(path_object.parent), policy=policy)
    if not stat.S_ISDIR(_inspect_component(parent).st_mode):
        raise NotADirectoryError(f"Destination parent is not a directory: {parent}")
    destination = parent / path_object.name
    try:
        destination.lstat()
    except FileNotFoundError:
        pass
    else:
        raise DestinationConflictError(destination, path_object.as_posix())
    # Refuse case variants even on directories with case-sensitive lookup.
    if any(child.name.casefold() == path_object.name.casefold()
           for child in parent.iterdir()):
        raise DestinationConflictError(destination, path_object.as_posix())
    return destination
