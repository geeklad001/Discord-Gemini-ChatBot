"""Discord Slash Commands (app_commands) facade composing modular cogs.slash mixins."""

import asyncio
import hashlib
import json
import logging
from typing import Any, Awaitable, Callable, Optional, Sequence

import discord
from discord.ext import commands

from cogs.slash import (
    SlashAdminTourneyMixin,
    SlashFlashcardRpgMixin,
    SlashGeneralWikiMixin,
    SlashTtsVoiceMixin,
    _InteractionContextAdapter,
    _NoOpTyping,
)
from core.config import BotSettings, is_bot_owner
from engines import assistant_db

__all__ = [
    "SlashCog",
    "_InteractionContextAdapter",
    "_NoOpTyping",
]

_COG_DISPLAY_LABELS: dict[str, str] = {
    "AssistantCog": "核心助理模組",
    "SetupCog": "系統設定模組",
    "TournamentCog": "社群比賽模組",
    "WikiCog": "知識庫模組",
    "BoardGameCog": "桌遊大廳模組",
    "LifeSimCog": "80億分之1 人生模擬模組",
    "FlashcardCog": "日語單字與跟讀模組",
    "RpgCog": "TRPG 跑團模組",
    "TtsCog": "語音朗讀模組",
}


class SlashCog(
    SlashAdminTourneyMixin,
    SlashGeneralWikiMixin,
    SlashTtsVoiceMixin,
    SlashFlashcardRpgMixin,
    commands.Cog,
):
    """Discord `/` 斜線指令入口（覆蓋全模組互動表單、型別選擇器、自動補全與 `!sync` 同步）。"""

    def __init__(
        self,
        bot: commands.Bot,
        settings: BotSettings,
        logger: logging.Logger,
    ) -> None:
        self.bot = bot
        self.settings = settings
        self.logger = logger
        self._auto_sync_lock = asyncio.Lock()

    def compute_tree_signature(self) -> str:
        """Compute deterministic SHA-256 signature of the registered global app_commands tree."""
        app_id = str(
            getattr(self.bot, "application_id", "")
            or getattr(getattr(self.bot, "user", None), "id", "")
            or ""
        )
        commands_payload = [
            cmd.to_dict(self.bot.tree)
            for cmd in sorted(self.bot.tree.get_commands(), key=lambda c: c.name)
        ]
        raw = json.dumps(
            {"app_id": app_id, "commands": commands_payload},
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    async def compute_tree_signature_async(self) -> str:
        """Compute deterministic SHA-256 signature of the translated global app_commands tree."""
        app_id = str(
            getattr(self.bot, "application_id", "")
            or getattr(getattr(self.bot, "user", None), "id", "")
            or ""
        )
        translator = getattr(self.bot.tree, "translator", None)
        commands_payload: list[dict[str, Any]] = []
        for cmd in sorted(self.bot.tree.get_commands(), key=lambda c: c.name):
            if translator is not None:
                commands_payload.append(await cmd.get_translated_payload(self.bot.tree, translator))
            else:
                commands_payload.append(cmd.to_dict(self.bot.tree))
        raw = json.dumps(
            {"app_id": app_id, "commands": commands_payload},
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    async def auto_sync_guild(self, guild: discord.Guild, *, force: bool = False) -> bool:
        """Sync global slash commands to a single guild when its stored tree hash differs."""
        if guild is None:
            return False
        try:
            sig = await self.compute_tree_signature_async()
            prev = await asyncio.to_thread(assistant_db.get_slash_sync_hash, int(guild.id))
            if not force and prev == sig:
                return False
            self.bot.tree.copy_global_to(guild=guild)
            synced = await self.bot.tree.sync(guild=guild)
            await asyncio.to_thread(assistant_db.set_slash_sync_hash, int(guild.id), sig)
            self.logger.info(
                f"⚡ 已自動同步 {len(synced)} 組 `/` 斜線指令至伺服器 {getattr(guild, 'name', guild.id)} (ID: {guild.id})"
            )
            return True
        except Exception as exc:
            self.logger.warning(
                f"⚠️ 自動同步斜線指令至伺服器 {getattr(guild, 'name', guild.id)} (ID: {getattr(guild, 'id', '?')}) 失敗: {exc}"
            )
            return False

    async def auto_sync_all_guilds(self, *, force: bool = False) -> tuple[int, int]:
        """Auto-sync slash commands across all guilds, skipping unchanged ones."""
        async with self._auto_sync_lock:
            guilds = list(getattr(self.bot, "guilds", None) or ())
            sig = None if force else await self.compute_tree_signature_async()
            synced_count = 0
            skipped_count = 0
            for guild in guilds:
                if guild is None:
                    continue
                if force:
                    needs_sync = True
                else:
                    try:
                        prev = await asyncio.to_thread(assistant_db.get_slash_sync_hash, int(guild.id))
                        needs_sync = prev != sig
                    except Exception:
                        needs_sync = True
                if needs_sync and synced_count > 0:
                    await asyncio.sleep(0.5)
                if await self.auto_sync_guild(guild, force=force):
                    synced_count += 1
                else:
                    skipped_count += 1
            return synced_count, skipped_count

    async def _has_admin_or_owner_user(self, user: Any) -> bool:
        if user is None:
            return False
        if await is_bot_owner(self.bot, self.settings, user):
            return True
        perms = getattr(user, "guild_permissions", None)
        return bool(
            perms
            and (
                getattr(perms, "administrator", False)
                or getattr(perms, "manage_guild", False)
            )
        )

    async def _run_cog_command(
        self,
        interaction: discord.Interaction,
        cog_name: str,
        *,
        ephemeral: bool,
        runner: Callable[[Any, _InteractionContextAdapter], Awaitable[None]],
        mentions: Sequence[Any] = (),
        attachments: Sequence[Any] = (),
        content: str = "",
        invoked_with: str = "",
        fallback_msg: str = "ℹ️ 此頻道未啟用此指令，或你沒有執行此操作的權限。",
    ) -> None:
        cog = self.bot.get_cog(cog_name)
        if cog is None:
            label = _COG_DISPLAY_LABELS.get(cog_name, cog_name)
            msg = f"ℹ️ 此伺服器目前未啟用**{label}**（`{cog_name}`）。"
            resp = getattr(interaction, "response", None)
            if resp is not None and not resp.is_done():
                await resp.send_message(msg, ephemeral=True)
            else:
                await interaction.followup.send(msg, ephemeral=True)
            return

        resp = getattr(interaction, "response", None)
        if resp is not None and not resp.is_done():
            await resp.defer(ephemeral=ephemeral)

        ctx = _InteractionContextAdapter(
            self.bot,
            interaction,
            ephemeral=ephemeral,
            mentions=mentions,
            attachments=attachments,
            content=content,
            invoked_with=invoked_with,
        )
        await runner(cog, ctx)
        await ctx.finalize(fallback_msg=fallback_msg)

    async def _sync_slash_commands(
        self,
        *,
        guild: Optional[discord.Guild],
        scope: str,
        actor: Any,
    ) -> str:
        clean_scope = (scope or "guild").strip().lower()
        is_owner = await is_bot_owner(self.bot, self.settings, actor)
        is_admin = await self._has_admin_or_owner_user(actor)
        if not is_admin:
            return "🔒 僅限伺服器管理員或機器人擁有者可以同步斜線指令。"

        if clean_scope in ("global", "all", "全域"):
            if not is_owner:
                return "🔒 全域同步斜線指令僅限機器人擁有者執行；管理員請使用預設 `guild` 伺服器即時同步。"
            synced = await self.bot.tree.sync()
            names = ", ".join(f"`/{c.name}`" for c in sorted(synced, key=lambda x: x.name))
            return (
                f"✅ 已全域同步 **{len(synced)}** 組 `/` 斜線指令（Discord 全域生效約需數分鐘至 1 小時）：\n{names}"
            )

        if guild is None:
            return "❓ 請在目標伺服器頻道內執行伺服器同步，或由擁有者使用 `global` 進行全域同步。"

        if clean_scope in ("clear", "reset", "清除"):
            self.bot.tree.clear_commands(guild=guild)
            await self.bot.tree.sync(guild=guild)
            await asyncio.to_thread(assistant_db.clear_slash_sync_hash, int(guild.id))
            return f"🧹 已清除伺服器 **{guild.name}** 的伺服器專屬斜線指令。"

        if clean_scope in ("guild", "local", "server", "伺服器", ""):
            self.bot.tree.copy_global_to(guild=guild)
            synced = await self.bot.tree.sync(guild=guild)
            await asyncio.to_thread(
                assistant_db.set_slash_sync_hash,
                int(guild.id),
                await self.compute_tree_signature_async(),
            )
            names = ", ".join(f"`/{c.name}`" for c in sorted(synced, key=lambda x: x.name))
            return (
                f"✅ 已即時同步 **{len(synced)}** 組 `/` 斜線指令至 **{guild.name}**（若選單未更新請按 `Ctrl+R` 重新載入 Discord）：\n{names}"
            )

        return "❓ 未知同步範圍。可用：`guild`（預設即時同步至本服）、`global`（擁有者全域同步）、`clear`（清除本服同步）。"

    @commands.command(name="sync", aliases=["同步指令", "同步斜線"])
    async def sync_command(self, ctx: commands.Context, scope: str = "guild"):
        """將 `/` 斜線指令同步至當前伺服器或全域（!sync [guild|global|clear]）。"""
        msg = await self._sync_slash_commands(
            guild=getattr(ctx, "guild", None),
            scope=scope,
            actor=ctx.author,
        )
        await ctx.send(msg, allowed_mentions=discord.AllowedMentions.none())
