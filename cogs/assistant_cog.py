"""Assistant Cog: !reset, !reload, !todo, !remind, !memory, !help, and reminder loop."""

import asyncio
import io
import logging
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Optional

import discord
from discord.ext import commands, tasks

from cogs.feedback_views import (
    FeedbackListView,
    build_feedback_detail_embed,
    build_feedback_list_embed,
)
from cogs.help_views import HelpView
from engines import assistant_db, assistant_tools, game_wiki_engine, safety_guardrail
from core import context_summary
from core.chat_pipeline import (
    clear_channel_reset_timestamp,
    get_effective_reset_timestamp,
    is_target_channel,
    record_channel_reset_timestamp,
)
from core.config import (
    BASE_DIR,
    BotSettings,
    apply_runtime_overrides,
    init_runtime_env,
    is_bot_owner,
    load_settings,
    resolve_bot_display_name,
    resolve_prompt_path,
    truncate_embed_text,
)
from core.help_embeds import (
    build_help_overview_embed,
    build_help_topic_embed,
    build_lore_help_embed,
    build_rpg_help_embed,
    build_system_help_embed,
    build_tts_help_embed,
    build_wiki_help_embed,
    resolve_help_topic_key,
)
from core.llm_client import get_active_model_cooldowns, reset_model_cooldowns
from core.owner_views import send_with_owner_details

_EXPLICIT_MEMORY_SCOPE_TOKENS: frozenset[str] = frozenset({
    "shared",
    "group",
    "public",
    "guild",
    "common",
    "群組",
    "共用",
    "共同",
    "大家",
    "personal",
    "me",
    "private",
    "self",
    "個人",
    "私人",
    "自己",
})


def _parse_user_id(token: Optional[str]) -> Optional[int]:
    """Parse a Discord user mention (<@123> / <@!123>) or numeric ID into a positive int."""
    raw = (token or "").strip()
    if not raw:
        return None
    if raw.startswith("<@") and raw.endswith(">"):
        raw = raw[2:-1]
        if raw.startswith("!"):
            raw = raw[1:]
    if raw.isdigit():
        uid = int(raw)
        return uid if uid > 0 else None
    return None


def _format_blacklist_lines(entries: list[dict]) -> str:
    lines: list[str] = []
    for entry in entries:
        uid = entry.get("user_id")
        uname = str(entry.get("user_name") or "").strip()
        name_part = f"（{uname}）" if uname else ""
        reason = str(entry.get("reason") or "").strip()
        reason_part = f"｜原因：{reason}" if reason else ""
        added_by = str(entry.get("added_by_name") or "").strip()
        by_part = f"｜操作者：{added_by}" if added_by else ""
        created = str(entry.get("created_at") or "")[:16]
        time_part = f"｜{created}" if created else ""
        lines.append(f"• <@{uid}> (`{uid}`){name_part}{reason_part}{by_part}{time_part}")
    return truncate_embed_text("\n".join(lines), max_len=3500)


