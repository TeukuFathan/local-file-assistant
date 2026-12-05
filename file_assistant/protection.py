"""Mandatory Windows protection plus immutable, app-controlled exclusions.

This prevents accidental misuse; it is not an OS sandbox. Known-folder IDs:
https://learn.microsoft.com/en-us/windows/win32/shell/knownfolderid
"""

import ctypes
import os
import stat
from ctypes import wintypes
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from uuid import UUID


# Windows resolves installation/redirection choices; never guess C:/Windows.
_KNOWN_FOLDERS = (
    ("Windows", "F38BF404-1D43-42F2-9305-67DE0B28FC23"),
    ("Program Files", "905E63B6-C1BF-494E-B29C-65B732D3D21A"),
    ("Program Files x86", "7C5A40EF-A0FB-4BFC-874A-C0F2E0B9FA8E"),
    ("Program Files x64", "6D809377-6AF0-444B-8957-A3773F02200E"),
    ("ProgramData", "62AB5D82-FDC1-4DC3-A9DD-070D1D495D97"),
    ("Local AppData", "F1B32785-6FBA-4FCF-9D55-7B8E7F157091"),
    ("Roaming AppData", "3EB685DB-65F9-4CF6-A03A-E3EF65729F3D"),
    ("LocalLow AppData", "A520A1A4-1780-4FF6-BD18-167343C5AF16"),
)


def _known_folder(identifier: str) -> Path:
    shell = ctypes.WinDLL("shell32", use_last_error=True)
    ole = ctypes.WinDLL("ole32", use_last_error=True)
    get_path = shell.SHGetKnownFolderPath
    get_path.argtypes = [ctypes.c_void_p, wintypes.DWORD, wintypes.HANDLE,
                        ctypes.POINTER(ctypes.c_void_p)]
    get_path.restype = ctypes.c_long
    ole.CoTaskMemFree.argtypes = [ctypes.c_void_p]
    ole.CoTaskMemFree.restype = None
    guid = (ctypes.c_byte * 16).from_buffer_copy(UUID(identifier).bytes_le)
    pointer = ctypes.c_void_p()
    try:
        # DONT_VERIFY avoids creating/accessing a missing known folder.
        result = get_path(ctypes.byref(guid), 0x4000, None, ctypes.byref(pointer))
        if result != 0 or not pointer.value:
            raise OSError(f"Windows known-folder discovery failed (HRESULT {result:#x}).")
        path = Path(ctypes.wstring_at(pointer))
        if not path.is_absolute():
            raise OSError("Windows returned a non-absolute protected location.")
        return path
    finally:
        if pointer.value:
            ole.CoTaskMemFree(pointer)


@lru_cache(maxsize=1)
def system_protected_folders() -> tuple[Path, ...]:
    """Resolve once per process; failed discovery is never cached or ignored."""
    # X64 Program Files cannot be discovered with this API in a 32-bit process.
    if os.name != "nt" or ctypes.sizeof(ctypes.c_void_p) != 8:
        raise OSError("Windows protection requires 64-bit Windows and 64-bit Python.")
    paths = []
    for label, identifier in _KNOWN_FOLDERS:
        try:
            raw = _known_folder(identifier)
            paths.extend((raw, raw.resolve(strict=False)))
        except (OSError, ValueError) as exc:
            raise OSError(f"Cannot establish protection for {label}: {exc}") from exc
    return tuple(dict.fromkeys(paths))


def hidden_or_system(details) -> bool:
    """Windows attributes, not a dot-prefix naming convention."""
    return bool(getattr(details, "st_file_attributes", 0) &
                (stat.FILE_ATTRIBUTE_HIDDEN | stat.FILE_ATTRIBUTE_SYSTEM))


def check_attributes(path: Path, details) -> None:
    if hidden_or_system(details):
        raise ValueError(f"Hidden or system path is protected: {path}")


def _within(path: Path, parent: Path) -> bool:
    # WindowsPath compares components case-insensitively, including missing paths.
    return path.is_relative_to(parent)


@dataclass(frozen=True)
class ProtectionPolicy:
    protected_folders: tuple[Path, ...] = ()
    revision: str = ""

    def __post_init__(self):
        if not isinstance(self.revision, str):
            raise ValueError("Invalid protection settings revision.")
        if not isinstance(self.protected_folders, tuple):
            raise ValueError("Protected folders must be an explicit tuple of paths.")
        normalized = []
        for path in self.protected_folders:
            path = Path(path)
            if not path.is_absolute() or len(path.drive) != 2 or ".." in path.parts:
                raise ValueError("Protected folders must be absolute local drive paths without traversal.")
            # Keep absent exclusions effective. Inspect existing ancestors without
            # accepting redirects; a junction must not redirect an exclusion.
            from .workspace import _inspect_component, _validate_windows_component
            for part in path.parts[1:]:
                _validate_windows_component(part)
            for component in (*reversed(path.parents), path):
                try:
                    _inspect_component(component)
                except FileNotFoundError:
                    break
            normalized.append(path.resolve(strict=False))
        object.__setattr__(self, "protected_folders", tuple(sorted(set(normalized), key=str)))

    def excludes(self, path: Path) -> bool:
        return any(_within(path, folder) for folder in self.protected_folders)

    def check_path(self, path: Path) -> None:
        for folder in (*system_protected_folders(), *self.protected_folders):
            if _within(path, folder):
                raise ValueError(f"Protected location cannot be organized: {folder}")

    def check_root(self, root: Path) -> None:
        root = Path(os.path.abspath(root))
        if root == Path(root.anchor):
            raise ValueError("Choose a specific folder; whole-drive roots are protected.")
        self.check_path(root)
        for folder in system_protected_folders():
            if _within(folder, root):
                raise ValueError(f"Selected folder contains a protected Windows/application location: {folder}")
