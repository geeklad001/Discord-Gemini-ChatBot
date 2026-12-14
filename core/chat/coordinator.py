"""Per-channel serialization lock and same-user-only message debounce coordinator."""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from typing import Awaitable, Callable, Optional

import discord

from core.config import BotSettings

_CHANNEL_LOCKS: dict[int, asyncio.Lock] = {}


def get_channel_chat_lock(channel_id: int) -> asyncio.Lock:
    """Return a shared asyncio.Lock serializing LLM turns and DM continuations in a channel."""
    cid = int(channel_id or 0)
    lock = _CHANNEL_LOCKS.get(cid)
    if lock is None:
        lock = asyncio.Lock()
        _CHANNEL_LOCKS[cid] = lock
    return lock


def resolve_lock_channel_id(channel: discord.abc.Messageable, settings: BotSettings) -> int:
    """Normalize dual-channel JP non-thread targets onto target_channel_id for serialization."""
    cid = int(getattr(channel, "id", 0) or 0)
    if settings.enable_japanese_mode and not isinstance(channel, discord.Thread):
        tts_cid = getattr(settings, "tts_channel_id", None)
        if cid in (settings.target_channel_id, tts_cid) and settings.target_channel_id:
            return int(settings.target_channel_id)
    return cid


class MergedMessageProxy:
    """Proxy merging a rapid burst of consecutive messages from the SAME author in a channel."""

    def __init__(self, messages: list[discord.Message]):
        if not messages:
            raise ValueError("MergedMessageProxy requires at least one message.")
        self._messages = list(messages)
        self._last = self._messages[-1]

        contents = [str(getattr(m, "content", "") or "").strip() for m in self._messages]
        self.content = "\n".join(c for c in contents if c)

        clean_contents = [str(getattr(m, "clean_content", "") or "").strip() for m in self._messages]
        self.clean_content = "\n".join(c for c in clean_contents if c) or self.content

        attachments: list = []
        stickers: list = []
        first_reference = None
        ids: set[int] = set()
        for m in self._messages:
            mid = getattr(m, "id", None)
            if isinstance(mid, int) and not isinstance(mid, bool):
                ids.add(mid)
            attachments.extend(list(getattr(m, "attachments", None) or ()))
            stickers.extend(list(getattr(m, "stickers", None) or ()))
            if first_reference is None and getattr(m, "reference", None) is not None:
                first_reference = m.reference

        self.attachments = attachments
        self.stickers = stickers
        self.reference = first_reference
        self.merged_messages = tuple(self._messages)
        self.merged_message_ids = frozenset(ids)

    def __getattr__(self, name: str):
        return getattr(self._last, name)


@dataclass
class _UserDebounceSlot:
    messages: list[discord.Message] = field(default_factory=list)
    seq: int = 0
    started_at: float = field(default_factory=time.monotonic)
    wake_event: asyncio.Event = field(default_factory=asyncio.Event)
    sealed: bool = False


class ChannelTurnCoordinator:
    """
    Coordinates per-channel message processing:
    1) Debounces ONLY consecutive messages from the SAME (lock_channel_id, author_id).
    2) Never merges messages across different users (preserving per-user personal memories).
    3) Serializes all dispatches in the same lock_channel_id via get_channel_chat_lock().
    """

    def __init__(self) -> None:
        self._pending_slots: dict[tuple[int, int], _UserDebounceSlot] = {}

    def clear(self) -> None:
        for slot in list(self._pending_slots.values()):
            slot.sealed = True
            slot.wake_event.set()
        self._pending_slots.clear()

    async def submit_and_run(
        self,
        lock_channel_id: int,
        message: discord.Message,
        *,
        debounce_seconds: float,
        max_wait_seconds: float = 4.0,
        max_batch_size: int = 5,
        on_merged_check: Optional[Callable[[discord.Message], Awaitable[bool]]] = None,
        dispatch_fn: Callable[[discord.Message], Awaitable[None]],
    ) -> bool:
        """
        Submit a message into the same-user debounce queue and dispatch under channel lock.
        Returns True if this invocation dispatched the batch, False if superseded or blocked.
        """
        cid = int(lock_channel_id or 0)
        author_id = int(getattr(getattr(message, "author", None), "id", 0) or 0)
        debounce = max(0.0, float(debounce_seconds or 0.0))

        if debounce <= 0.0 or author_id <= 0:
            async with get_channel_chat_lock(cid):
                await dispatch_fn(message)
            return True

        now = time.monotonic()
        # Seal any pending slot owned by ANOTHER user in the same channel so arrival order is preserved
        for (slot_cid, slot_uid), other_slot in list(self._pending_slots.items()):
            if slot_cid == cid and slot_uid != author_id and not other_slot.sealed:
                other_slot.sealed = True
                other_slot.wake_event.set()

        key = (cid, author_id)
        slot = self._pending_slots.get(key)
        if (
            slot is None
            or slot.sealed
            or len(slot.messages) >= max_batch_size
            or (now - slot.started_at) >= max_wait_seconds
        ):
            if slot is not None and not slot.sealed:
                slot.sealed = True
                slot.wake_event.set()
            slot = _UserDebounceSlot(messages=[message], seq=1, started_at=now)
            self._pending_slots[key] = slot
            my_seq = 1
        else:
            slot.messages.append(message)
            slot.seq += 1
            my_seq = slot.seq
            prev_ev = slot.wake_event
            slot.wake_event = asyncio.Event()
            prev_ev.set()

        while True:
            if slot.seq != my_seq:
                return False
            if slot.sealed:
                break
            elapsed = time.monotonic() - slot.started_at
            remaining_total = max(0.0, max_wait_seconds - elapsed)
            wait_for = min(debounce, remaining_total)
            if wait_for <= 0.0:
                break
            ev = slot.wake_event
            try:
                await asyncio.wait_for(ev.wait(), timeout=wait_for)
                if slot.seq != my_seq:
                    return False
                if slot.sealed:
                    break
            except asyncio.TimeoutError:
                break

        if slot.seq != my_seq:
            return False

        slot.sealed = True
        if self._pending_slots.get(key) is slot:
            self._pending_slots.pop(key, None)

        batch = list(slot.messages)
        if not batch:
            return False
        effective_msg = batch[0] if len(batch) == 1 else MergedMessageProxy(batch)

        if len(batch) > 1 and on_merged_check is not None:
            allowed = await on_merged_check(effective_msg)
            if not allowed:
                return False

        async with get_channel_chat_lock(cid):
            await dispatch_fn(effective_msg)
        return True


default_turn_coordinator = ChannelTurnCoordinator()


def reset_chat_coordinators() -> None:
    """Reset shared locks and pending debounce state (useful in tests)."""
    default_turn_coordinator.clear()
    _CHANNEL_LOCKS.clear()