class AssistantCog(commands.Cog):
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
        due_items = await asyncio.to_thread(assistant_db.get_pending_due_reminders)
        for rem in due_items:
            rem_id = rem["id"]
            try:
                channel = self.bot.get_channel(rem["channel_id"])
                origin_note = ""

                if channel is None and rem.get("channel_id"):
                    try:
                        channel = await self.bot.fetch_channel(rem["channel_id"])
                    except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                        channel = None

                if not channel:
                    fallback_id = self.settings.general_channel_id or self.settings.target_channel_id
                    if fallback_id:
                        channel = self.bot.get_channel(fallback_id)
                        if channel is None:
                            try:
                                channel = await self.bot.fetch_channel(fallback_id)
                            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                                channel = None
                    origin_note = "（原討論串已刪除，自動轉移至此通知）"

                if channel:
                    user_ping = f"<@{rem['user_id']}>"
                    embed = discord.Embed(
                        title="⏰ 提醒時間到了！",
                        description=truncate_embed_text(f"**{rem['content']}**", max_len=3800),
                        color=0xFFD166,
                    )
                    footer_text = f"來自 {rem['user_name']} 的定時提醒"
                    if origin_note:
                        footer_text += f" • {origin_note}"
                    embed.set_footer(text=footer_text[:2000])
                    await channel.send(content=user_ping, embed=embed)
                    self.logger.info(f"⏰ 已成功發送定時提醒給 {rem['user_name']} (ID: {rem_id}): {rem['content']}")
                await asyncio.to_thread(assistant_db.mark_reminder_sent, rem_id)
                self._reminder_fail_counts.pop(rem_id, None)
            except discord.HTTPException as e:
                status = getattr(e, "status", None)
                self.logger.error(f"❌ 發送定時提醒失敗 (ID: {rem_id}, status={status}): {e}")
                if status in (400, 403, 404):
                    await asyncio.to_thread(assistant_db.mark_reminder_sent, rem_id)
                    self._reminder_fail_counts.pop(rem_id, None)
                else:
                    fails = self._reminder_fail_counts.get(rem_id, 0) + 1
                    self._reminder_fail_counts[rem_id] = fails
                    if fails >= 3:
                        self.logger.warning(f"⚠️ 定時提醒 (ID: {rem_id}) 連續失敗 {fails} 次，已放棄重試並標記完成。")
                        await asyncio.to_thread(assistant_db.mark_reminder_sent, rem_id)
                        self._reminder_fail_counts.pop(rem_id, None)
            except Exception as e:
                self.logger.error(f"❌ 發送定時提醒失敗 (ID: {rem_id}): {e}")
                fails = self._reminder_fail_counts.get(rem_id, 0) + 1
                self._reminder_fail_counts[rem_id] = fails
                if fails >= 3:
                    self.logger.warning(f"⚠️ 定時提醒 (ID: {rem_id}) 連續失敗 {fails} 次，已放棄重試並標記完成。")
                    await asyncio.to_thread(assistant_db.mark_reminder_sent, rem_id)
                    self._reminder_fail_counts.pop(rem_id, None)

    @reminder_check_loop.before_loop
    async def before_reminder_loop(self):
        await self.bot.wait_until_ready()

    @commands.command(name="reset", aliases=["clear", "重設", "重置"])
    async def reset_context(self, ctx: commands.Context, action: Optional[str] = None):
        """手動重設（或復原）當前頻道或討論串的上下文記憶（並持久化至 SQLite）。"""
        if not is_target_channel(ctx.channel, self.settings) and not await is_bot_owner(
            self.bot, self.settings, ctx.author
        ):
            return

        if not self.settings.enable_japanese_mode and not await self._has_community_mod_or_owner(ctx):
            await ctx.send("🔒 社群模式下僅限管理員（管理訊息權限）或機器人擁有者可重設對話記憶。")
            return

        cid = ctx.channel.id
        act = (action or "").strip().lower()
        if act in ("undo", "restore", "cancel", "revert", "復原", "撤銷", "取消"):
            if (
                self.settings.enable_japanese_mode
                and not isinstance(ctx.channel, discord.Thread)
                and cid in (self.settings.target_channel_id, self.settings.tts_channel_id)
            ):
                cleared_main = await asyncio.to_thread(
                    clear_channel_reset_timestamp, self.settings.target_channel_id
                )
                cleared_tts = False
                if self.settings.tts_channel_id and self.settings.tts_channel_id != self.settings.target_channel_id:
                    cleared_tts = await asyncio.to_thread(
                        clear_channel_reset_timestamp, self.settings.tts_channel_id
                    )
                if cleared_main or cleared_tts:
                    await ctx.send("🔄 **對話記憶已復原！** 已撤銷先前的重設標記，接下來會重新接續重設前的頻道上下文。")
                    self.logger.info("已復原日語學習雙頻道上下文記憶。")
                else:
                    await ctx.send("ℹ️ 目前此頻道並沒有生效中的重設標記，本來就會讀取先前對話歷史。")
                return

            cleared = await asyncio.to_thread(clear_channel_reset_timestamp, cid)
            if cleared:
                await ctx.send("🔄 **對話記憶已復原！** 已撤銷先前的重設標記，接下來會重新接續重設前的頻道上下文。")
                self.logger.info(f"頻道/討論串 {cid} 已復原上下文記憶。")
            else:
                await ctx.send("ℹ️ 目前此頻道並沒有生效中的重設標記，本來就會讀取先前對話歷史。")
            return

        now = datetime.now(timezone.utc)

        if isinstance(ctx.channel, discord.Thread):
            await asyncio.to_thread(record_channel_reset_timestamp, cid, now)
            await ctx.send("🧹 **當前討論串的對話記憶已重設。** 隨時可以開啟新話題。")
            self.logger.info(f"討論串 {cid} 已重設上下文。")
            return

        if not self.settings.enable_japanese_mode or cid not in (
            self.settings.target_channel_id,
            self.settings.tts_channel_id,
        ):
            await asyncio.to_thread(record_channel_reset_timestamp, cid, now)
            await ctx.send("🧹 **對話記憶已重設。** 過去的上下文已清除，隨時可以開啟新話題。")
            self.logger.info(f"頻道 {cid} 已重設上下文。")
            return

        await asyncio.to_thread(record_channel_reset_timestamp, self.settings.target_channel_id, now)
        main_ch = self.bot.get_channel(self.settings.target_channel_id)
        if main_ch:
            await main_ch.send("🧹 **日語共學記憶已重設！** 過去的對話已清除，可以隨時開啟新話題。")
        elif cid == self.settings.target_channel_id:
            await ctx.send("🧹 **日語共學記憶已重設！** 過去的對話已清除，可以隨時開啟新話題。")

        if self.settings.tts_channel_id and self.settings.tts_channel_id != self.settings.target_channel_id:
            await asyncio.to_thread(record_channel_reset_timestamp, self.settings.tts_channel_id, now)
            tts_ch = self.bot.get_channel(self.settings.tts_channel_id)
            if tts_ch:
                await tts_ch.send("🧹 **日語共學記憶已重設！**")
            elif cid == self.settings.tts_channel_id:
                await ctx.send("🧹 **日語共學記憶已重設！**")

        self.logger.info("已重設日語學習雙頻道上下文記憶。")

    @commands.command(name="unreset", aliases=["restore", "復原記憶"])
    async def unreset_context(self, ctx: commands.Context):
        """撤銷先前的 !reset 記憶重設標記，恢復讀取重設前的頻道上下文。"""
        await self.reset_context(ctx, action="undo")

    @commands.command(name="reload", aliases=["重載"])
    async def reload_command(self, ctx: commands.Context):
        """熱重載人設提示詞檔案與知識庫索引（修改 .txt / wiki 後可立即檢查生效）。"""
        if not is_target_channel(ctx.channel, self.settings) and not await is_bot_owner(
            self.bot, self.settings, ctx.author
        ):
            return

        if not await self._has_admin_or_owner(ctx):
            await ctx.send("🔒 僅限機器人擁有者或伺服器管理員可使用 `!reload`。")
            return

        checked: list[str] = []
        prompt_files = [self.settings.general_prompt_file]
        if self.settings.enable_japanese_mode:
            prompt_files.append(self.settings.system_prompt_file)

        def _read_prompt_sync(path: Path) -> Optional[str]:
            if not path.is_file():
                return None
            return path.read_text(encoding="utf-8").strip()

        for fname in prompt_files:
            p_path = resolve_prompt_path(fname)
            try:
                content = await asyncio.to_thread(_read_prompt_sync, p_path)
            except Exception as e:
                self.logger.error(f"❌ 讀取提示詞檔案 {p_path} 失敗: {e}", exc_info=True)
                await ctx.send("⚠️ 部分設定重新載入失敗，請稍後再試或聯絡擁有者。")
                return
            if content is not None:
                checked.append(f"`{p_path.name}`（{len(content)} 字）")
            else:
                checked.append(f"`{p_path.name}`（未找到，將使用內建預設人設）")

        wiki_detail = ""
        if self.settings.enable_game_wiki:
            entries = await asyncio.to_thread(game_wiki_engine.load_wiki_entries, force_reload=True)
            wiki_detail = f"已重新載入（共 {len(entries)} 筆條目）"

        env_detail = ""
        env_path = BASE_DIR / self.settings.env_file
        has_env_file = await asyncio.to_thread(env_path.is_file)
        if self.settings.discord_bot_token != "tok" and has_env_file:
            try:
                def _reload_env_sync():
                    init_runtime_env(argv=[f"--env={self.settings.env_file}"], override=True)
                    return load_settings(self.settings.env_file)

                refreshed = await asyncio.to_thread(_reload_env_sync)
                self.settings.primary_model = refreshed.primary_model
                self.settings.fallback_models = refreshed.fallback_models
                self.settings.final_fallback_model = refreshed.final_fallback_model
                self.settings.enable_user_voice_clone = refreshed.enable_user_voice_clone
                self.settings.tts_clone_approval_mode = refreshed.tts_clone_approval_mode
                self.settings.tts_max_chars = refreshed.tts_max_chars
                self.settings.tts_f5_max_chars = refreshed.tts_f5_max_chars
                self.settings.bot_owner_ids = refreshed.bot_owner_ids
                reset_model_cooldowns()
                clone_state = "開啟" if self.settings.enable_user_voice_clone else "關閉"
                env_detail = (
                    f"已同步（首選模型：`{self.settings.primary_model}`"
                    f"｜語音克隆：**{clone_state}**）"
                )
            except Exception as e:
                self.logger.warning(f"⚠️ 重新載入 .env 動態設定失敗: {e}")
                env_detail = "⚠️ 重新載入 .env 動態設定失敗（詳情見後台日誌）"

        overrides = await asyncio.to_thread(assistant_db.get_runtime_config_overrides)
        applied_overrides = apply_runtime_overrides(self.settings, overrides)
        setup_cog = self.bot.get_cog("SetupCog")
        if setup_cog and hasattr(setup_cog, "sync_feature_cogs"):
            try:
                await setup_cog.sync_feature_cogs()
            except Exception as e:
                self.logger.warning(f"⚠️ !setup 模組狀態同步失敗: {e}")
        override_detail = (
            f"已保留 {len(applied_overrides)} 項 `!setup` 互動面板動態覆寫"
            if applied_overrides
            else "無（0 項）"
        )

        owner_embed = discord.Embed(title="🔄 重載系統詳情（僅擁有者可見）", color=0x38BDF8)
        owner_embed.add_field(
            name="📝 提示詞檔案",
            value=truncate_embed_text("\n".join(f"• {c}" for c in checked), max_len=950),
            inline=False,
        )
        if wiki_detail:
            owner_embed.add_field(name="📚 遊戲知識庫", value=wiki_detail, inline=False)
        if env_detail:
            owner_embed.add_field(name="⚙️ .env 動態設定", value=env_detail, inline=False)
        owner_embed.add_field(name="🧩 !setup 動態覆寫", value=override_detail, inline=False)

        await send_with_owner_details(
            ctx,
            bot=self.bot,
            settings=self.settings,
            public_content="🔄 **設定與資料已重新載入完成！**",
            owner_embed=owner_embed,
            button_label="🔒 檢視重載詳情（僅擁有者）",
        )

    @commands.command(name="models", aliases=["模型"])
    async def models_command(self, ctx: commands.Context):
        """擁有者專用：檢視目前 Flash-Lite 輪替鏈、429 冷卻狀態與 AI Studio 即時可用模型。"""
        is_owner = await is_bot_owner(self.bot, self.settings, ctx.author)
        if not is_owner:
            if is_target_channel(ctx.channel, self.settings):
                await ctx.send("🔒 此指令僅限機器人擁有者使用。")
            return

        cooldowns = get_active_model_cooldowns()
        cd_text = (
            "\n".join(f"• `{m}`：剩餘 {sec} 秒" for m, sec in cooldowns.items())
            if cooldowns
            else "無（全部模型皆處於就緒狀態）"
        )
        embed = discord.Embed(
            title="🤖 Gemini 模型輪替與可用狀態",
            color=0x38BDF8,
        )
        embed.add_field(
            name="📌 目前設定的模型順序",
            value=(
                f"**首選 (`PRIMARY_MODEL`)**：`{self.settings.primary_model}`\n"
                f"**備援 (`FALLBACK_MODELS`)**：`{', '.join(self.settings.fallback_models) or '無'}`\n"
                f"**最終保底 (`FINAL_FALLBACK_MODEL`)**：`{self.settings.final_fallback_model or '已停用'}`"
            ),
            inline=False,
        )
        embed.add_field(name="⏳ 目前 429 冷卻中模型", value=truncate_embed_text(cd_text, 900), inline=False)

        if self.gemini_client and hasattr(getattr(self.gemini_client, "aio", None), "models"):
            try:
                lite_models: list[str] = []
                other_flash: list[str] = []
                pager = await asyncio.wait_for(self.gemini_client.aio.models.list(), timeout=10.0)
                async for item in pager:
                    raw_name = str(getattr(item, "name", "") or "")
                    short_name = raw_name.removeprefix("models/")
                    actions = [str(a) for a in (getattr(item, "supported_actions", None) or [])]
                    if actions and "generateContent" not in actions:
                        continue
                    low = short_name.lower()
                    if "flash-lite" in low:
                        lite_models.append(short_name)
                    elif "flash" in low or "hydrogen" in low or "gemma" in low:
                        other_flash.append(short_name)
                    if len(lite_models) + len(other_flash) >= 35:
                        break
                api_lines = []
                if lite_models:
                    api_lines.append("**Flash-Lite 系列**：\n" + "\n".join(f"• `{m}`" for m in lite_models[:12]))
                if other_flash:
                    api_lines.append("**Flash / Hydrogen / Gemma 備援系列**：\n" + "\n".join(f"• `{m}`" for m in other_flash[:12]))
                embed.add_field(
                    name="🌐 AI Studio 即時可用模型（節錄）",
                    value=truncate_embed_text("\n".join(api_lines) if api_lines else "查無支援文字生成的模型", 950),
                    inline=False,
                )
            except Exception as exc:
                self.logger.warning(f"⚠️ 查詢 AI Studio 模型清單失敗: {exc}")
                embed.add_field(
                    name="🌐 AI Studio 即時可用模型",
                    value="⚠️ 暫時無法連線取得模型清單，請稍後再試。",
                    inline=False,
                )

        await send_with_owner_details(
            ctx,
            bot=self.bot,
            settings=self.settings,
            public_content="🔐 **系統運行狀態報告已就緒**，請點擊下方按鈕以私人卡片檢視。",
            owner_embed=embed,
            button_label="🔒 檢視系統詳情（僅擁有者）",
            owner_only_command=True,
        )

    @commands.command(name="todo", aliases=["td", "todos"])
    async def todo_command(self, ctx: commands.Context, action: str = None, *, arg: str = None):
        """待辦事項清單指令。"""
        if not is_target_channel(ctx.channel, self.settings):
            return

        if not action or action.lower() in ("list", "show", "ls"):
            todos = await asyncio.to_thread(assistant_db.list_todos, only_pending=True)
            if not todos:
                await ctx.send("📋 目前沒有任何未完成的待辦事項。")
                return
            desc_lines = [
                f"**#{t['id']}** {t['content']}\n└ *由 {t['user_name']} 於 {t['created_at'][5:16]} 新增*"
                for t in todos
            ]
            embed = discord.Embed(
                title="📋 待辦事項清單",
                description=truncate_embed_text("\n".join(desc_lines)),
                color=0x48CAE4,
            )
            embed.set_footer(text="💡 完成請輸入 !todo done <編號>，或直接跟機器人說「我做完了」")
            await send_with_owner_details(
            ctx,
            bot=self.bot,
            settings=self.settings,
            public_content="🔐 **系統運行狀態報告已就緒**，請點擊下方按鈕以私人卡片檢視。",
            owner_embed=embed,
            button_label="🔒 檢視系統詳情（僅擁有者）",
            owner_only_command=True,
        )
            return

        act = action.lower()
        if act in ("add", "new", "+"):
            if not arg or not arg.strip():
                await ctx.send("❓ 請輸入要新增的待辦事項內容，例如：`!todo add 買牛奶`")
                return
            clean_todo = arg.strip()
            tid = await asyncio.to_thread(assistant_db.add_todo, clean_todo, user_name=ctx.author.display_name)
            await ctx.send(f"✅ 已成功新增待辦事項 **#{tid}**：{clean_todo[:1800]}")

        elif act in ("done", "finish", "ok", "check", "v"):
            if not arg or not arg.strip():
                await ctx.send("❓ 請輸入要完成的待辦編號或關鍵字，例如：`!todo done 1` 或 `!todo done 牛奶`")
                return
            target = arg.strip()
            completed = (
                await asyncio.to_thread(assistant_db.complete_todo_by_id, int(target))
                if target.isdigit()
                else None
            )
            if not completed:
                completed = await asyncio.to_thread(assistant_db.complete_todo_by_keyword, target)

            if completed:
                await ctx.send(f"🎉 已完成待辦事項 **#{completed['id']}**：~~{str(completed['content'])[:1800]}~~")
            else:
                await ctx.send(f"❌ 找不到符合「{target[:1800]}」的未完成待辦事項。")

        elif act in ("del", "delete", "rm", "remove", "-"):
            if not self.settings.enable_japanese_mode and not await self._has_community_mod_or_owner(ctx):
                await ctx.send("🔒 社群模式下僅限管理員（管理訊息權限）或機器人擁有者可刪除待辦事項。")
                return
            if not arg or not arg.strip().isdigit():
                await ctx.send("❓ 請輸入要刪除的待辦事項編號，例如：`!todo del 1`")
                return
            tid = int(arg.strip())
            if await asyncio.to_thread(assistant_db.delete_todo, tid):
                await ctx.send(f"🗑️ 已刪除待辦事項 **#{tid}**。")
            else:
                await ctx.send(f"❌ 找不到待辦事項 **#{tid}**。")

        elif act in ("all", "history"):
            todos = await asyncio.to_thread(assistant_db.list_todos, only_pending=False)
            if not todos:
                await ctx.send("📋 目前待辦清單完全是空的。")
                return
            desc_lines = []
            for t in todos[:25]:
                status_icon = "✅" if t["is_done"] else "⬜"
                content_display = f"~~{t['content']}~~" if t["is_done"] else f"**{t['content']}**"
                desc_lines.append(f"{status_icon} **#{t['id']}** {content_display} ({t['user_name']})")
            embed = discord.Embed(
                title="📋 待辦事項歷史紀錄（最近 25 項）",
                description=truncate_embed_text("\n".join(desc_lines)),
                color=0x48CAE4,
            )
            await send_with_owner_details(
            ctx,
            bot=self.bot,
            settings=self.settings,
            public_content="🔐 **系統運行狀態報告已就緒**，請點擊下方按鈕以私人卡片檢視。",
            owner_embed=embed,
            button_label="🔒 檢視系統詳情（僅擁有者）",
            owner_only_command=True,
        )
        else:
            full_content = f"{action} {arg}" if arg else action
            clean_todo = full_content.strip()
            tid = await asyncio.to_thread(assistant_db.add_todo, clean_todo, user_name=ctx.author.display_name)
            await ctx.send(f"✅ 已成功新增待辦事項 **#{tid}**：{clean_todo[:1800]}")

    @commands.command(name="remind", aliases=["reminder", "rem"])
    async def remind_command(self, ctx: commands.Context, time_spec: str = None, *, content: str = None):
        """定時提醒設定指令。"""
        if not is_target_channel(ctx.channel, self.settings):
            return

        if not time_spec or time_spec.lower() in ("list", "show", "ls"):
            rems = await asyncio.to_thread(assistant_db.list_upcoming_reminders)
            if not self.settings.enable_japanese_mode and not await is_bot_owner(
                self.bot, self.settings, ctx.author
            ):
                rems = [
                    r for r in rems
                    if r.get("channel_id") == ctx.channel.id or r.get("user_id") == ctx.author.id
                ]
            if not rems:
                await ctx.send("⏰ 目前沒有任何預約中的定時提醒。")
                return
            lines = [
                f"**#{r['id']}** 預定於 `{r['remind_at'][:16]}`\n└ 提醒內容：{r['content']} ({r['user_name']})"
                for r in rems
            ]
            embed = discord.Embed(
                title="⏰ 預約中的定時提醒清單",
                description=truncate_embed_text("\n".join(lines)),
                color=0xFFD166,
            )
            embed.set_footer(text="💡 取消提醒請輸入 !remind del <編號>")
            await send_with_owner_details(
            ctx,
            bot=self.bot,
            settings=self.settings,
            public_content="🔐 **系統運行狀態報告已就緒**，請點擊下方按鈕以私人卡片檢視。",
            owner_embed=embed,
            button_label="🔒 檢視系統詳情（僅擁有者）",
            owner_only_command=True,
        )
            return

        if time_spec.lower() in ("del", "delete", "rm", "cancel"):
            if not content or not content.strip().isdigit():
                await ctx.send("❓ 請輸入要取消的提醒編號，例如：`!remind del 1`")
                return
            rid = int(content.strip())
            ok, info = await asyncio.to_thread(assistant_db.cancel_reminder, rid, user_id=ctx.author.id)
            if ok:
                await ctx.send(f"🗑️ 已取消提醒事項 **#{rid}**（{str(info)[:1800]}）。")
            else:
                await ctx.send(f"❌ 無法取消提醒 **#{rid}**：{str(info)[:1800]}")
            return

        if not content or not content.strip():
            await ctx.send("❓ 請提供提醒時間與內容，例如：`!remind 10m 關火` 或 `!remind 18:30 倒垃圾`")
            return

        target_dt = assistant_tools.parse_time_argument(time_spec)
        if not target_dt:
            await ctx.send(f"❌ 無法辨識時間格式「{time_spec[:200]}」，請嘗試：`10m`、`2h`、`18:30` 或 `2026-10-31 15:00`")
            return

        now = datetime.now(assistant_db.TZ_TAIPEI)
        if target_dt <= now:
            await ctx.send("❌ 設定的時間已經過去了，請設定未來的時間。")
            return

        clean_rem = content.strip()
        rid = await asyncio.to_thread(
            assistant_db.add_reminder,
            channel_id=ctx.channel.id,
            user_id=ctx.author.id,
            user_name=ctx.author.display_name,
            remind_at_iso=target_dt.isoformat(),
            content=clean_rem,
        )
        formatted = target_dt.strftime("%Y-%m-%d %H:%M:%S")
        await ctx.send(f"⏰ 已設定定時提醒 **#{rid}**！\n我會在 `{formatted}` 於此頻道提醒你：**{clean_rem[:1800]}**")

    @commands.command(name="reminds", aliases=["reminders"])
    async def list_reminds_shortcut(self, ctx: commands.Context):
        """查看預約中的提醒清單。"""
        await self.remind_command(ctx, time_spec="list")

    async def _handle_memory_add(self, ctx: commands.Context, raw_input: Optional[str]) -> None:
        """解析分層範圍前綴、驗證安全護欄後寫入雙層長期記憶。"""
        no_mention = discord.AllowedMentions.none()
        raw_text = (raw_input or "").strip()
        if not raw_text:
            example_text = "女友最愛吃抹茶" if self.settings.enable_japanese_mode else "我對海鮮過敏"
            await ctx.send(
                f"❓ 請輸入要記住的事實，例如：`!remember {example_text}` 或 `!remember shared 每週六晚上八點固定打團`",
                allowed_mentions=no_mention,
            )
            return

        default_scope = (
            assistant_db.MEMORY_SCOPE_SHARED
            if self.settings.enable_japanese_mode
            else assistant_db.MEMORY_SCOPE_PERSONAL
        )
        target_scope = default_scope
        clean_mem = raw_text

        parts = raw_text.split(None, 1)
        first_tok = parts[0].strip().lower()
        if first_tok in _EXPLICIT_MEMORY_SCOPE_TOKENS:
            if len(parts) == 1 or not parts[1].strip():
                await ctx.send(
                    f"❓ 請在 `{parts[0]}` 後面輸入要記住的內容，例如：`!remember {parts[0]} 每週六晚上八點固定打團`",
                    allowed_mentions=no_mention,
                )
                return
            parsed_scope = assistant_db.normalize_memory_scope(first_tok)
            if parsed_scope:
                target_scope = parsed_scope
                clean_mem = parts[1].strip()

        if self.settings.enable_safety_guardrail:
            inj = safety_guardrail.check_memory_content_safety(
                clean_mem,
                enable_japanese_mode=self.settings.enable_japanese_mode,
                max_chars=assistant_db.MAX_MEMORY_CONTENT_CHARS,
            )
            if not inj.allowed:
                await ctx.send(
                    inj.reply or "⚠️ 內容包含不允許的指令語法或過長。",
                    allowed_mentions=no_mention,
                )
                return

        is_mod_or_owner = await self._has_community_mod_or_owner(ctx)
        res = await asyncio.to_thread(
            assistant_db.save_memory,
            clean_mem,
            user_name=ctx.author.display_name,
            user_id=ctx.author.id,
            scope=target_scope,
            is_admin_or_owner=is_mod_or_owner,
            enable_japanese_mode=self.settings.enable_japanese_mode,
        )
        scope_label = (
            "個人記憶"
            if res.get("scope") == assistant_db.MEMORY_SCOPE_PERSONAL
            else "共用記憶"
        )
        status = res.get("status")
        if status == "created":
            await ctx.send(
                f"🧠 已存入**{scope_label}** **#{res['id']}**：{str(res['content'])[:1500]}",
                allowed_mentions=no_mention,
            )
        elif status == "duplicate":
            await ctx.send(
                f"♻️ **{scope_label}**已有相同內容（**#{res['id']}**），已更新時間戳：{str(res['content'])[:1500]}",
                allowed_mentions=no_mention,
            )
        elif status == "quota_exceeded":
            await ctx.send(
                f"⚠️ {res.get('message') or '長期記憶數量已達上限。'}",
                allowed_mentions=no_mention,
            )
        else:
            prefix = "🧠" if res.get("ok") else "❌"
            await ctx.send(
                f"{prefix} {res.get('message') or '無法儲存長期記憶。'}",
                allowed_mentions=no_mention,
            )

    @commands.command(name="memory", aliases=["mem", "memories"])
    async def memory_command(self, ctx: commands.Context, action: str = None, *, arg: str = None):
        """雙層長期記憶庫管理指令（個人記憶與共用記憶）。"""
        if not is_target_channel(ctx.channel, self.settings):
            return

        no_mention = discord.AllowedMentions.none()
        act = (action or "").strip().lower()
        arg_clean = (arg or "").strip()

        list_actions = ("", "list", "show", "ls", "all", "全部")
        scope_list_actions = ("me", "personal", "個人", "shared", "group", "群組")
        is_list_request = (act in list_actions) or (act in scope_list_actions and not arg_clean)

        if is_list_request:
            scope_filter = act
            if act in ("list", "show", "ls") and arg_clean.lower() in scope_list_actions:
                scope_filter = arg_clean.lower()

            show_personal = scope_filter not in ("shared", "group", "群組")
            show_shared = scope_filter not in ("me", "personal", "個人")

            personal_mems = (
                await asyncio.to_thread(
                    assistant_db.get_all_memories,
                    scope=assistant_db.MEMORY_SCOPE_PERSONAL,
                    user_id=ctx.author.id,
                )
                if show_personal
                else []
            )
            shared_mems = (
                await asyncio.to_thread(
                    assistant_db.get_all_memories,
                    scope=assistant_db.MEMORY_SCOPE_SHARED,
                )
                if show_shared
                else []
            )

            if not personal_mems and not shared_mems:
                if show_personal and not show_shared:
                    await ctx.send(
                        "🧠 你目前還沒有個人長期記憶。可以輸入 `!remember <事實>` 來記錄！",
                        allowed_mentions=no_mention,
                    )
                elif show_shared and not show_personal:
                    await ctx.send(
                        "🧠 目前共用長期記憶庫是空的。可以輸入 `!remember shared <共識>` 來記錄！",
                        allowed_mentions=no_mention,
                    )
                else:
                    await ctx.send(
                        "🧠 目前長期記憶庫是空的。可以在聊天中隨口說「記住喔，我喜歡...」，"
                        "或輸入 `!remember <事實>`（個人）／`!remember shared <共識>`（共用）來記錄！",
                        allowed_mentions=no_mention,
                    )
                return

            mem_title = "🧠 情侶長期記憶庫" if self.settings.enable_japanese_mode else "🧠 群組長期記憶與共識庫"
            embed = discord.Embed(title=mem_title, color=0xBDB2FF)

            if show_personal:
                p_name = (
                    f"👤 {ctx.author.display_name} 的個人長期記憶"
                    f"（{len(personal_mems)}/{assistant_db.MAX_PERSONAL_MEMORIES_PER_USER}）"
                )
                if personal_mems:
                    p_lines = []
                    for m in personal_mems:
                        mm_dd = str(m.get("updated_at") or m.get("created_at") or "")[5:10]
                        date_part = f"[{mm_dd}] " if mm_dd else ""
                        p_lines.append(f"**#{m['id']}** {date_part}{m['content']}")
                    p_val = truncate_embed_text("\n".join(p_lines), max_len=950)
                else:
                    p_val = "（尚無個人長期記憶，可用 `!remember personal <內容>` 新增）"
                embed.add_field(name=truncate_embed_text(p_name, max_len=250), value=p_val, inline=False)

            if show_shared:
                s_prefix = "💑 情侶共同長期記憶" if self.settings.enable_japanese_mode else "🌐 群組共用長期記憶"
                s_name = f"{s_prefix}（{len(shared_mems)}/{assistant_db.MAX_SHARED_MEMORIES_TOTAL}）"
                if shared_mems:
                    s_lines = []
                    for m in shared_mems:
                        mm_dd = str(m.get("updated_at") or m.get("created_at") or "")[5:10]
                        date_part = f"[{mm_dd}] " if mm_dd else ""
                        uname = str(m.get("user_name") or "").strip()
                        user_part = f"[{uname}] " if uname else ""
                        s_lines.append(f"**#{m['id']}** {date_part}{user_part}{m['content']}")
                    s_val = truncate_embed_text("\n".join(s_lines), max_len=950)
                else:
                    s_val = "（尚無共用長期記憶，可用 `!remember shared <內容>` 新增）"
                embed.add_field(name=truncate_embed_text(s_name, max_len=250), value=s_val, inline=False)

            embed.set_footer(
                text="💡 新增個人/共用：!remember [shared] <內容>｜更新：!memory edit <編號> <新內容>｜刪除：!forget <編號>"
            )
            await ctx.send(embed=embed, allowed_mentions=no_mention)
            return

        if act in ("add", "new", "+"):
            await self._handle_memory_add(ctx, arg)

        elif act in ("edit", "update", "replace", "修改", "更新"):
            parts = arg_clean.split(None, 1)
            id_tok = parts[0].lstrip("#") if parts else ""
            new_content = parts[1].strip() if len(parts) > 1 else ""
            if not id_tok.isdigit() or not new_content:
                await ctx.send(
                    "❓ 用法：`!memory edit <編號> <新內容>`，例如：`!memory edit 3 改為每週日晚上八點打團`",
                    allowed_mentions=no_mention,
                )
                return

            mid = int(id_tok)
            if self.settings.enable_safety_guardrail:
                inj = safety_guardrail.check_memory_content_safety(
                    new_content,
                    enable_japanese_mode=self.settings.enable_japanese_mode,
                    max_chars=assistant_db.MAX_MEMORY_CONTENT_CHARS,
                )
                if not inj.allowed:
                    await ctx.send(
                        inj.reply or "⚠️ 內容包含不允許的指令語法或過長。",
                        allowed_mentions=no_mention,
                    )
                    return

            is_mod_or_owner = await self._has_community_mod_or_owner(ctx)
            res = await asyncio.to_thread(
                assistant_db.save_memory,
                new_content,
                user_name=ctx.author.display_name,
                user_id=ctx.author.id,
                replace_id=mid,
                is_admin_or_owner=is_mod_or_owner,
                enable_japanese_mode=self.settings.enable_japanese_mode,
            )
            if res.get("ok"):
                scope_label = (
                    "個人記憶"
                    if res.get("scope") == assistant_db.MEMORY_SCOPE_PERSONAL
                    else "共用記憶"
                )
                await ctx.send(
                    f"✏️ 已更新**{scope_label}** **#{res['id']}**：{str(res['content'])[:1500]}",
                    allowed_mentions=no_mention,
                )
            elif res.get("status") == "forbidden":
                await ctx.send(f"🔒 {res.get('message')}", allowed_mentions=no_mention)
            else:
                await ctx.send(
                    f"❌ {res.get('message') or f'找不到記憶編號 #{mid}。'}",
                    allowed_mentions=no_mention,
                )

        elif act in ("del", "delete", "rm", "forget", "-", "刪除"):
            id_tok = arg_clean.lstrip("#")
            if not id_tok.isdigit():
                await ctx.send("❓ 請輸入要刪除的記憶編號，例如：`!forget 1`", allowed_mentions=no_mention)
                return
            mid = int(id_tok)
            is_mod_or_owner = await self._has_community_mod_or_owner(ctx)
            ok, msg, deleted_row = await asyncio.to_thread(
                assistant_db.delete_memory_with_permission,
                mid,
                requester_id=ctx.author.id,
                requester_name=ctx.author.display_name,
                is_admin_or_owner=is_mod_or_owner,
                enable_japanese_mode=self.settings.enable_japanese_mode,
            )
            if ok:
                scope_label = (
                    "個人"
                    if (deleted_row or {}).get("scope") == assistant_db.MEMORY_SCOPE_PERSONAL
                    else "共用"
                )
                await ctx.send(f"🗑️ 已從{scope_label}長期記憶庫刪除 **#{mid}**。", allowed_mentions=no_mention)
            elif deleted_row is not None:
                await ctx.send(f"🔒 {msg}", allowed_mentions=no_mention)
            else:
                await ctx.send(f"❌ {msg}", allowed_mentions=no_mention)
        else:
            full_content = f"{action} {arg}" if arg else action
            await self._handle_memory_add(ctx, full_content)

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
        if not is_target_channel(ctx.channel, self.settings):
            return

        no_mention = discord.AllowedMentions.none()
        is_thread = isinstance(ctx.channel, discord.Thread)
        source_cid = (
            self.settings.target_channel_id
            if (
                self.settings.enable_japanese_mode
                and not is_thread
                and ctx.channel.id == self.settings.tts_channel_id
            )
            else ctx.channel.id
        )

        act = (action or "").strip().lower()
        if act in ("clear", "reset", "del", "清除"):
            if not self.settings.enable_japanese_mode and not await self._has_community_mod_or_owner(ctx):
                await ctx.send(
                    "🔒 社群模式下僅限管理員（管理訊息權限）或機器人擁有者可清除滾動對話摘要。",
                    allowed_mentions=no_mention,
                )
                return
            deleted = await asyncio.to_thread(assistant_db.delete_channel_summary, source_cid)
            if deleted:
                await ctx.send(
                    "🧹 已清除此頻道的滾動對話摘要快取（不會影響既有的近期原文視窗與長期記憶）。",
                    allowed_mentions=no_mention,
                )
            else:
                await ctx.send("ℹ️ 此頻道目前沒有已儲存的滾動對話摘要。", allowed_mentions=no_mention)
            return

        reset_after = await asyncio.to_thread(get_effective_reset_timestamp, source_cid)
        summary_row = await asyncio.to_thread(
            context_summary.get_valid_channel_summary,
            source_cid,
            reset_after,
        )
        personal_mems = await asyncio.to_thread(
            assistant_db.get_all_memories,
            scope=assistant_db.MEMORY_SCOPE_PERSONAL,
            user_id=ctx.author.id,
        )
        shared_mems = await asyncio.to_thread(
            assistant_db.get_all_memories,
            scope=assistant_db.MEMORY_SCOPE_SHARED,
        )

        base_limit = (
            self.settings.thread_window_limit
            if is_thread
            else self.settings.sliding_window_limit
        )
        summary_active = bool(self.settings.enable_rolling_summary and summary_row)
        effective_recent_limit = (
            min(base_limit, self.settings.rolling_summary_recent_limit)
            if summary_active
            else base_limit
        )
        window_label = "討論串視窗 (`THREAD_WINDOW_LIMIT`)" if is_thread else "頻道視窗 (`SLIDING_WINDOW_LIMIT`)"
        window_val = (
            f"• 類型：{window_label}\n"
            f"• 原始上限：**{base_limit}** 則｜目前實際載入近期原文上限：**{effective_recent_limit}** 則\n"
            f"• 回覆鏈追蹤深度：`{self.settings.reply_chain_max_depth}` 層"
        )

        if reset_after is not None:
            reset_taipei = (
                reset_after.astimezone(assistant_db.TZ_TAIPEI)
                if reset_after.tzinfo is not None
                else reset_after
            )
            reset_val = f"⛔ 生效中（`{reset_taipei.strftime('%Y-%m-%d %H:%M:%S')}` 起，可用 `!unreset` 復原）"
        else:
            reset_val = "✅ 無生效中的重設標記（正常接續對話歷史）"

        if not self.settings.enable_rolling_summary:
            summary_val = "⚪ 目前未啟用較早對話摘要"
            owner_summary_val = "⚪ 已停用（`ENABLE_ROLLING_SUMMARY=false`）"
        elif summary_row:
            covered_count = int(summary_row.get("covered_msg_count") or 0)
            updated_at = str(summary_row.get("updated_at") or "").strip() or "未知"
            raw_sum = str(summary_row.get("summary_text") or "").strip()
            preview = truncate_embed_text(raw_sum, max_len=min(context_summary.SUMMARY_MAX_CHARS, 700))
            quoted_preview = "\n".join(f"> {line}" for line in preview.splitlines()) if preview else "> （空白）"
            summary_val = f"🟢 生效中（更新於 `{updated_at}`）\n{quoted_preview}"
            owner_summary_val = (
                f"🟢 生效中（已壓縮 **{covered_count}** 則較早訊息｜"
                f"觸發閾值：`{self.settings.rolling_summary_trigger_messages}` 則｜"
                f"摘要啟用後近期原文上限：`{self.settings.rolling_summary_recent_limit}` 則）"
            )
        else:
            summary_val = "🟡 尚未產生摘要（累積較多對話後會自動整理）"
            owner_summary_val = (
                f"🟡 尚未產生（觸發閾值：`{self.settings.rolling_summary_trigger_messages}` 則溢出舊訊息｜"
                f"摘要啟用後近期原文上限：`{self.settings.rolling_summary_recent_limit}` 則）"
            )

        quota_val = (
            f"• 個人記憶（{ctx.author.display_name}）：**{len(personal_mems)} / {assistant_db.MAX_PERSONAL_MEMORIES_PER_USER}** 筆\n"
            f"• 共用記憶：**{len(shared_mems)} / {assistant_db.MAX_SHARED_MEMORIES_TOTAL}** 筆"
        )

        embed = discord.Embed(title="🧭 頻道記憶與上下文狀態", color=0x60A5FA)
        embed.add_field(name="🔄 !reset 重設狀態", value=truncate_embed_text(reset_val, max_len=950), inline=False)
        embed.add_field(name="🗜️ 滾動對話摘要", value=truncate_embed_text(summary_val, max_len=950), inline=False)
        embed.add_field(name="🧠 長期記憶配額", value=truncate_embed_text(quota_val, max_len=950), inline=False)
        embed.set_footer(text="💡 復原重設：!unreset｜清除摘要：!context clear｜管理記憶：!memory")

        owner_embed = discord.Embed(title="🔍 上下文視窗與摘要參數（僅擁有者可見）", color=0x38BDF8)
        owner_embed.add_field(name="🪟 滑動視窗設定", value=truncate_embed_text(window_val, max_len=950), inline=False)
        owner_embed.add_field(name="🗜️ 滾動摘要參數", value=truncate_embed_text(owner_summary_val, max_len=950), inline=False)

        await send_with_owner_details(
            ctx,
            bot=self.bot,
            settings=self.settings,
            public_embed=embed,
            owner_embed=owner_embed,
            button_label="🔒 檢視視窗參數（僅擁有者）",
            allowed_mentions=no_mention,
        )

    async def _extract_reply_context_for_feedback(self, message: discord.Message) -> str:
        """從使用者回覆的訊息截取現場脈絡摘錄（不顯示任何回報者身分）。"""
        ref = getattr(message, "reference", None)
        if ref is None:
            return ""
        ref_msg = getattr(ref, "resolved", None)
        if not isinstance(ref_msg, discord.Message) and not (
            hasattr(ref_msg, "content") or hasattr(ref_msg, "embeds")
        ):
            ref_msg = None
            ref_id = getattr(ref, "message_id", None)
            if ref_id and hasattr(message.channel, "fetch_message"):
                try:
                    ref_msg = await message.channel.fetch_message(ref_id)
                except Exception:
                    ref_msg = None
        if ref_msg is None:
            return ""
        parts: list[str] = []
        raw_clean = getattr(ref_msg, "clean_content", None)
        raw_plain = getattr(ref_msg, "content", None)
        text_body = (
            raw_clean if isinstance(raw_clean, str) and raw_clean.strip()
            else (raw_plain if isinstance(raw_plain, str) else "")
        ).strip()
        if text_body:
            parts.append(text_body[:350])
        embeds = getattr(ref_msg, "embeds", None)
        if isinstance(embeds, (list, tuple)) and embeds:
            emb = embeds[0]
            emb_title = getattr(emb, "title", None)
            emb_desc = getattr(emb, "description", None)
            emb_joined = "｜".join(
                x for x in (
                    emb_title.strip() if isinstance(emb_title, str) else "",
                    emb_desc.strip() if isinstance(emb_desc, str) else "",
                ) if x
            )
            if emb_joined:
                parts.append(emb_joined[:250])
        excerpt = "\n".join(parts).strip()
        if not excerpt:
            return ""
        raw_url = getattr(ref_msg, "jump_url", None)
        ref_url = raw_url.strip() if isinstance(raw_url, str) else ""
        header = f"[被回覆訊息] ({ref_url})" if ref_url else "[被回覆訊息]"
        return f"{header}\n{excerpt}"[:550]

    @commands.command(name="feedback", aliases=["fb", "回報", "建議"])
    async def feedback_command(self, ctx: commands.Context, action: str = None, *, arg: str = None):
        """非即時回饋／建議信箱與公開看板（嚴格隱藏回報者身分且永不提及回報者）。"""
        if not is_target_channel(ctx.channel, self.settings) and not await is_bot_owner(
            self.bot, self.settings, ctx.author
        ):
            return

        no_mention = discord.AllowedMentions.none()
        act_raw = (action or "").strip()
        act = act_raw.lower()

        # 1. 公開看板：!feedback / !feedback list [status/category]
        if not act_raw or act in ("list", "ls", "show", "清單", "列表"):
            status_filter = "open"
            category_filter: Optional[str] = None
            status_token_map = {
                "open": "open",
                "active": "open",
                "pending": "open",
                "待處理": "open",
                "triaged": "triaged",
                "排程": "triaged",
                "已確認": "triaged",
                "resolved": "resolved",
                "done": "resolved",
                "fixed": "resolved",
                "已解決": "resolved",
                "已完成": "resolved",
                "wontfix": "wontfix",
                "closed": "wontfix",
                "暫不處理": "wontfix",
                "已關閉": "wontfix",
                "all": "all",
                "全部": "all",
            }
            for tok in (arg or "").split():
                low = tok.strip().lower()
                if low in status_token_map:
                    status_filter = status_token_map[low]
                elif low in assistant_db.FEEDBACK_CATEGORY_ALIASES:
                    category_filter = assistant_db.FEEDBACK_CATEGORY_ALIASES[low]

            view = FeedbackListView(status_filter=status_filter, category_filter=category_filter)
            embed = await view.reload_data()
            sent = await ctx.send(embed=embed, view=view, allowed_mentions=no_mention)
            view.message = sent
            return

        # 2. 公開詳情：!feedback view <編號> 或 !feedback #<編號>
        if act in ("view", "detail", "查看", "詳情") or (act_raw.lstrip("#").isdigit() and not (arg or "").strip()):
            id_token = (arg or "").strip().lstrip("#") if act in ("view", "detail", "查看", "詳情") else act_raw.lstrip("#")
            if not id_token.isdigit():
                await ctx.send("❓ 請輸入要查看的回饋編號，例如：`!feedback view 3`", allowed_mentions=no_mention)
                return
            fid = int(id_token)
            report = await asyncio.to_thread(assistant_db.get_feedback_report, fid)
            if not report:
                await ctx.send(f"❌ 找不到回饋編號 **#{fid}**。", allowed_mentions=no_mention)
                return
            await ctx.send(embed=build_feedback_detail_embed(report), allowed_mentions=no_mention)
            return

        # 3. 狀態管理（管理員或機器人擁有者）：done / triage / close / reopen
        status_action_map = {
            "done": ("resolved", "✅ 已解決"),
            "resolve": ("resolved", "✅ 已解決"),
            "resolved": ("resolved", "✅ 已解決"),
            "fixed": ("resolved", "✅ 已解決"),
            "完成": ("resolved", "✅ 已解決"),
            "已修": ("resolved", "✅ 已解決"),
            "triage": ("triaged", "🔵 已確認／排程中"),
            "confirm": ("triaged", "🔵 已確認／排程中"),
            "accept": ("triaged", "🔵 已確認／排程中"),
            "確認": ("triaged", "🔵 已確認／排程中"),
            "排程": ("triaged", "🔵 已確認／排程中"),
            "close": ("wontfix", "⚪ 暫不處理／關閉"),
            "wontfix": ("wontfix", "⚪ 暫不處理／關閉"),
            "reject": ("wontfix", "⚪ 暫不處理／關閉"),
            "關閉": ("wontfix", "⚪ 暫不處理／關閉"),
            "reopen": ("open", "🟡 重新開啟"),
            "重開": ("open", "🟡 重新開啟"),
        }
        if act in status_action_map:
            if not await self._has_community_mod_or_owner(ctx):
                await ctx.send("🔒 僅限伺服器管理員或機器人擁有者可更新回饋處理狀態。", allowed_mentions=no_mention)
                return
            parts = (arg or "").strip().split(None, 1)
            if not parts or not parts[0].lstrip("#").isdigit():
                await ctx.send(f"❓ 請輸入回饋編號，例如：`!feedback {act} 3 已修正`", allowed_mentions=no_mention)
                return
            fid = int(parts[0].lstrip("#"))
            note = parts[1].strip() if len(parts) > 1 else ""
            target_status, label = status_action_map[act]
            updated = await asyncio.to_thread(assistant_db.update_feedback_status, fid, target_status, note)
            if not updated:
                await ctx.send(f"❌ 找不到回饋編號 **#{fid}**。", allowed_mentions=no_mention)
                return
            note_part = f"\n└ 備註：{str(updated['resolution_note'])[:400]}" if updated.get("resolution_note") else ""
            await ctx.send(
                f"{label} 回饋 **#{fid}**（{str(updated['summary'])[:120]}）{note_part}",
                allowed_mentions=no_mention,
            )
            return

        # 4. 刪除回饋（管理員或擁有者）
        if act in ("del", "delete", "rm", "刪除"):
            if not await self._has_admin_or_owner(ctx):
                await ctx.send("🔒 僅限伺服器管理員（管理訊息/管理伺服器權限）或機器人擁有者可刪除回饋紀錄。", allowed_mentions=no_mention)
                return
            id_token = (arg or "").strip().lstrip("#")
            if not id_token.isdigit():
                await ctx.send("❓ 請輸入要刪除的回饋編號，例如：`!feedback del 3`", allowed_mentions=no_mention)
                return
            fid = int(id_token)
            if await asyncio.to_thread(assistant_db.delete_feedback_report, fid):
                await ctx.send(f"🗑️ 已刪除回饋紀錄 **#{fid}**。", allowed_mentions=no_mention)
            else:
                await ctx.send(f"❌ 找不到回饋編號 **#{fid}**。", allowed_mentions=no_mention)
            return

        # 5. 匯出 Markdown（管理員或擁有者，隱藏回報者身分）
        if act in ("export", "匯出"):
            if not await self._has_admin_or_owner(ctx):
                await ctx.send("🔒 僅限伺服器管理員或機器人擁有者可匯出回饋清單。", allowed_mentions=no_mention)
                return
            exp_status = "open"
            exp_cat: Optional[str] = None
            for tok in (arg or "").split():
                low = tok.strip().lower()
                if low in ("all", "open", "triaged", "resolved", "wontfix"):
                    exp_status = low
                elif low in assistant_db.FEEDBACK_CATEGORY_ALIASES:
                    exp_cat = assistant_db.FEEDBACK_CATEGORY_ALIASES[low]
            reports = await asyncio.to_thread(
                assistant_db.list_feedback_reports, status=exp_status, category=exp_cat, limit=300
            )
            md = assistant_db.format_feedback_markdown(reports, include_reporter=False)
            fp = io.BytesIO(md.encode("utf-8"))
            await ctx.send(
                content=f"📤 已匯出 {len(reports)} 筆回饋（狀態：`{exp_status}`）。",
                file=discord.File(fp, filename="feedback_export.md"),
                allowed_mentions=no_mention,
            )
            return

        # 6. 提交新回饋 / 建議（全體成員可用）
        category_hint = "feature" if (getattr(ctx, "invoked_with", "") or "").lower() == "建議" else ""
        if act in ("add", "new", "+"):
            raw_body = (arg or "").strip()
            if not raw_body:
                await ctx.send("❓ 請輸入想回報的問題或建議內容，例如：`!feedback wiki 聖誕工坊資料有誤` 或 `!建議 新增自動計算功能`", allowed_mentions=no_mention)
                return
            first_tok, *rest_toks = raw_body.split(None, 1)
            if rest_toks and first_tok.lower() in assistant_db.FEEDBACK_CATEGORY_ALIASES:
                category_hint = assistant_db.FEEDBACK_CATEGORY_ALIASES[first_tok.lower()]
                body = rest_toks[0].strip()
            else:
                body = raw_body
        else:
            if (arg or "").strip() and act in assistant_db.FEEDBACK_CATEGORY_ALIASES:
                category_hint = assistant_db.FEEDBACK_CATEGORY_ALIASES[act]
                body = arg.strip()
            else:
                body = f"{act_raw} {arg}".strip() if arg else act_raw

        if not body:
            await ctx.send("❓ 請輸入要回饋或建議的內容。", allowed_mentions=no_mention)
            return

        if len(body) > 1200:
            await ctx.send("⚠️ 回饋內容請控制在 1200 字元以內。", allowed_mentions=no_mention)
            return

        excerpt = await self._extract_reply_context_for_feedback(ctx.message)
        summary = " ".join(body.split())[:80]
        norm_cat = assistant_db.normalize_feedback_category(category_hint, body)
        fid, status = await asyncio.to_thread(
            assistant_db.add_feedback_report,
            summary=summary,
            detail=body,
            category=norm_cat,
            source="command",
            reporter_id=getattr(ctx.author, "id", 0),
            reporter_name=getattr(ctx.author, "display_name", ""),
            channel_id=getattr(ctx.channel, "id", 0),
            message_jump_url=str(getattr(ctx.message, "jump_url", "") or ""),
            context_excerpt=excerpt,
            cooldown_seconds=15,
        )
        cat_label = assistant_db.FEEDBACK_CATEGORY_LABELS.get(norm_cat, norm_cat)
        if status == "created" and fid:
            await ctx.send(
                f"📮 已收錄非即時回饋 **#{fid}**（{cat_label}），後續將由開發者離線審核處理。可隨時用 `!feedback list` 查看處理進度。",
                allowed_mentions=no_mention,
            )
        elif status == "duplicate" and fid:
            await ctx.send(
                f"📮 已整合至既有尚待處理回饋 **#{fid}**，無需重複提交。可隨時用 `!feedback list` 查看進度。",
                allowed_mentions=no_mention,
            )
        elif status == "rate_limited":
            await ctx.send("⏳ 剛剛才剛提交過一筆回饋，請稍候片刻再試。", allowed_mentions=no_mention)
        else:
            await ctx.send("❓ 請輸入有效的回饋內容。", allowed_mentions=no_mention)

    async def cog_command_error(self, ctx: commands.Context, error: commands.CommandError) -> None:
        if isinstance(error, (commands.MissingRequiredArgument, commands.BadArgument)):
            if is_target_channel(ctx.channel, self.settings):
                await ctx.send(f"❓ 指令參數格式不正確，請輸入 `!help` 查看用法。")
            return
        self.logger.error(f"❌ AssistantCog 指令執行錯誤 ({ctx.command}): {error}", exc_info=error)

    @commands.command(name="help", aliases=["指令", "說明"])
    async def help_command(self, ctx: commands.Context, *, topic: Optional[str] = None):
        """查看指令手冊（依啟用模組動態顯示，並支援互動選單與 !help <分類>）。"""
        if not is_target_channel(ctx.channel, self.settings) and not await is_bot_owner(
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

        view = HelpView(self.settings, bot_name=bot_name, current_topic=topic_key)
        sent_msg = await ctx.send(
            embed=view.build_embed(),
            view=view,
            allowed_mentions=discord.AllowedMentions.none(),
        )
        view.message = sent_msg

    @commands.command(name="blacklist", aliases=["bl", "黑名單", "封鎖"])
    async def blacklist_command(
        self,
        ctx: commands.Context,
        action: Optional[str] = None,
        *,
        arg: Optional[str] = None,
    ):
        """管理機器人黑名單（!blacklist [list|add|remove] ...）。"""
        no_mention = discord.AllowedMentions.none()
        is_owner = await is_bot_owner(self.bot, self.settings, ctx.author)
        is_admin = is_owner or await self._has_admin_or_owner(ctx)
        if not is_admin:
            if is_target_channel(ctx.channel, self.settings):
                await ctx.send(
                    "🔒 僅限伺服器管理員或機器人擁有者可使用黑名單指令。",
                    allowed_mentions=no_mention,
                )
            return

        guild_id = ctx.guild.id if ctx.guild else 0
        act = (action or "").strip().lower()

        if not act or act in ("list", "ls", "show", "清單"):
            guild_entries = (
                await asyncio.to_thread(
                    assistant_db.list_bot_blacklist,
                    guild_id=guild_id,
                    include_global=False,
                )
                if guild_id
                else []
            )
            guild_title = (
                f"🚫 {ctx.guild.name} 機器人黑名單"
                if ctx.guild is not None
                else "🚫 機器人黑名單管理"
            )
            if guild_entries:
                guild_desc = _format_blacklist_lines(guild_entries)
            elif ctx.guild is not None:
                guild_desc = "目前本伺服器沒有黑名單紀錄。"
            else:
                guild_desc = "ℹ️ 請於目標伺服器頻道執行以檢視該伺服器黑名單。"

            public_embed = discord.Embed(
                title=guild_title,
                description=guild_desc,
                color=0xEF4444 if guild_entries else 0x64748B,
            )
            public_embed.set_footer(text="💡 新增：!blacklist add @使用者 [原因]｜解除：!blacklist remove @使用者")

            global_entries: list[dict] = []
            if is_owner:
                raw_global = await asyncio.to_thread(
                    assistant_db.list_bot_blacklist,
                    guild_id=0,
                    include_global=True,
                )
                global_entries = [e for e in raw_global if int(e.get("guild_id") or 0) == 0]

            if is_owner and global_entries:
                owner_embed = discord.Embed(
                    title="🌐 全服機器人黑名單（僅擁有者可見）",
                    description=_format_blacklist_lines(global_entries),
                    color=0xDC2626,
                )
                await send_with_owner_details(
                    ctx,
                    bot=self.bot,
                    settings=self.settings,
                    public_embed=public_embed,
                    owner_embed=owner_embed,
                    button_label="🔒 檢視全服黑名單（僅擁有者）",
                    allowed_mentions=no_mention,
                )
            else:
                await ctx.send(embed=public_embed, allowed_mentions=no_mention)
            return

        if act in ("add", "ban", "block", "+", "新增", "加入"):
            is_global = False
            rest_str = (arg or "").strip()
            if rest_str:
                first_tok, *tail = rest_str.split(None, 1)
                if first_tok.lower() in ("global", "全服"):
                    if not is_owner:
                        await ctx.send(
                            "🔒 僅限機器人擁有者可設定全服黑名單。",
                            allowed_mentions=no_mention,
                        )
                        return
                    is_global = True
                    rest_str = tail[0].strip() if tail else ""

            if not is_global and ctx.guild is None:
                await ctx.send(
                    "❓ 在私訊中新增黑名單請加上 `global`，例如：`!blacklist add global <使用者ID> [原因]`。",
                    allowed_mentions=no_mention,
                )
                return

            if not rest_str:
                await ctx.send(
                    "❓ 請指定要加入黑名單的使用者（@提及 或 使用者 ID），例如：`!blacklist add @使用者 [原因]`。",
                    allowed_mentions=no_mention,
                )
                return

            user_tok, *reason_tail = rest_str.split(None, 1)
            target_id = _parse_user_id(user_tok)
            if target_id is None:
                await ctx.send(
                    "❌ 無法辨識目標使用者，請使用 `@使用者` 或純數字使用者 ID。",
                    allowed_mentions=no_mention,
                )
                return

            reason = reason_tail[0].strip() if reason_tail else ""

            if target_id == ctx.author.id:
                await ctx.send("⚠️ 不能將自己加入黑名單。", allowed_mentions=no_mention)
                return

            bot_user = getattr(self.bot, "user", None)
            if bot_user is not None and target_id == getattr(bot_user, "id", None):
                await ctx.send("⚠️ 不能將機器人自己加入黑名單。", allowed_mentions=no_mention)
                return

            target_member = ctx.guild.get_member(target_id) if ctx.guild else None
            if target_member is None and getattr(ctx, "message", None):
                for m in (getattr(ctx.message, "mentions", None) or []):
                    if getattr(m, "id", None) == target_id:
                        target_member = m
                        break

            get_user_fn = getattr(self.bot, "get_user", None)
            cached_user = get_user_fn(target_id) if callable(get_user_fn) else None
            target_user_obj = target_member or cached_user or SimpleNamespace(id=target_id)
            if await is_bot_owner(self.bot, self.settings, target_user_obj):
                await ctx.send("🔒 禁止將機器人擁有者加入黑名單。", allowed_mentions=no_mention)
                return

            if not is_owner and target_member is not None:
                t_perms = getattr(target_member, "guild_permissions", None)
                if t_perms and (
                    getattr(t_perms, "administrator", False)
                    or getattr(t_perms, "manage_guild", False)
                ):
                    await ctx.send(
                        "🔒 一般管理員不能將具備伺服器管理權限的其他管理員加入黑名單。",
                        allowed_mentions=no_mention,
                    )
                    return

            target_display = ""
            if target_user_obj is not None and not isinstance(target_user_obj, SimpleNamespace):
                target_display = str(
                    getattr(target_user_obj, "display_name", None)
                    or getattr(target_user_obj, "name", None)
                    or ""
                )

            target_guild_id = 0 if is_global else guild_id
            await asyncio.to_thread(
                assistant_db.add_bot_blacklist,
                target_id,
                guild_id=target_guild_id,
                user_name=target_display,
                reason=reason,
                added_by_id=ctx.author.id,
                added_by_name=getattr(ctx.author, "display_name", str(ctx.author)),
            )
            scope_label = "全服黑名單" if is_global else "本伺服器黑名單"
            reason_note = f"\n└ 原因：{reason}" if reason else ""
            await ctx.send(
                f"🚫 已將 <@{target_id}> (`{target_id}`) 加入**{scope_label}**。{reason_note}",
                allowed_mentions=no_mention,
            )
            return

        if act in ("remove", "del", "rm", "unban", "unblock", "-", "移除", "解除"):
            is_global = False
            rest_str = (arg or "").strip()
            if rest_str:
                first_tok, *tail = rest_str.split(None, 1)
                if first_tok.lower() in ("global", "全服"):
                    if not is_owner:
                        await ctx.send(
                            "🔒 僅限機器人擁有者可操作全服黑名單。",
                            allowed_mentions=no_mention,
                        )
                        return
                    is_global = True
                    rest_str = tail[0].strip() if tail else ""

            if not is_global and ctx.guild is None:
                await ctx.send(
                    "❓ 在私訊中解除黑名單請加上 `global`，例如：`!blacklist remove global <使用者ID>`。",
                    allowed_mentions=no_mention,
                )
                return

            user_tok = rest_str.split()[0] if rest_str else None
            target_id = _parse_user_id(user_tok)
            if target_id is None:
                await ctx.send(
                    "❓ 請指定要解除黑名單的使用者（@提及 或 使用者 ID），例如：`!blacklist remove @使用者`。",
                    allowed_mentions=no_mention,
                )
                return

            target_guild_id = 0 if is_global else guild_id
            removed = await asyncio.to_thread(
                assistant_db.remove_bot_blacklist,
                target_id,
                guild_id=target_guild_id,
            )
            if removed:
                scope_label = "全服黑名單" if is_global else "本伺服器黑名單"
                await ctx.send(
                    f"✅ 已將 <@{target_id}> (`{target_id}`) 從**{scope_label}**移除。",
                    allowed_mentions=no_mention,
                )
                return

            if not is_global:
                global_hit = await asyncio.to_thread(
                    assistant_db.get_bot_blacklist_entry,
                    target_id,
                    guild_id=0,
                )
                if global_hit and int(global_hit.get("guild_id") or 0) == 0:
                    if is_owner:
                        await ctx.send(
                            f"ℹ️ <@{target_id}> (`{target_id}`) 不在本伺服器黑名單，但目前位於**全服黑名單**。"
                            f"若要解除全服封鎖，請使用 `!blacklist remove global {target_id}`。",
                            allowed_mentions=no_mention,
                        )
                    else:
                        await ctx.send(
                            f"🔒 <@{target_id}> (`{target_id}`) 不在本伺服器黑名單中，但其目前為**全服封鎖**狀態，"
                            f"須聯絡機器人擁有者才能解除。",
                            allowed_mentions=no_mention,
                        )
                    return

            scope_name = "全服" if is_global else "本伺服器"
            await ctx.send(
                f"ℹ️ <@{target_id}> (`{target_id}`) 目前不在{scope_name}黑名單中。",
                allowed_mentions=no_mention,
            )
            return

        await ctx.send(
            "❓ 用法：`!blacklist`（檢視名單）、`!blacklist add @使用者 [原因]`、`!blacklist remove @使用者`。",
            allowed_mentions=no_mention,
        )
