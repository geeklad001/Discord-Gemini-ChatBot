"""Multi-channel flexible binding & per-channel feature flag commands (!channel)."""

from __future__ import annotations

import asyncio
import re
from typing import Optional

import discord
from discord.ext import commands

from cogs.assistant._deps import get_assistant_db, get_chat_pipeline

_CHANNEL_REF_RE = re.compile(r"^<#(\d+)>$|^(\d{15,22})$")

_FLAG_ALIASES: dict[str, str] = {
    "wiki": "enable_wiki",
    "圖鑑": "enable_wiki",
    "knowledge": "enable_wiki",
    "memory": "enable_memory",
    "mem": "enable_memory",
    "記憶": "enable_memory",
    "tools": "enable_tools",
    "tool": "enable_tools",
    "工具": "enable_tools",
    "games": "enable_board_games",
    "game": "enable_board_games",
    "boardgame": "enable_board_games",
    "桌遊": "enable_board_games",
    "card": "enable_flashcard",
    "flashcard": "enable_flashcard",
    "單字": "enable_flashcard",
    "voice": "enable_voice_input",
    "audio": "enable_voice_input",
    "語音": "enable_voice_input",
    "autoreply": "auto_reply",
    "auto": "auto_reply",
    "自動回覆": "auto_reply",
}


def _parse_channel_id(token: Optional[str]) -> Optional[int]:
    if not token:
        return None
    m = _CHANNEL_REF_RE.match(token.strip())
    if not m:
        return None
    raw = m.group(1) or m.group(2)
    return int(raw) if raw else None


def _parse_flag_state(token: Optional[str]) -> Optional[str]:
    if not token:
        return None
    low = token.strip().lower()
    if low in ("on", "true", "1", "yes", "enable", "開啟", "開"):
        return "on"
    if low in ("off", "false", "0", "no", "disable", "關閉", "關", "mention"):
        return "off"
    if low in ("default", "reset", "clear", "auto", "預設", "清除"):
        return "default"
    return None


