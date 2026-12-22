"""Assistant Cog: !reset, !reload, !todo, !remind, !memory, !help, and reminder loop."""

import logging
from typing import Optional

import discord
from discord.ext import commands, tasks

import core.chat_pipeline as chat_pipeline
from cogs.assistant import (
    AssistantAdminMixin,
    AssistantBlacklistMixin,
    AssistantChannelMixin,
    AssistantFeedbackMixin,
    AssistantMemoryMixin,
    AssistantProductivityMixin,
)
from cogs.assistant.blacklist_commands import _format_blacklist_lines as _format_blacklist_lines
from cogs.assistant.blacklist_commands import _parse_user_id as _parse_user_id
from cogs.assistant.memory_commands import _EXPLICIT_MEMORY_SCOPE_TOKENS as _EXPLICIT_MEMORY_SCOPE_TOKENS
from cogs.feedback_views import FeedbackListView as FeedbackListView
from cogs.feedback_views import build_feedback_detail_embed as build_feedback_detail_embed
from cogs.feedback_views import build_feedback_list_embed as build_feedback_list_embed
from cogs.help_views import HelpView
from core.chat_pipeline import clear_channel_reset_timestamp as clear_channel_reset_timestamp
from core.chat_pipeline import get_effective_reset_timestamp as get_effective_reset_timestamp
from core.chat_pipeline import is_target_channel as is_target_channel
from core.chat_pipeline import record_channel_reset_timestamp as record_channel_reset_timestamp
from core.config import BotSettings, is_bot_owner, resolve_bot_display_name
from core.help_embeds import build_help_overview_embed as build_help_overview_embed
from core.help_embeds import build_help_topic_embed as build_help_topic_embed
from core.help_embeds import build_lore_help_embed as build_lore_help_embed
from core.help_embeds import build_rpg_help_embed as build_rpg_help_embed
from core.help_embeds import build_system_help_embed as build_system_help_embed
from core.help_embeds import build_tts_help_embed as build_tts_help_embed
from core.help_embeds import build_wiki_help_embed as build_wiki_help_embed
from core.help_embeds import resolve_help_topic_key
from engines import assistant_db as assistant_db
from engines import game_wiki_engine as game_wiki_engine


