"""Small UI-session records; none confers execution or approval authority."""

from dataclasses import dataclass
from threading import Lock

from ...models import RejectedMove
from ..formatting import bounded_text


DEFAULT_MODEL = "qwen3.5:9b"


_PROCESSING_LABELS = {
    "scan": "Scanning filenames...",
    "scan_check": "Checking scanned filenames...",
    "model": "Waiting for local Ollama...",
    "model_check": "Checking local model...",
    "model_wait": "Waiting for Ollama's reply...",
    "response_check": "Checking Ollama's response...",
    "validate": "Validating suggestion...",
    "plan": "Preparing move review...",
    "folder": "Checking selected folder...",
    "recovery": "Checking earlier operations...",
    "apply": "Applying confirmed moves...",
}


class ProcessingActivity:
    """One thread-safe activity label; no model prose, history or authority."""

    def __init__(self):
        self._lock = Lock()
        self._active = False
        self._text = ""

    def start(self):
        with self._lock:
            self._active, self._text = True, "Processing..."

    def finish(self):
        with self._lock:
            self._active, self._text = False, ""

    def set_stage(self, stage):
        label = _PROCESSING_LABELS.get(stage)
        if label is not None:
            with self._lock:
                if self._active:
                    self._text = label

    def snapshot(self):
        with self._lock:
            return self._active, self._text


@dataclass(frozen=True)
class LastOrganization:
    """At most 16 KiB of read-only text, never a scan, plan or approval handle."""

    proposal: str
    outcome: str

    def __post_init__(self):
        object.__setattr__(self, "proposal", bounded_text(self.proposal))
        object.__setattr__(self, "outcome", bounded_text(self.outcome))


@dataclass
class ReviewCard:
    plan: object
    proposal: dict
    selected: tuple[str, ...]
    status: str = "Current"
    explanation: str = ""
    rejected: tuple[RejectedMove, ...] = ()
    selection_dirty: bool = False  # Local draft; requires validation before confirmation.
