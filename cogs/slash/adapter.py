"""Interaction-to-Context adapter bridging Discord Slash interactions to existing Cog handlers."""

import inspect
import logging
from types import SimpleNamespace
from typing import Any, Optional, Sequence

import discord
from discord.ext import commands


class _NoOpTyping:
    """Async no-op context manager standing in for `ctx.typing()` on deferred Interactions."""

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False


class _InteractionContextAdapter:
    """
    Lightweight Context adapter allowing existing prefix command handlers
    to run cleanly from Slash Command interactions without duplicating business logic.
    """

    def __init__(
        self,
        bot: commands.Bot,
        interaction: discord.Interaction,
        *,
        ephemeral: bool = False,
        mentions: Sequence[Any] = (),
        attachments: Sequence[Any] = (),
        content: str = "",
        invoked_with: str = "",
    ) -> None:
        self.bot = bot
        self.interaction = interaction
        self.ephemeral = bool(ephemeral)
        self.author = interaction.user
        self.guild = interaction.guild
        self.channel = interaction.channel
        self.invoked_with = invoked_with
        self.sent_count = 0

        async def _create_thread(name: str, auto_archive_duration: int = 1440):
            ch = self.channel
            if ch is not None and hasattr(ch, "create_thread"):
                res = ch.create_thread(
                    name=name,
                    auto_archive_duration=auto_archive_duration,
                    type=discord.ChannelType.public_thread,
                )
                return await res if inspect.isawaitable(res) else res
            raise RuntimeError("目前頻道不支援建立討論串")

        self.message = SimpleNamespace(
            id=int(getattr(interaction, "id", 0) or 0),
            mentions=list(mentions),
            attachments=list(attachments),
            content=content,
            jump_url="",
            reference=None,
            author=interaction.user,
            channel=interaction.channel,
            create_thread=_create_thread,
        )

    def typing(self) -> _NoOpTyping:
        return _NoOpTyping()

    async def send(self, content: Optional[str] = None, **kwargs) -> Any:
        # discord.py followup.send rejects None values for optional webhook payload fields.
        clean_kwargs: dict[str, Any] = {}
        if content is not None:
            clean_kwargs["content"] = str(content)
        for key, value in kwargs.items():
            if value is None and key in (
                "content",
                "embed",
                "embeds",
                "view",
                "file",
                "files",
                "allowed_mentions",
            ):
                continue
            clean_kwargs[key] = value

        clean_kwargs.setdefault("wait", True)
        clean_kwargs.setdefault("ephemeral", self.ephemeral)
        try:
            sent = await self.interaction.followup.send(**clean_kwargs)
        except (discord.NotFound, discord.HTTPException) as exc:
            is_private = bool(clean_kwargs.get("ephemeral", self.ephemeral)) or self.ephemeral
            if is_private:
                logging.getLogger(__name__).warning(
                    "Suppressed public channel fallback for private/ephemeral interaction followup (%s): %s",
                    self.invoked_with or "slash",
                    exc,
                )
                return None
            # Fallback for long-running interactions (e.g., multi-round /card quiz) after webhook expiry.
            if self.channel is not None and hasattr(self.channel, "send"):
                ch_kwargs = {
                    k: v
                    for k, v in clean_kwargs.items()
                    if k not in ("wait", "ephemeral")
                }
                sent = await self.channel.send(**ch_kwargs)
            else:
                raise
        self.sent_count += 1
        return sent

    async def reply(self, content: Optional[str] = None, **kwargs) -> Any:
        kwargs.pop("mention_author", None)
        return await self.send(content, **kwargs)

    async def finalize(
        self,
        fallback_msg: str = "ℹ️ 此頻道未啟用此指令，或你沒有執行此操作的權限。",
    ) -> None:
        if self.sent_count == 0:
            try:
                await self.interaction.followup.send(fallback_msg, ephemeral=True)
            except (discord.NotFound, discord.HTTPException) as exc:
                logging.getLogger(__name__).warning(
                    "Failed to send ephemeral finalize notice (%s): %s",
                    self.invoked_with or "slash",
                    exc,
                )
                return