class AssistantCog(
    AssistantAdminMixin,
    AssistantChannelMixin,
    AssistantProductivityMixin,
    AssistantMemoryMixin,
    AssistantFeedbackMixin,
    AssistantBlacklistMixin,
    commands.Cog,
):
    """生活助理、待辦、提醒排程、長期記憶與系統指令。"""

    def __init__(
        self,
        bot: commands.Bot,
        settings: BotSettings,
        logger: logging.Logger,
        gemini_client=None,
    ):
        self.bot = bot
        self.settings = settings
        self.logger = logger
        self.gemini_client = gemini_client
        self._reminder_fail_counts: dict[int, int] = {}

    async def _has_admin_or_owner(self, ctx: commands.Context) -> bool:
        if await is_bot_owner(self.bot, self.settings, ctx.author):
            return True
        perms = getattr(ctx.author, "guild_permissions", None)
        return bool(perms and (getattr(perms, "administrator", False) or getattr(perms, "manage_guild", False)))

    async def _has_community_mod_or_owner(self, ctx: commands.Context) -> bool:
        if await is_bot_owner(self.bot, self.settings, ctx.author):
            return True
        perms = getattr(ctx.author, "guild_permissions", None)
        return bool(
            perms
            and (
                getattr(perms, "administrator", False)
                or getattr(perms, "manage_guild", False)
                or getattr(perms, "manage_messages", False)
            )
        )

    async def cog_load(self) -> None:
        if not self.reminder_check_loop.is_running():
            self.reminder_check_loop.start()

    async def cog_unload(self) -> None:
        if self.reminder_check_loop.is_running():
            self.reminder_check_loop.cancel()

    @tasks.loop(seconds=10)
    async def reminder_check_loop(self):
        """背景定時排程：每 10 秒檢查是否有到期的提醒事項並推播至 Discord。"""
        await self._run_reminder_check_loop()

    @reminder_check_loop.before_loop
    async def before_reminder_loop(self):
        await self.bot.wait_until_ready()

    @commands.command(name="reset", aliases=["clear", "重設", "重置"])
    async def reset_context(self, ctx: commands.Context, action: Optional[str] = None):
        """手動重設（或復原）當前頻道或討論串的上下文記憶（並持久化至 SQLite）。"""
        await self._handle_reset_context(ctx, action=action)

    @commands.command(name="unreset", aliases=["restore", "復原記憶"])
    async def unreset_context(self, ctx: commands.Context):
        """撤銷先前的 !reset 記憶重設標記，恢復讀取重設前的頻道上下文。"""
        await self.reset_context(ctx, action="undo")

    @commands.command(name="reload", aliases=["重載"])
    async def reload_command(self, ctx: commands.Context):
        """熱重載人設提示詞檔案與知識庫索引（修改 .txt / wiki 後可立即檢查生效）。"""
        await self._handle_reload_command(ctx)

    @commands.command(name="models", aliases=["模型"])
    async def models_command(self, ctx: commands.Context):
        """擁有者專用：檢視目前 Flash-Lite 輪替鏈、429 冷卻狀態與 AI Studio 即時可用模型。"""
        await self._handle_models_command(ctx)

    @commands.command(name="todo", aliases=["td", "todos"])
    async def todo_command(self, ctx: commands.Context, action: str = None, *, arg: str = None):
        """待辦事項清單指令。"""
        await self._handle_todo_command(ctx, action=action, arg=arg)

    @commands.command(name="remind", aliases=["reminder", "rem"])
    async def remind_command(self, ctx: commands.Context, time_spec: str = None, *, content: str = None):
        """定時提醒設定指令。"""
        await self._handle_remind_command(ctx, time_spec=time_spec, content=content)

    @commands.command(name="reminds", aliases=["reminders"])
    async def list_reminds_shortcut(self, ctx: commands.Context):
        """查看預約中的提醒清單。"""
        await self.remind_command(ctx, time_spec="list")

    @commands.command(name="memory", aliases=["mem", "memories"])
    async def memory_command(self, ctx: commands.Context, action: str = None, *, arg: str = None):
        """雙層長期記憶庫管理指令（個人記憶與共用記憶）。"""
        await self._handle_memory_command(ctx, action=action, arg=arg)

    @commands.command(name="remember")
    async def remember_shortcut(self, ctx: commands.Context, *, content: Optional[str] = None):
        """快速存入長期記憶：!remember [shared|personal] <事實>"""
        await self.memory_command(ctx, action="add", arg=content)

    @commands.command(name="forget")
    async def forget_shortcut(self, ctx: commands.Context, memory_id: Optional[str] = None):
        """快速刪除長期記憶：!forget <編號>"""
        await self.memory_command(ctx, action="del", arg=str(memory_id) if memory_id is not None else None)

    @commands.command(name="context", aliases=["ctx", "摘要"])
    async def context_command(self, ctx: commands.Context, action: Optional[str] = None):
        """檢視或清除當前頻道的視窗記憶、!reset 狀態與滾動對話摘要。"""
        await self._handle_context_command(ctx, action=action)

    @commands.command(name="feedback", aliases=["fb", "回報", "建議"])
    async def feedback_command(self, ctx: commands.Context, action: str = None, *, arg: str = None):
        """非即時回饋／建議信箱與公開看板（嚴格隱藏回報者身分且永不提及回報者）。"""
        await self._handle_feedback_command(ctx, action=action, arg=arg)

    async def cog_command_error(self, ctx: commands.Context, error: commands.CommandError) -> None:
        if isinstance(error, (commands.MissingRequiredArgument, commands.BadArgument)):
            if chat_pipeline.is_target_channel(ctx.channel, self.settings):
                await ctx.send("❓ 指令參數格式不正確，請使用 `/help` 查看用法。")
            return
        self.logger.error(f"❌ AssistantCog 指令執行錯誤 ({ctx.command}): {error}", exc_info=error)

    async def send_help_menu(
        self,
        ctx: commands.Context,
        *,
        topic: Optional[str] = None,
        detailed: bool = False,
    ) -> None:
        """Send the interactive /help menu for a given topic and verbosity mode."""
        if not chat_pipeline.is_target_channel(ctx.channel, self.settings) and not await is_bot_owner(
            self.bot, self.settings, ctx.author
        ):
            return

        bot_name = resolve_bot_display_name(
            self.bot, guild=ctx.guild, channel=ctx.channel, settings=self.settings
        )
        topic_key, notice = resolve_help_topic_key(self.settings, topic)
        if notice:
            await ctx.send(notice, allowed_mentions=discord.AllowedMentions.none())
            return

        view = HelpView(
            self.settings,
            bot_name=bot_name,
            current_topic=topic_key,
            detailed=detailed,
        )
        sent_msg = await ctx.send(
            embed=view.build_embed(),
            view=view,
            allowed_mentions=discord.AllowedMentions.none(),
        )
        view.message = sent_msg

    @commands.command(name="help", aliases=["指令", "說明"])
    async def help_command(self, ctx: commands.Context, *, topic: Optional[str] = None):
        """查看指令手冊（依啟用模組動態顯示，並支援互動選單與 !help <分類>）。"""
        await self.send_help_menu(ctx, topic=topic, detailed=False)

    @commands.command(name="blacklist", aliases=["bl", "黑名單", "封鎖"])
    async def blacklist_command(
        self,
        ctx: commands.Context,
        action: Optional[str] = None,
        *,
        arg: Optional[str] = None,
    ):
        """管理機器人黑名單（!blacklist [list|add|remove] ...）。"""
        await self._handle_blacklist_command(ctx, action=action, arg=arg)

    @commands.command(name="channel", aliases=["ch", "頻道"])
    async def channel_command(
        self,
        ctx: commands.Context,
        action: Optional[str] = None,
        *,
        arg: Optional[str] = None,
    ):
        """多頻道靈活綁定與單頻道功能開關管理（!channel list|bind|unbind|flag|style）。"""
        await self._handle_channel_command(ctx, action=action, arg=arg)

    @commands.command(name="stats", aliases=["統計", "telemetry"])
    async def stats_command(self, ctx: commands.Context, *, arg: Optional[str] = None):
        """擁有者專用：檢視 LLM 模型呼叫統計、Fallback 比例、Token 與 Wiki 未命中熱詞。"""
        await self._handle_stats_command(ctx, arg=arg)
