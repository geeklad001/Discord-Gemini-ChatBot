"""Dual-tier long-term memory management Mixin for AssistantCog."""

import asyncio
from typing import Optional

import discord
from discord.ext import commands

from core.config import is_bot_owner, truncate_embed_text
from engines import safety_guardrail

from ._deps import get_assistant_db, get_chat_pipeline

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


class AssistantMemoryMixin:
    """Mixin implementing !memory, !remember, and !forget logic."""

    _EXPLICIT_MEMORY_SCOPE_TOKENS = _EXPLICIT_MEMORY_SCOPE_TOKENS

    async def _handle_memory_add(self, ctx: commands.Context, raw_input: Optional[str]) -> None:
        """解析分層範圍前綴、驗證安全護欄後寫入雙層長期記憶。"""
        assistant_db = get_assistant_db()
        no_mention = discord.AllowedMentions.none()
        raw_text = (raw_input or "").strip()
        if not raw_text:
            example_text = "女友最愛吃抹茶" if self.settings.enable_japanese_mode else "我對海鮮過敏"
            await ctx.send(
                f"❓ 請輸入要記住的事實，例如：`/memory add content:{example_text} scope:me` 或 `/memory add content:每週六晚上八點固定打團 scope:shared`",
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
                    f"❓ 請在 `{parts[0]}` 後面輸入要記住的內容，或直接使用 `/memory add content:每週六晚上八點固定打團 scope:shared`。",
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

        guild_id = int(getattr(getattr(ctx, "guild", None), "id", 0) or 0)
        owner_flag = await is_bot_owner(self.bot, self.settings, ctx.author)
        is_mod_or_owner = True if owner_flag else await self._has_community_mod_or_owner(ctx)
        res = await asyncio.to_thread(
            assistant_db.save_memory,
            clean_mem,
            user_name=ctx.author.display_name,
            user_id=ctx.author.id,
            guild_id=guild_id,
            scope=target_scope,
            is_admin_or_owner=is_mod_or_owner,
            requester_guild_id=guild_id,
            is_bot_owner=owner_flag,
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

    async def _handle_memory_command(
        self,
        ctx: commands.Context,
        action: Optional[str] = None,
        *,
        arg: Optional[str] = None,
    ):
        """雙層長期記憶庫管理指令（個人記憶與共用記憶）。"""
        chat_pipeline = get_chat_pipeline()
        assistant_db = get_assistant_db()
        if not chat_pipeline.is_target_channel(ctx.channel, self.settings):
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
                        "🧠 你目前還沒有個人長期記憶。可以使用 `/memory add scope:me` 來記錄！",
                        allowed_mentions=no_mention,
                    )
                elif show_shared and not show_personal:
                    await ctx.send(
                        "🧠 目前共用長期記憶庫是空的。可以使用 `/memory add scope:shared` 來記錄！",
                        allowed_mentions=no_mention,
                    )
                else:
                    await ctx.send(
                        "🧠 目前長期記憶庫是空的。可以在聊天中隨口說「記住喔，我喜歡...」，"
                        "或使用 `/memory add scope:me`（個人）／`/memory add scope:shared`（共用）來記錄！",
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
                    p_val = "（尚無個人長期記憶，可用 `/memory add scope:me` 新增）"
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
                    s_val = "（尚無共用長期記憶，可用 `/memory add scope:shared` 新增）"
                embed.add_field(name=truncate_embed_text(s_name, max_len=250), value=s_val, inline=False)

            embed.set_footer(
                text="💡 新增：/memory add｜更新：/memory edit <編號> <新內容>｜刪除：/memory del <編號>"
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
                    "❓ 用法：`/memory edit memory_id:<編號> content:<新內容>`，例如：`/memory edit memory_id:3 content:改為每週日晚上八點打團`",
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

            guild_id = int(getattr(getattr(ctx, "guild", None), "id", 0) or 0)
            owner_flag = await is_bot_owner(self.bot, self.settings, ctx.author)
            is_mod_or_owner = True if owner_flag else await self._has_community_mod_or_owner(ctx)
            res = await asyncio.to_thread(
                assistant_db.save_memory,
                new_content,
                user_name=ctx.author.display_name,
                user_id=ctx.author.id,
                guild_id=guild_id,
                replace_id=mid,
                is_admin_or_owner=is_mod_or_owner,
                requester_guild_id=guild_id,
                is_bot_owner=owner_flag,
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
                await ctx.send("❓ 請輸入要刪除的記憶編號，例如：`/memory del memory_id:1`", allowed_mentions=no_mention)
                return
            mid = int(id_tok)
            guild_id = int(getattr(getattr(ctx, "guild", None), "id", 0) or 0)
            owner_flag = await is_bot_owner(self.bot, self.settings, ctx.author)
            is_mod_or_owner = True if owner_flag else await self._has_community_mod_or_owner(ctx)
            ok, msg, deleted_row = await asyncio.to_thread(
                assistant_db.delete_memory_with_permission,
                mid,
                requester_id=ctx.author.id,
                requester_name=ctx.author.display_name,
                is_admin_or_owner=is_mod_or_owner,
                requester_guild_id=guild_id,
                is_bot_owner=owner_flag,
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
