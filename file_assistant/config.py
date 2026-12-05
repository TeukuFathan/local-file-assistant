"""Persistence for the explicitly selected workspace and simple preferences."""

import json
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path

from .workspace import validate_workspace
from .protection import ProtectionPolicy


@dataclass(frozen=True)
class AppConfig:
    workspace: Path | None = None
    protected_folders: tuple[Path, ...] = ()
    protection_revision: str = ""

    @property
    def policy(self) -> ProtectionPolicy:
        return ProtectionPolicy(self.protected_folders, self.protection_revision)


def default_config_path() -> Path:
    """Return the app-local configuration path, without creating directories."""
    local_app_data = os.environ.get("LOCALAPPDATA")
    if not local_app_data:
        raise OSError("LOCALAPPDATA is not available; provide a config path explicitly.")
    return Path(local_app_data) / "FileAssistant" / "config.json"


def _validate_selected_root(root: Path, config_path: Path) -> Path:
    """Apply shared root policy and keep managed content separate from app state."""
    canonical_root = validate_workspace(root)
    # The state directory may not exist on first save. Resolve existing ancestors
    # and compare components, not string prefixes, before creating anything.
    state_directory = config_path.parent.resolve(strict=False)
    if (state_directory.is_relative_to(canonical_root)
            or canonical_root.is_relative_to(state_directory)):
        raise ValueError("Workspace must not overlap application state.")
    return canonical_root


def load_config(config_path: Path | None = None, *, strict: bool = False) -> AppConfig:
    """Strict application callers never reset an unreadable protection policy.

    Legacy non-strict callers retain the no-workspace fallback. A missing file
    is a first launch; a corrupt/unreadable existing file blocks trusted services.
    """
    path = config_path if config_path is not None else default_config_path()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("Configuration must be a JSON object.")
        raw_folders = data.get("protected_folders", [])
        if (not isinstance(raw_folders, list)
                or any(not isinstance(item, str) or not item for item in raw_folders)):
            raise ValueError("Invalid protected-folder settings; repair configuration before organizing.")
        policy = ProtectionPolicy(tuple(Path(item) for item in raw_folders),
                                  data.get("protection_revision", ""))
    except FileNotFoundError:
        return AppConfig()
    except (OSError, UnicodeError, ValueError) as exc:
        if strict:
            raise ValueError(f"Cannot load protection settings; organization blocked: {exc}") from exc
        return AppConfig()
    root = None
    raw_root = data.get("workspace")
    if isinstance(raw_root, str) and raw_root:
        try:
            root = _validate_selected_root(Path(raw_root), path)
            policy.check_root(root)
        except (OSError, ValueError):
            root = None
    return AppConfig(root, policy.protected_folders, policy.revision)


def save_config(config: AppConfig, config_path: Path | None = None) -> None:
    """Atomically persist config without creating or changing a workspace."""
    path = config_path if config_path is not None else default_config_path()
    policy = config.policy
    root = (
        _validate_selected_root(config.workspace, path)
        if config.workspace is not None
        else None
    )
    if root is not None:
        policy.check_root(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(
        {"workspace": str(root) if root is not None else None,
         "protected_folders": [str(folder) for folder in policy.protected_folders],
         "protection_revision": policy.revision},
        ensure_ascii=False,
        indent=2,
    ) + "\n"
    temporary_name = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent,
            prefix=f".{path.name}.", suffix=".tmp", delete=False,
        ) as temporary:
            temporary_name = temporary.name
            temporary.write(payload)
            temporary.flush()
            os.fsync(temporary.fileno())
        os.replace(temporary_name, path)
    finally:
        if temporary_name is not None:
            try:
                os.unlink(temporary_name)
            except FileNotFoundError:
                pass
