"""Todo, reminder commands, and reminder background loop Mixin for AssistantCog."""

import asyncio
import re
from datetime import datetime, timedelta
from typing import Optional

import discord
from discord.ext import commands

from cogs.reminder_views import ReminderActionView, format_recurrence_badge
from core.config import is_bot_owner, truncate_embed_text
from engines import assistant_tools

from ._deps import get_assistant_db, get_chat_pipeline

_DIRECT_RECURRENCE_PREFIXES = frozenset({
    "daily",
    "everyday",
    "每日",
    "每天",
    "天天",
    "weekdays",
    "weekday",
    "workdays",
    "平日",
    "工作日",
    "weekly",
    "每週",
    "每周",
    "monthly",
    "每月",
})


def _extract_time_and_content(raw_text: str) -> tuple[Optional[datetime], str]:
    """Extract leading time specification and remaining reminder content."""
    text = raw_text.strip()
    if not text:
        return None, ""
    parts = text.split(None, 2)
    if (
        len(parts) >= 3
        and re.match(r"^\d{4}[-/]\d{1,2}[-/]\d{1,2}$", parts[0])
        and re.match(r"^\d{1,2}:\d{2}(:\d{2})?$", parts[1])
    ):
        dt = assistant_tools.parse_time_argument(f"{parts[0]} {parts[1]}")
        if dt:
            return dt, parts[2].strip()
    single_parts = text.split(None, 1)
    if len(single_parts) == 2:
        dt = assistant_tools.parse_time_argument(single_parts[0])
        if dt:
            return dt, single_parts[1].strip()
    return None, text


def _parse_remind_args(
    time_spec: str,
    content: Optional[str],
    assistant_db,
) -> tuple[str, Optional[datetime], str, Optional[str]]:
    """Parse !remind arguments into (recurrence_rule, target_dt, clean_content, error_message)."""
    spec = time_spec.strip()
    spec_lower = spec.lower()
    now = datetime.now(assistant_db.TZ_TAIPEI)

    rec_rule = ""
    rest = (content or "").strip()

    if spec_lower == "every":
        if not rest:
            return (
                "",
                None,
                "",
                "❓ 請提供重複週期、時間與內容，例如：`/remind every schedule:daily time_spec:09:00 content:喝水` 或 `/remind every schedule:2h content:站起來活動`",
            )
        rule_parts = rest.split(None, 1)
        raw_rule = rule_parts[0]
        rest = rule_parts[1].strip() if len(rule_parts) > 1 else ""
        if raw_rule.isdigit() and rest:
            next_parts = rest.split(None, 1)
            combined_rule = f"{raw_rule}{next_parts[0]}"
            if assistant_db.parse_recurrence_spec(combined_rule):
                raw_rule = combined_rule
                rest = next_parts[1].strip() if len(next_parts) > 1 else ""
        parsed_rule = assistant_db.parse_recurrence_spec(raw_rule)
        if not parsed_rule:
            return (
                "",
                None,
                "",
                f"❌ 無法辨識重複週期「{raw_rule[:100]}」，支援：`daily / 每日`、`weekdays / 平日`、`weekly / 每週`、`monthly / 每月` 或 `2h / 30m / 3d`",
            )
        rec_rule = parsed_rule
    elif spec_lower.startswith("every") and assistant_db.parse_recurrence_spec(spec):
        rec_rule = assistant_db.parse_recurrence_spec(spec) or ""
    elif spec_lower in _DIRECT_RECURRENCE_PREFIXES:
        rec_rule = assistant_db.parse_recurrence_spec(spec) or ""

    if rec_rule:
        if not rest:
            return (
                "",
                None,
                "",
                "❓ 請提供提醒內容（以及必要時的開始時間），例如：`/remind every schedule:daily time_spec:09:00 content:喝水` 或 `/remind every schedule:2h content:站起來活動`",
            )
        if rec_rule.startswith("every:"):
            first_tok = rest.split(None, 1)[0]
            explicit_dt, explicit_body = _extract_time_and_content(rest)
            if explicit_dt and explicit_body and (":" in first_tok or "-" in first_tok or "/" in first_tok):
                target_dt = explicit_dt
                clean_rem = explicit_body
            else:
                target_dt = assistant_db.compute_next_recurrence(now, rec_rule, now=now)
                clean_rem = rest
        else:
            target_dt, clean_rem = _extract_time_and_content(rest)
            if not target_dt or not clean_rem:
                return (
                    "",
                    None,
                    "",
                    f"❓ 請指定提醒時間與內容，例如：`/remind every schedule:{spec} time_spec:09:00 content:喝水`",
                )
            if rec_rule == "weekdays":
                while target_dt.weekday() >= 5:
                    target_dt += timedelta(days=1)

        if not target_dt or target_dt <= now:
            return ("", None, "", "❌ 設定的時間已經過去了，請設定未來的時間。")
        return (rec_rule, target_dt, clean_rem, None)

    if not rest:
        return (
            "",
            None,
            "",
            "❓ 請提供提醒時間與內容，例如：`/remind add time_spec:10m content:關火`、`/remind add time_spec:18:30 content:倒垃圾` 或 `/remind every schedule:daily time_spec:09:00 content:喝水`",
        )

    target_dt = assistant_tools.parse_time_argument(spec)
    clean_rem = rest
    if re.match(r"^\d{4}[-/]\d{1,2}[-/]\d{1,2}$", spec):
        parts = clean_rem.split(None, 1)
        if len(parts) == 2 and re.match(r"^\d{1,2}:\d{2}(:\d{2})?$", parts[0]):
            combined_dt = assistant_tools.parse_time_argument(f"{spec} {parts[0]}")
            if combined_dt:
                target_dt = combined_dt
                clean_rem = parts[1].strip()

    if not target_dt:
        return (
            "",
            None,
            "",
            f"❌ 無法辨識時間格式「{time_spec[:200]}」，請嘗試：`10m`、`2h`、`18:30`、`2026-10-31 15:00` 或 `每日 09:00`",
        )
    if target_dt <= now:
        return ("", None, "", "❌ 設定的時間已經過去了，請設定未來的時間。")
    return ("", target_dt, clean_rem, None)


