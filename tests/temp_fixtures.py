"""Disposable managed folders outside automatically protected AppData."""
import tempfile
from pathlib import Path


def TemporaryDirectory(*args, **kwargs):
    if "dir" not in kwargs:
        base = Path(__file__).resolve().parents[1] / ".test-tmp"
        base.mkdir(exist_ok=True)
        kwargs["dir"] = base
    return tempfile.TemporaryDirectory(*args, **kwargs)