class AssistantChannelMixin:
    """Handler mixin for `!channel` multi-channel binding & per-channel flags."""

    async def _handle_channel_command(
        self,
        ctx: commands.Context,
        action: Optional[str] = None,
        arg: Optional[str] = None,
    ) -> None:
        cp = get_chat_pipeline()
        db = get_assistant_db()
        is_owner = await self._has_admin_or_owner(ctx)
        if not cp.is_target_channel(ctx.channel, self.settings) and not is_owner:
            return

        act = (action or "list").strip().lower()
        rest = (arg or "").strip()

        if act in ("list", "ls", "show", "status", "查看", "列表"):
            guild_id = getattr(getattr(ctx, "guild", None), "id", None)
            rows = await asyncio.to_thread(db.list_channel_configs, guild_id)
            embed = discord.Embed(
                title="📺 頻道綁定與單頻道功能設定",
                color=0x5865F2,
            )
            env_lines = [
                f"• 主頻道 (`TARGET`): <#{self.settings.target_channel_id}>",
            ]
            if self.settings.general_channel_id:
                env_lines.append(f"• 一般群聊 (`GENERAL`): <#{self.settings.general_channel_id}>")
            if self.settings.tts_channel_id:
                env_lines.append(f"• 日語朗讀 (`TTS`): <#{self.settings.tts_channel_id}>")
            extra_ids = getattr(self.settings, "extra_general_channel_ids", ()) or ()
            if extra_ids:
                env_lines.append("• 額外群聊: " + " ".join(f"<#{cid}>" for cid in extra_ids))
            embed.add_field(name="預設環境頻道", value="\n".join(env_lines)[:1024], inline=False)

            if rows:
                cfg_lines = []
                for row in rows[:20]:
                    flags = []
                    if not row.get("auto_reply", 1):
                        flags.append("僅@提及")
                    for col, lbl in (
                        ("enable_wiki", "wiki"),
                        ("enable_memory", "memory"),
                        ("enable_tools", "tools"),
                        ("enable_board_games", "games"),
                        ("enable_flashcard", "card"),
                        ("enable_voice_input", "voice"),
                    ):
                        val = row.get(col)
                        if val is not None:
                            flags.append(f"{lbl}={'開' if val else '關'}")
                    note_badge = "｜自訂備註" if row.get("style_note") else ""
                    flag_txt = ("｜" + ", ".join(flags)) if flags else ""
                    cfg_lines.append(
                        f"• <#{row['channel_id']}> — 模式 `{row['mode']}`{flag_txt}{note_badge}"
                    )
                embed.add_field(name=f"自訂頻道規則 ({len(rows)} 筆)", value="\n".join(cfg_lines)[:1024], inline=False)
            else:
                embed.add_field(
                    name="自訂頻道規則",
                    value="目前無自訂頻道規則；管理員可用 `/channel bind target:#頻道 mode:<general|japanese|rpg>` 新增。",
                    inline=False,
                )
            embed.set_footer(text="指令：/channel bind / unbind / flag / style / list")
            await ctx.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())
            return

        if not is_owner:
            await ctx.send(
                "🔒 修改頻道綁定與單頻道功能開關僅限伺服器管理員或機器人擁有者使用。",
                allowed_mentions=discord.AllowedMentions.none(),
            )
            return

        guild_id = int(getattr(getattr(ctx, "guild", None), "id", 0) or 0)

        if act in ("bind", "add", "set", "綁定"):
            tokens = rest.split()
            target_cid = getattr(ctx.channel, "id", 0)
            mode = "general"
            if tokens:
                maybe_cid = _parse_channel_id(tokens[0])
                if maybe_cid:
                    target_cid = maybe_cid
                    if len(tokens) >= 2:
                        mode = tokens[1]
                else:
                    mode = tokens[0]
                    if len(tokens) >= 2:
                        maybe_cid2 = _parse_channel_id(tokens[1])
                        if maybe_cid2:
                            target_cid = maybe_cid2

            cfg = await asyncio.to_thread(
                db.upsert_channel_config,
                target_cid,
                guild_id=guild_id,
                mode=mode,
            )
            await ctx.send(
                f"✅ 已綁定頻道 <#{target_cid}>（模式：`{cfg.get('mode', mode)}`）。",
                allowed_mentions=discord.AllowedMentions.none(),
            )
            return

        if act in ("unbind", "remove", "del", "rm", "解綁", "移除"):
            target_cid = _parse_channel_id(rest) or getattr(ctx.channel, "id", 0)
            ok = await asyncio.to_thread(db.delete_channel_config, target_cid)
            if ok:
                await ctx.send(
                    f"🗑️ 已解除頻道 <#{target_cid}> 的自訂綁定，回復預設規則。",
                    allowed_mentions=discord.AllowedMentions.none(),
                )
            else:
                await ctx.send(
                    f"ℹ️ 頻道 <#{target_cid}> 目前沒有自訂綁定紀錄。",
                    allowed_mentions=discord.AllowedMentions.none(),
                )
            return

        if act in ("flag", "setflag", "開關"):
            tokens = rest.split()
            if len(tokens) < 2:
                await ctx.send(
                    "❓ 用法：`/channel flag flag_name:<wiki|memory|tools|games|card|voice|autoreply> state:<on|off|default> [target:#頻道]`",
                    allowed_mentions=discord.AllowedMentions.none(),
                )
                return
            col = _FLAG_ALIASES.get(tokens[0].lower())
            state = _parse_flag_state(tokens[1])
            target_cid = _parse_channel_id(tokens[2]) if len(tokens) >= 3 else getattr(ctx.channel, "id", 0)
            if not col or not state:
                await ctx.send(
                    "❌ 參數不正確。開關名稱支援 `wiki`/`memory`/`tools`/`games`/`card`/`voice`/`autoreply`，狀態支援 `on`/`off`/`default`。",
                    allowed_mentions=discord.AllowedMentions.none(),
                )
                return

            if col == "auto_reply":
                auto_val = False if state == "off" else True
                await asyncio.to_thread(
                    db.upsert_channel_config,
                    target_cid,
                    guild_id=guild_id,
                    auto_reply=auto_val,
                )
            elif state == "default":
                await asyncio.to_thread(
                    db.upsert_channel_config,
                    target_cid,
                    guild_id=guild_id,
                    clear_flags=(col,),
                )
            else:
                await asyncio.to_thread(
                    db.upsert_channel_config,
                    target_cid,
                    guild_id=guild_id,
                    **{col: 1 if state == "on" else 0},
                )
            await ctx.send(
                f"✅ 已更新 <#{target_cid}> 的 `{tokens[0]}` 設定為 `{state}`。",
                allowed_mentions=discord.AllowedMentions.none(),
            )
            return

        if act in ("style", "note", "備註", "風格"):
            tokens = rest.split(None, 1)
            target_cid = getattr(ctx.channel, "id", 0)
            note_text = rest
            if tokens and _parse_channel_id(tokens[0]):
                target_cid = _parse_channel_id(tokens[0]) or target_cid
                note_text = tokens[1] if len(tokens) > 1 else ""
            if note_text.strip().lower() in ("clear", "reset", "none", "清除", ""):
                await asyncio.to_thread(
                    db.upsert_channel_config,
                    target_cid,
                    guild_id=guild_id,
                    style_note="",
                )
                await ctx.send(
                    f"🧹 已清除 <#{target_cid}> 的專屬互動風格備註。",
                    allowed_mentions=discord.AllowedMentions.none(),
                )
            else:
                await asyncio.to_thread(
                    db.upsert_channel_config,
                    target_cid,
                    guild_id=guild_id,
                    style_note=note_text.strip(),
                )
                await ctx.send(
                    f"✅ 已設定 <#{target_cid}> 的專屬互動風格備註。",
                    allowed_mentions=discord.AllowedMentions.none(),
                )
            return

        await ctx.send(
            "❓ 未知的 `/channel` 子指令。可用：`list`、`bind`、`unbind`、`flag`、`style`。",
            allowed_mentions=discord.AllowedMentions.none(),
        )
