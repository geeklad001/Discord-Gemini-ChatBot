"""Voice clone submission, approval/audit moderation, revocation, and owner DM workflows."""

from __future__ import annotations

import asyncio
from typing import Optional

from discord.ext import commands

from cogs.tts.clone_moderation import CloneModerationMixin
from cogs.tts.clone_notifications import CloneNotificationsMixin
from cogs.tts.clone_submission import CloneSubmissionMixin


class CloneServiceMixin(CloneSubmissionMixin, CloneModerationMixin, CloneNotificationsMixin):
    """Mixin providing !voiceclone commands and persistent review/audit interaction handlers."""

    async def _handle_voiceclone(self, ctx: commands.Context, raw_arg: Optional[str] = None) -> None:
        raw = (raw_arg or "").strip()
        tokens = raw.split()
        first = tokens[0].lower() if tokens else ""
        rest_after_first = raw.split(maxsplit=1)[1] if len(tokens) > 1 else ""

        # 擁有者專用的審核、撤銷與封鎖指令（不論實例開關皆可供擁有者維運與緊急撤銷）
        if first in ("pending", "queue", "待審", "審核"):
            await self._handle_clone_pending(ctx)
            return
        if first in ("approve", "核准", "通過"):
            await self._handle_clone_approve_cmd(ctx, rest_after_first)
            return
        if first in ("reject", "deny", "拒絕"):
            await self._handle_clone_reject_cmd(ctx, rest_after_first)
            return
        if first in ("revoke", "撤銷"):
            await self._handle_clone_revoke_cmd(ctx, rest_after_first)
            return
        if first in ("ban", "封鎖"):
            await self._handle_clone_ban_cmd(ctx, rest_after_first, ban=True)
            return
        if first in ("unban", "解封"):
            await self._handle_clone_ban_cmd(ctx, rest_after_first, ban=False)
            return
        if first in ("on", "off", "enable", "disable", "開啟", "關閉"):
            if not await self.is_bot_owner(ctx.author):
                await ctx.send("🔒 僅限機器人擁有者（Bot Owner）可切換全服語音克隆開放狀態。")
                return
            enable_flag = first in ("on", "enable", "開啟")
            self.settings.enable_user_voice_clone = enable_flag
            state_str = (
                "🟢 **已開放**成員自助語音克隆"
                if enable_flag
                else "🔒 **已關閉**成員自助語音克隆（僅擁有者可使用）"
            )
            await ctx.send(f"⚙️ 本實例語音克隆狀態已更新：{state_str}！")
            return

        if not self.settings.enable_user_voice_clone:
            await self._send_voice_clone_notice(ctx)
            return

        if first in ("list", "ls", "slots", "清單"):
            await self._handle_clone_list(ctx, arg=tokens[1] if len(tokens) > 1 else None)
            return
        if first in ("delete", "del", "rm", "remove", "刪除"):
            await self._handle_clone_delete(ctx, tokens[1] if len(tokens) > 1 else None)
            return
        if first in ("cancel", "取消"):
            await self._handle_clone_cancel(ctx)
            return

        attachments = list(getattr(ctx.message, "attachments", None) or [])
        if attachments:
            await self._handle_clone_submission(ctx, raw, attachments[0])
            return

        if first in ("public", "pub", "公開", "share", "共享"):
            await self._handle_clone_request_public(ctx, tokens[1] if len(tokens) > 1 else None)
            return

        await ctx.send(embed=await asyncio.to_thread(self._build_voice_clone_guide_embed, ctx.author.id))