class AssistantProductivityMixin:
    """Mixin implementing !todo, !remind, and reminder dispatch loop."""

    @staticmethod
    async def _finalize_failed_reminder(assistant_db, rem: dict) -> None:
        rem_id = rem["id"]
        if (rem.get("recurrence_rule") or "").strip():
            await asyncio.to_thread(
                assistant_db.stop_recurring_reminder,
                rem_id,
                enable_japanese_mode=True,
                is_admin=True,
            )
        else:
            await asyncio.to_thread(assistant_db.mark_reminder_sent, rem_id)

    async def _run_reminder_check_loop(self):
        """背景定時排程：每 10 秒檢查是否有到期的提醒事項並推播至 Discord。"""
        assistant_db = get_assistant_db()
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
                    rec_rule = (rem.get("recurrence_rule") or "").strip()
                    desc_text = f"**{rem['content']}**"
                    if rec_rule:
                        badge = format_recurrence_badge(rec_rule)
                        cur_dt = assistant_db.parse_iso_datetime(rem["remind_at"]) or datetime.now(
                            assistant_db.TZ_TAIPEI
                        )
                        next_dt = assistant_db.compute_next_recurrence(cur_dt, rec_rule)
                        next_note = (
                            f"下次提醒：`{next_dt.strftime('%Y-%m-%d %H:%M')}`"
                            if next_dt
                            else "下次提醒：排程計算中"
                        )
                        desc_text += f"\n\n{badge} ｜ {next_note}"
                    embed = discord.Embed(
                        title="⏰ 提醒時間到了！",
                        description=truncate_embed_text(desc_text, max_len=3800),
                        color=0xFFD166,
                    )
                    footer_text = f"提醒 #{rem_id} • 來自 {rem['user_name']} 的定時提醒"
                    if origin_note:
                        footer_text += f" • {origin_note}"
                    embed.set_footer(text=footer_text[:2000])
                    view = ReminderActionView(
                        reminder_id=rem_id,
                        owner_user_id=rem["user_id"],
                        enable_japanese_mode=self.settings.enable_japanese_mode,
                        recurrence_rule=rec_rule,
                        settings=self.settings,
                        bot=self.bot,
                    )
                    sent_msg = await channel.send(content=user_ping, embed=embed, view=view)
                    view.message = sent_msg
                    self.logger.info(f"⏰ 已成功發送定時提醒給 {rem['user_name']} (ID: {rem_id}): {rem['content']}")
                await asyncio.to_thread(assistant_db.advance_or_complete_reminder, rem_id)
                self._reminder_fail_counts.pop(rem_id, None)
            except discord.HTTPException as e:
                status = getattr(e, "status", None)
                self.logger.error(f"❌ 發送定時提醒失敗 (ID: {rem_id}, status={status}): {e}")
                if status in (400, 403, 404):
                    await self._finalize_failed_reminder(assistant_db, rem)
                    self._reminder_fail_counts.pop(rem_id, None)
                else:
                    fails = self._reminder_fail_counts.get(rem_id, 0) + 1
                    self._reminder_fail_counts[rem_id] = fails
                    if fails >= 3:
                        self.logger.warning(f"⚠️ 定時提醒 (ID: {rem_id}) 連續失敗 {fails} 次，已放棄重試並標記完成。")
                        await self._finalize_failed_reminder(assistant_db, rem)
                        self._reminder_fail_counts.pop(rem_id, None)
            except Exception as e:
                self.logger.error(f"❌ 發送定時提醒失敗 (ID: {rem_id}): {e}")
                fails = self._reminder_fail_counts.get(rem_id, 0) + 1
                self._reminder_fail_counts[rem_id] = fails
                if fails >= 3:
                    self.logger.warning(f"⚠️ 定時提醒 (ID: {rem_id}) 連續失敗 {fails} 次，已放棄重試並標記完成。")
                    await self._finalize_failed_reminder(assistant_db, rem)
                    self._reminder_fail_counts.pop(rem_id, None)

    async def _handle_todo_command(self, ctx: commands.Context, action: Optional[str] = None, *, arg: Optional[str] = None):
        """待辦事項清單指令。"""
        chat_pipeline = get_chat_pipeline()
        assistant_db = get_assistant_db()
        if not chat_pipeline.is_target_channel(ctx.channel, self.settings):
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
            embed.set_footer(text="💡 完成請使用 /todo done <編號>，或直接跟機器人說「我做完了」")
            await ctx.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())
            return

        act = action.lower()
        if act in ("add", "new", "+"):
            if not arg or not arg.strip():
                await ctx.send("❓ 請輸入要新增的待辦事項內容，例如：`/todo add item:買牛奶`")
                return
            clean_todo = arg.strip()
            tid = await asyncio.to_thread(assistant_db.add_todo, clean_todo, user_name=ctx.author.display_name)
            await ctx.send(f"✅ 已成功新增待辦事項 **#{tid}**：{clean_todo[:1800]}")

        elif act in ("done", "finish", "ok", "check", "v"):
            if not arg or not arg.strip():
                await ctx.send("❓ 請輸入要完成的待辦編號或關鍵字，例如：`/todo done todo_id:1`")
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
                await ctx.send("❓ 請輸入要刪除的待辦事項編號，例如：`/todo del todo_id:1`")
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
            await ctx.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())
        else:
            full_content = f"{action} {arg}" if arg else action
            clean_todo = full_content.strip()
            tid = await asyncio.to_thread(assistant_db.add_todo, clean_todo, user_name=ctx.author.display_name)
            await ctx.send(f"✅ 已成功新增待辦事項 **#{tid}**：{clean_todo[:1800]}")

    async def _handle_remind_command(
        self,
        ctx: commands.Context,
        time_spec: Optional[str] = None,
        *,
        content: Optional[str] = None,
    ):
        """定時提醒設定指令。"""
        chat_pipeline = get_chat_pipeline()
        assistant_db = get_assistant_db()
        if not chat_pipeline.is_target_channel(ctx.channel, self.settings):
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
            lines = []
            for r in rems:
                rec_rule = (r.get("recurrence_rule") or "").strip()
                badge = f" [{format_recurrence_badge(rec_rule)}]" if rec_rule else ""
                lines.append(
                    f"**#{r['id']}** 預定於 `{r['remind_at'][:16]}`{badge}\n└ 提醒內容：{r['content']} ({r['user_name']})"
                )
            embed = discord.Embed(
                title="⏰ 預約中的定時提醒清單",
                description=truncate_embed_text("\n".join(lines)),
                color=0xFFD166,
            )
            embed.set_footer(text="💡 取消提醒：/remind del <編號> ｜ 週期提醒：/remind every")
            await ctx.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())
            return

        if time_spec.lower() in ("del", "delete", "rm", "cancel"):
            if not content or not content.strip().isdigit():
                await ctx.send("❓ 請輸入要取消的提醒編號，例如：`/remind del remind_id:1`")
                return
            rid = int(content.strip())
            ok, info = await asyncio.to_thread(
                assistant_db.cancel_reminder,
                rid,
                user_id=ctx.author.id,
                enable_japanese_mode=self.settings.enable_japanese_mode,
            )
            if ok:
                await ctx.send(f"🗑️ 已取消提醒事項 **#{rid}**（{str(info)[:1800]}）。")
            else:
                await ctx.send(f"❌ 無法取消提醒 **#{rid}**：{str(info)[:1800]}")
            return

        rec_rule, target_dt, clean_rem, err_msg = _parse_remind_args(time_spec, content, assistant_db)
        if err_msg:
            await ctx.send(err_msg)
            return

        rid = await asyncio.to_thread(
            assistant_db.add_reminder,
            channel_id=ctx.channel.id,
            user_id=ctx.author.id,
            user_name=ctx.author.display_name,
            remind_at_iso=target_dt.isoformat(),
            content=clean_rem,
            recurrence_rule=rec_rule or "",
        )
        formatted = target_dt.strftime("%Y-%m-%d %H:%M:%S")
        if rec_rule:
            badge = format_recurrence_badge(rec_rule)
            await ctx.send(
                f"⏰ 已設定週期提醒 **#{rid}**（{badge}）！\n"
                f"下次會在 `{formatted}` 於此頻道提醒你：**{clean_rem[:1800]}**"
            )
        else:
            await ctx.send(
                f"⏰ 已設定定時提醒 **#{rid}**！\n我會在 `{formatted}` 於此頻道提醒你：**{clean_rem[:1800]}**"
            )
