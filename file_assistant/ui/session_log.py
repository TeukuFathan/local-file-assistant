"""Bounded session-only transcripts; no files, plans or approval capabilities."""

from collections import deque
from dataclasses import dataclass

from .formatting import plan_summary, rejection_summary

MAX_SAVED_CHATS = 10
MAX_CHAT_BYTES = 64 * 1024
_TRUNCATED = "[Earlier conversation text omitted to fit the session log limit.]\n"


@dataclass(frozen=True)
class SavedChat:
    folder: str
    text: str


class SessionChatLog:
    def __init__(self):
        self._entries = deque(maxlen=MAX_SAVED_CHATS)

    @property
    def entries(self):
        return tuple(self._entries)

    def capture(self, folder, timeline):
        """Retain display text only. Old review objects must never be recoverable."""
        if len(timeline) <= 1:
            return
        raw = b""
        truncated = False
        for kind, value in timeline:
            if kind == "message":
                role, text = value
                text = f"{role}\n{text}"
            else:
                pending = (f"Unvalidated checkbox selection (file IDs): {', '.join(value.selected) or 'None'}\n"
                           "The following is the last validated proposal, before these checkbox changes.\n"
                           if value.selection_dirty else "")
                text = pending + (f"Move review ({value.status}; archived, not executable)\n"
                        f"{value.explanation}\n{plan_summary(value.plan)}\n"
                        f"{rejection_summary(value.rejected)}")
            raw += (text + "\n\n").encode("utf-8", errors="replace")
            limit = MAX_CHAT_BYTES - len(_TRUNCATED.encode("utf-8"))
            if len(raw) > limit:
                raw, truncated = raw[-limit:], True
        text = (_TRUNCATED if truncated else "") + raw.decode("utf-8", errors="ignore")
        self._entries.append(SavedChat(str(folder), text))

    def clear(self):
        self._entries.clear()
