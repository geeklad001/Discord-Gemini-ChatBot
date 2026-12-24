"""Short, scoped chat snapshots for offline feedback triage only."""
import json
import time
from collections import deque
from contextvars import ContextVar
from dataclasses import dataclass
from threading import Lock

from core.image_status import ImageTrace


@dataclass
class TurnLog:
    model: str = ""
    backend: str = ""
    ocr: str = "not_run"
    reply_url: str = ""
    image_url: str = ""
    prior_question: str = ""


current_turn: ContextVar[TurnLog | None] = ContextVar("feedback_turn", default=None)
_recent = deque(maxlen=256)
_lock = Lock()


def note_sent_message(sent):
    turn = current_turn.get()
    url = getattr(sent, "jump_url", None)
    if turn and not turn.reply_url and isinstance(url, str):
        turn.reply_url = url


def remember_turn(db_path, message, turn: TurnLog, images: ImageTrace, evidence, reply: str):
    user = getattr(message.author, "id", None)
    channel = getattr(message.channel, "id", None)
    if not isinstance(user, int) or not isinstance(channel, int) or not reply:
        return
    snapshot = {
        "question_url": str(getattr(message, "jump_url", "") or "")[:200],
        "reply_url": turn.reply_url[:200], "image_url": turn.image_url[:200],
        "question": str(getattr(message, "clean_content", "") or "")[:1500],
        "answer": reply[:3000], "ocr": turn.ocr,
        "model": turn.model[:128], "backend": "local" if turn.model.startswith("local:") else turn.backend[:32],
        "wiki": list(evidence.entries)[:32],
        "images": [dict(width=e.width, height=e.height, status=e.status, reason=e.reason[:120],
                        cached=e.cached) for e in images.events[:10]],
    }
    with _lock:
        _recent.append((time.monotonic(), (str(db_path), channel, user), snapshot))


def recent_diagnostics(db_path, channel: int, user: int) -> str:
    if not channel or not user:
        return ""
    key = (str(db_path), channel, user)
    cutoff = time.monotonic() - 1800
    with _lock:
        while _recent and _recent[0][0] < cutoff:
            _recent.popleft()
        rows = [snapshot for _, scope, snapshot in _recent if scope == key][-3:]
    return json.dumps(rows, ensure_ascii=False) if rows else ""
