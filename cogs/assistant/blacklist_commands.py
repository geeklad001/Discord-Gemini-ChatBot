"""Blacklist management Mixin for AssistantCog."""

import asyncio
from types import SimpleNamespace
from typing import Optional

import discord
from discord.ext import commands

from core.config import is_bot_owner, truncate_embed_text
from core.owner_views import send_with_owner_details

from ._deps import get_assistant_db, get_chat_pipeline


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


class AssistantBlacklistMixin:
    """Mixin implementing !blacklist command and formatting helpers."""

    _parse_user_id = staticmethod(_parse_user_id)
    _format_blacklist_lines = staticmethod(_format_blacklist_lines)

    async def _handle_blacklist_command(
        self,
        ctx: commands.Context,
        action: Optional[str] = None,
        *,
        arg: Optional[str] = None,
    ):
        """管理機器人黑名單（!blacklist [list|add|remove] ...）。"""
        chat_pipeline = get_chat_pipeline()
        assistant_db = get_assistant_db()
        no_mention = discord.AllowedMentions.none()
        is_owner = await is_bot_owner(self.bot, self.settings, ctx.author)
        is_admin = is_owner or await self._has_admin_or_owner(ctx)
        if not is_admin:
            if chat_pipeline.is_target_channel(ctx.channel, self.settings):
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
            public_embed.set_footer(text="💡 新增：/blacklist add user:@使用者 [reason]｜解除：/blacklist remove user:@使用者")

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
                    "❓ 在私訊中新增黑名單請開啟 `global_scope:True`，例如：`/blacklist add user:<使用者> global_scope:True [reason]`。",
                    allowed_mentions=no_mention,
                )
                return

            if not rest_str:
                await ctx.send(
                    "❓ 請指定要加入黑名單的使用者，例如：`/blacklist add user:@使用者 [reason]`。",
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
                    "❓ 在私訊中解除黑名單請開啟 `global_scope:True`，例如：`/blacklist remove user:<使用者> global_scope:True`。",
                    allowed_mentions=no_mention,
                )
                return

            user_tok = rest_str.split()[0] if rest_str else None
            target_id = _parse_user_id(user_tok)
            if target_id is None:
                await ctx.send(
                    "❓ 請指定要解除黑名單的使用者，例如：`/blacklist remove user:@使用者`。",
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
                            f"若要解除全服封鎖，請使用 `/blacklist remove user:{target_id} global_scope:True`。",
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
            "❓ 用法：`/blacklist list`（檢視名單）、`/blacklist add user:@使用者 [reason]`、`/blacklist remove user:@使用者`。",
            allowed_mentions=no_mention,
        )
