"""Owner-only ephemeral detail views and DM/guild-aware dispatch helpers."""

import inspect
from typing import Any, Callable, Optional, Sequence

import discord

from core.config import is_bot_owner

DEFAULT_OWNER_DETAIL_BUTTON_LABEL = "🔒 檢視系統詳情（僅擁有者）"


async def _resolve_factory(factory: Optional[Callable[[], Any]]) -> Any:
    """Invoke a sync or async view factory if provided."""
    if factory is None:
        return None
    result = factory()
    if inspect.isawaitable(result):
        result = await result
    return result


class OwnerOnlyDetailView(discord.ui.View):
    """Guild-safe launcher View whose button reveals sensitive details ephemerally to Bot Owners only."""

    def __init__(
        self,
        bot: Any,
        settings: Any,
        *,
        detail_embed: Optional[discord.Embed] = None,
        detail_embeds: Optional[Sequence[discord.Embed]] = None,
        detail_content: Optional[str] = None,
        detail_view_factory: Optional[Callable[[], Any]] = None,
        button_label: str = DEFAULT_OWNER_DETAIL_BUTTON_LABEL,
        timeout: float = 300.0,
    ) -> None:
        super().__init__(timeout=timeout)
        self.bot = bot
        self.settings = settings
        self.detail_embed = detail_embed
        self.detail_embeds = [e for e in detail_embeds if e is not None] if detail_embeds is not None else None
        self.detail_content = detail_content
        self.detail_view_factory = detail_view_factory
        self.message: Optional[discord.Message] = None

        btn = discord.ui.Button(
            label=button_label or DEFAULT_OWNER_DETAIL_BUTTON_LABEL,
            style=discord.ButtonStyle.secondary,
        )
        btn.callback = self._on_show_details
        self.add_item(btn)

    async def _on_show_details(self, interaction: discord.Interaction) -> None:
        if not await is_bot_owner(self.bot, self.settings, interaction.user):
            await interaction.response.send_message(
                "🔒 僅限機器人擁有者檢視此詳細資訊。",
                ephemeral=True,
            )
            return

        detail_view = await _resolve_factory(self.detail_view_factory)
        kwargs: dict[str, Any] = {"ephemeral": True}
        if self.detail_content:
            kwargs["content"] = self.detail_content
        if self.detail_embeds:
            kwargs["embeds"] = list(self.detail_embeds)
        elif self.detail_embed is not None:
            kwargs["embed"] = self.detail_embed
        if detail_view is not None:
            kwargs["view"] = detail_view

        if "content" not in kwargs and "embed" not in kwargs and "embeds" not in kwargs:
            kwargs["content"] = "（無系統詳細資訊）"

        await interaction.response.send_message(**kwargs)

        if detail_view is not None and hasattr(detail_view, "message"):
            try:
                orig_fn = getattr(interaction, "original_response", None)
                if callable(orig_fn):
                    orig_res = orig_fn()
                    if inspect.isawaitable(orig_res):
                        detail_view.message = await orig_res
            except Exception:
                pass

    async def on_timeout(self) -> None:
        for child in self.children:
            if hasattr(child, "disabled"):
                child.disabled = True
        if self.message is not None:
            try:
                await self.message.edit(view=self)
            except Exception:
                pass


async def send_with_owner_details(
    ctx: Any,
    *,
    bot: Any,
    settings: Any,
    public_content: Optional[str] = None,
    public_embed: Optional[discord.Embed] = None,
    owner_embed: Optional[discord.Embed] = None,
    owner_content: Optional[str] = None,
    owner_view_factory: Optional[Callable[[], Any]] = None,
    button_label: str = DEFAULT_OWNER_DETAIL_BUTTON_LABEL,
    allowed_mentions: Optional[discord.AllowedMentions] = None,
    owner_only_command: bool = False,
) -> Optional[discord.Message]:
    """Send public output in guilds with an ephemeral owner button, or direct owner output in DMs."""
    is_owner = await is_bot_owner(bot, settings, getattr(ctx, "author", None))
    in_guild = getattr(ctx, "guild", None) is not None
    has_owner_details = (
        (owner_embed is not None)
        or bool(owner_content)
        or (owner_view_factory is not None)
    )

    # Case A: 私訊 (DM) 且為擁有者 -> 直接顯示完整擁有者詳情與互動面板
    if not in_guild and is_owner:
        sub_view = await _resolve_factory(owner_view_factory)
        kwargs: dict[str, Any] = {}
        if allowed_mentions is not None:
            kwargs["allowed_mentions"] = allowed_mentions

        if owner_only_command:
            if owner_content:
                kwargs["content"] = owner_content
            elif public_content and owner_embed is None and sub_view is None:
                kwargs["content"] = public_content
            if owner_embed is not None:
                kwargs["embed"] = owner_embed
            elif public_embed is not None and owner_embed is None and not owner_content and sub_view is None:
                kwargs["embed"] = public_embed
        else:
            merged_parts = [p for p in (public_content, owner_content) if p]
            if merged_parts:
                kwargs["content"] = "\n\n".join(merged_parts)
            if public_embed is not None and owner_embed is not None:
                kwargs["embeds"] = [public_embed, owner_embed]
            elif public_embed is not None:
                kwargs["embed"] = public_embed
            elif owner_embed is not None:
                kwargs["embed"] = owner_embed

        if sub_view is not None:
            kwargs["view"] = sub_view

        if "content" not in kwargs and "embed" not in kwargs and "embeds" not in kwargs:
            return None

        sent = await ctx.send(**kwargs)
        if sub_view is not None and hasattr(sub_view, "message"):
            sub_view.message = sent
        return sent

    # Case B: 群組頻道且為擁有者（且有敏感／擁有者詳情）-> 公開僅送摘要 + 私人按鈕
    if in_guild and is_owner and has_owner_details:
        launcher = OwnerOnlyDetailView(
            bot,
            settings,
            detail_embed=owner_embed,
            detail_content=owner_content,
            detail_view_factory=owner_view_factory,
            button_label=button_label,
        )
        kwargs = {"view": launcher}
        if public_content:
            kwargs["content"] = public_content
        if public_embed is not None:
            kwargs["embed"] = public_embed
        if "content" not in kwargs and "embed" not in kwargs:
            kwargs["content"] = "🔒 此詳細資訊僅限機器人擁有者私密檢視。"
        if allowed_mentions is not None:
            kwargs["allowed_mentions"] = allowed_mentions

        sent = await ctx.send(**kwargs)
        launcher.message = sent
        return sent

    # Case C: 非擁有者（或無額外擁有者詳情）-> 僅送公開內容（不附帶按鈕）
    kwargs = {}
    if public_content:
        kwargs["content"] = public_content
    if public_embed is not None:
        kwargs["embed"] = public_embed
    if allowed_mentions is not None:
        kwargs["allowed_mentions"] = allowed_mentions
    if "content" not in kwargs and "embed" not in kwargs:
        return None
    return await ctx.send(**kwargs)
