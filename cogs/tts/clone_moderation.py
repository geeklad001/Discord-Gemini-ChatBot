"""Owner moderation, review/audit button dispatchers, and admin CLI commands for voice clones."""

from __future__ import annotations

import asyncio
import re
from pathlib import Path
from typing import Optional

import discord
from discord.ext import commands

from cogs.tts.views import CloneAuditView, CloneReviewView
from engines import tts_engine


class CloneModerationMixin:
    """Mixin providing owner review/audit interaction handlers and moderation commands."""

    async def _handle_clone_review_decision(
        self,
        req_id: int,
        action: str,
        *,
        reviewer_id: int,
        review_note: str = "",
    ) -> tuple[bool, str, Optional[dict]]:
        async with self._get_clone_review_lock(req_id):
            req = await asyncio.to_thread(tts_engine.get_clone_request, req_id)
            if req is None:
                return False, f"❌ 找不到申請編號 `#{req_id}`。", None
            if req["status"] != "pending":
                return False, f"ℹ️ 申請 `#{req_id}` 已結案（目前狀態：`{req['status']}`）。", req

            if action in ("approve_priv", "approve_pub"):
                is_public = action == "approve_pub"
                pending_dir = tts_engine.get_pending_clones_dir()
                try:
                    wav_path = Path(req["sanitized_audio_path"]).resolve()
                except OSError as exc:
                    self.logger.error(
                        f"❌ 審核音檔路徑解析異常 (req=#{req_id}, path={req.get('sanitized_audio_path')}): {exc}"
                    )
                    return False, "❌ 審核音檔無法讀取，請通知申請人重新提交。", None
                if not wav_path.is_relative_to(pending_dir) or not await asyncio.to_thread(wav_path.is_file):
                    self.logger.error(f"❌ 暫存審核音檔遺失或越權 (req=#{req_id}, path={wav_path})")
                    return False, "❌ 審核音檔無法讀取，請通知申請人重新提交。", None

                wav_bytes = await asyncio.to_thread(wav_path.read_bytes)
                async with self._get_clone_global_lock():
                    try:
                        reg = await self.synthesizer.register_f5_voice(
                            audio_bytes=wav_bytes,
                            owner_user_id=req["user_id"],
                            slot=req["slot"],
                            name=req["voice_name"],
                            prompt_text=req["prompt_text"],
                            public=is_public,
                            max_per_user=self.settings.tts_clone_max_per_user,
                            max_total=self.settings.tts_clone_max_total,
                        )
                    except ConnectionError as exc:
                        self.logger.error(f"❌ 核准語音克隆 #{req_id} 失敗（語音後端未連線）: {exc}")
                        return (
                            False,
                            f"⚠️ 語音克隆服務暫時無法使用，申請 **#{req_id}** 仍保留於待審佇列，請稍後再試。",
                            None,
                        )
                    except Exception as exc:
                        self.logger.error(f"❌ 核准語音克隆 #{req_id} 註冊失敗: {exc}", exc_info=True)
                        return False, f"❌ 語音克隆註冊失敗，申請 **#{req_id}** 尚未變更，請稍後再試。", None

                    voice_id = reg["voice_id"]
                    await asyncio.to_thread(
                        tts_engine.upsert_user_clone,
                        voice_id=voice_id,
                        user_id=req["user_id"],
                        slot=req["slot"],
                        voice_name=req["voice_name"],
                        prompt_text=req["prompt_text"],
                        is_public=is_public,
                        approved_by=reviewer_id,
                    )
                    new_status = "approved_public" if is_public else "approved_private"
                    updated = await asyncio.to_thread(
                        tts_engine.update_clone_request_status,
                        req_id,
                        new_status,
                        reviewer_id=reviewer_id,
                        review_note=review_note,
                    )
                    self.synthesizer.invalidate_voice_cache(voice_id)

                await asyncio.to_thread(tts_engine.delete_pending_clone_wav, req["sanitized_audio_path"])

                scope_label = "公開聲線（全服成員皆可選）" if is_public else "私人聲線（僅限本人可使用）"
                await self._notify_clone_applicant(
                    req,
                    f"✅ 你的語音克隆申請 **#{req_id}**（槽位 {req['slot']}：**{req['voice_name']}**）已獲核准為 **{scope_label}**！\n"
                    f"現在輸入 `/voice set {req['voice_name']}` 或 `/voice panel` 開啟下拉選單即可切換使用。",
                )
                return (
                    True,
                    f"✅ 已核准申請 **#{req_id}**（<@{req['user_id']}>｜槽位 {req['slot']}：`{voice_id}`）為 **{scope_label}**。",
                    updated,
                )

            if action == "reject":
                updated = await asyncio.to_thread(
                    tts_engine.update_clone_request_status,
                    req_id,
                    "rejected",
                    reviewer_id=reviewer_id,
                    review_note=review_note,
                )
                await asyncio.to_thread(tts_engine.delete_pending_clone_wav, req["sanitized_audio_path"])
                reason_suffix = f"\n原因：{review_note[:200]}" if review_note else ""
                await self._notify_clone_applicant(
                    req,
                    f"❌ 你的語音克隆申請 **#{req_id}**（**{req['voice_name']}**）未通過審核。{reason_suffix}",
                )
                return True, f"❌ 已拒絕申請 **#{req_id}**（<@{req['user_id']}>）。{reason_suffix}", updated

            return False, "❌ 未知的審核動作。", None

    async def _dispatch_clone_review_interaction(self, interaction: discord.Interaction) -> None:
        if getattr(interaction, "type", None) != discord.InteractionType.component:
            return
        data = getattr(interaction, "data", None) or {}
        cid = str(data.get("custom_id") or "")
        if cid.startswith(("vc_approve_priv:", "vc_approve_pub:", "vc_reject:")):
            prefix, _, raw_id = cid.partition(":")
            if not raw_id.isdigit():
                return
            action_map = {
                "vc_approve_priv": "approve_priv",
                "vc_approve_pub": "approve_pub",
                "vc_reject": "reject",
            }
            await self._handle_clone_review_button(interaction, action_map[prefix], int(raw_id))
            return

        if cid.startswith(("vc_promote_pub:", "vc_keep_priv:", "vc_audit_revoke:")):
            prefix, _, voice_id = cid.partition(":")
            if not re.match(r"^u_[0-9]{1,25}_s[1-5]$", voice_id):
                return
            audit_action_map = {
                "vc_promote_pub": "promote_pub",
                "vc_keep_priv": "keep_priv",
                "vc_audit_revoke": "revoke",
            }
            await self._handle_clone_audit_button(interaction, audit_action_map[prefix], voice_id)

    async def _handle_clone_audit_button(
        self,
        interaction: discord.Interaction,
        action: str,
        voice_id: str,
    ) -> None:
        if not await self.is_bot_owner(interaction.user):
            await interaction.response.send_message(
                "🔒 僅限機器人擁有者（Bot Owner）可操作語音克隆備查權限。",
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True)
        existing = await asyncio.to_thread(tts_engine.get_user_clone, voice_id)
        if existing is None:
            await self._update_interaction_card(interaction, view=CloneAuditView(voice_id, all_disabled=True))
            await interaction.followup.send(f"ℹ️ 聲線 `{voice_id}` 已不存在或已被刪除。", ephemeral=True)
            return

        if action == "promote_pub":
            try:
                await self.synthesizer.set_f5_voice_visibility(voice_id, public=True)
            except Exception as exc:
                self.logger.error(f"❌ 升級公開聲線失敗 (voice_id={voice_id}): {exc}", exc_info=True)
                await interaction.followup.send(
                    "❌ 升級公開聲線失敗，語音服務暫時無法回應，請稍後再試。",
                    ephemeral=True,
                )
                return
            await asyncio.to_thread(tts_engine.update_user_clone_visibility, voice_id, True)
            self.synthesizer.invalidate_voice_cache(voice_id)
            await self._update_interaction_card(
                interaction,
                footer_text=f"已由擁有者允許成為公開聲線 • {voice_id}",
                view=CloneAuditView(voice_id, request_public=True, promote_disabled=True),
            )
            await self._dm_user_safe(
                existing["user_id"],
                f"🌐 你的語音克隆 **「{existing['voice_name']}」**（槽位 #{existing['slot']}）"
                "已獲機器人擁有者允許成為**全服公開聲線**！現在所有成員與機器人皆可選用此聲線。",
            )
            await interaction.followup.send(
                f"🌐 已允許 <@{existing['user_id']}> 的克隆聲線 `{voice_id}`（**{existing['voice_name']}**）成為公開聲線！",
                ephemeral=True,
            )
            return

        if action == "keep_priv":
            await self._update_interaction_card(
                interaction,
                footer_text=f"已由擁有者設定維持私人聲線（不公開） • {voice_id}",
                view=CloneAuditView(voice_id, request_public=True, promote_disabled=True),
            )
            await self._dm_user_safe(
                existing["user_id"],
                f"🔒 你的語音克隆 **「{existing['voice_name']}」**（槽位 #{existing['slot']}）"
                "未開放為全服公開，仍保留為你的**私人專屬聲線**供你本人使用。",
            )
            await interaction.followup.send(
                f"🔒 已維持 <@{existing['user_id']}> 的聲線 `{voice_id}`（**{existing['voice_name']}**）為私人專屬（不公開）。",
                ephemeral=True,
            )
            return

        if action == "revoke":
            if not await self._revoke_managed_clone(voice_id, requester_user_id=None, log_context="audit"):
                await interaction.followup.send(
                    "❌ 撤銷聲線失敗，語音服務暫時無法回應，請稍後再試。",
                    ephemeral=True,
                )
                return
            await self._update_interaction_card(
                interaction,
                footer_text=f"已由擁有者事後撤銷刪除 • {voice_id}",
                view=CloneAuditView(voice_id, all_disabled=True),
            )
            await interaction.followup.send(
                f"🗑️ 已事後撤銷並刪除 <@{existing['user_id']}> 的克隆聲線 `{voice_id}`。",
                ephemeral=True,
            )

    async def _handle_clone_review_button(
        self,
        interaction: discord.Interaction,
        action: str,
        req_id: int,
    ) -> None:
        if not await self.is_bot_owner(interaction.user):
            await interaction.response.send_message(
                "🔒 僅限機器人擁有者（Bot Owner）可審核語音克隆申請。",
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True)
        ok, summary, updated = await self._handle_clone_review_decision(
            req_id, action, reviewer_id=interaction.user.id
        )
        if ok:
            status_text = (updated or {}).get("status", action)
            await self._update_interaction_card(
                interaction,
                footer_text=f"已由擁有者處理完成 • 狀態：{status_text}",
                view=CloneReviewView(req_id, disabled=True),
            )
        await interaction.followup.send(summary, ephemeral=True)

    async def _handle_clone_pending(self, ctx: commands.Context) -> None:
        if not await self.is_bot_owner(ctx.author):
            await ctx.send("🔒 僅限機器人擁有者（Bot Owner）可查看全服待審語音克隆清單。")
            return
        pending = await asyncio.to_thread(tts_engine.list_pending_clone_requests)
        if not pending:
            await ctx.send("✅ 目前沒有待審核的語音克隆申請。")
            return
        lines = [
            f"• **#{p['id']}** <@{p['user_id']}>｜槽位 {p['slot']}：`{p['voice_name']}` ({p['duration_sec']:.1f}s) — 「{p['prompt_text'][:35]}」"
            for p in pending[:15]
        ]
        lines.append("\n👉 使用 `/voice clone_manage action:approve target:<ID> [private|public]` 或 `/voice clone_manage action:reject target:<ID> [原因]` 審核")
        embed = discord.Embed(title="📋 待審核語音克隆申請", description="\n".join(lines)[:3900], color=0x38BDF8)
        await ctx.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())

    async def _handle_clone_approve_cmd(self, ctx: commands.Context, arg: str) -> None:
        if not await self.is_bot_owner(ctx.author):
            await ctx.send("🔒 僅限機器人擁有者（Bot Owner）可核准語音克隆申請。")
            return
        tokens = arg.strip().split()
        if not tokens or not tokens[0].isdigit():
            await ctx.send("💡 用法：`/voice clone_manage action:approve target:<申請編號> [private|public]`")
            return
        req_id = int(tokens[0])
        scope = tokens[1].lower() if len(tokens) > 1 else "private"
        action = "approve_pub" if scope in ("public", "pub", "公開") else "approve_priv"
        _, summary, _ = await self._handle_clone_review_decision(req_id, action, reviewer_id=ctx.author.id)
        await ctx.send(self._clip_reply(summary), allowed_mentions=discord.AllowedMentions.none())

    async def _handle_clone_reject_cmd(self, ctx: commands.Context, arg: str) -> None:
        if not await self.is_bot_owner(ctx.author):
            await ctx.send("🔒 僅限機器人擁有者（Bot Owner）可拒絕語音克隆申請。")
            return
        tokens = arg.strip().split(maxsplit=1)
        if not tokens or not tokens[0].isdigit():
            await ctx.send("💡 用法：`/voice clone_manage action:reject target:<申請編號> [原因]`")
            return
        req_id = int(tokens[0])
        reason = tokens[1].strip() if len(tokens) > 1 else ""
        _, summary, _ = await self._handle_clone_review_decision(
            req_id, "reject", reviewer_id=ctx.author.id, review_note=reason
        )
        await ctx.send(self._clip_reply(summary), allowed_mentions=discord.AllowedMentions.none())

    async def _handle_clone_revoke_cmd(self, ctx: commands.Context, arg: str) -> None:
        if not await self.is_bot_owner(ctx.author):
            await ctx.send("🔒 僅限機器人擁有者（Bot Owner）可強制撤銷成員克隆聲線。")
            return
        tokens = arg.strip().split()
        target_uid = self._parse_user_id_token(tokens[0] if tokens else None)
        if target_uid is None:
            await ctx.send("💡 用法：`/voice clone_manage action:revoke target:<@成員或UserID> [1|2|all]`")
            return
        slot_filter = int(tokens[1]) if len(tokens) > 1 and tokens[1].isdigit() else None

        clones = await asyncio.to_thread(tts_engine.list_user_clones, user_id=target_uid)
        targets = [c for c in clones if slot_filter is None or int(c["slot"]) == slot_filter]
        if not targets:
            await ctx.send(f"ℹ️ 找不到 <@{target_uid}> 符合條件的託管克隆聲線。", allowed_mentions=discord.AllowedMentions.none())
            return

        removed: list[str] = []
        for c in targets:
            vid = c["voice_id"]
            if not await self._revoke_managed_clone(vid, requester_user_id=None, log_context=f"target={target_uid}"):
                await ctx.send(f"⚠️ 暫時無法撤銷聲線 `{vid}`，語音服務目前無法回應，請稍後再試。")
                return
            removed.append(f"`{vid}` ({c['voice_name']})")

        await ctx.send(
            self._clip_reply(f"🗑️ 已強制撤銷 <@{target_uid}> 的克隆聲線：" + "、".join(removed)),
            allowed_mentions=discord.AllowedMentions.none(),
        )

    async def _handle_clone_ban_cmd(self, ctx: commands.Context, arg: str, *, ban: bool) -> None:
        if not await self.is_bot_owner(ctx.author):
            await ctx.send("🔒 僅限機器人擁有者（Bot Owner）可設定語音克隆黑名單。")
            return
        tokens = arg.strip().split(maxsplit=1)
        target_uid = self._parse_user_id_token(tokens[0] if tokens else None)
        if target_uid is None:
            cmd = "ban" if ban else "unban"
            await ctx.send(f"💡 用法：`/voice clone_manage action:{cmd} target:<@成員或UserID>{' [原因]' if ban else ''}`")
            return

        if ban:
            reason = tokens[1].strip()[:150] if len(tokens) > 1 else ""
            await asyncio.to_thread(tts_engine.ban_clone_user, target_uid, ctx.author.id, reason)
            await self._clear_pending_requests(
                target_uid, status="rejected", reviewer_id=ctx.author.id, review_note="已封鎖申請權限"
            )
            await ctx.send(
                self._clip_reply(
                    f"🚫 已禁止 <@{target_uid}> 提交語音克隆申請{f'（原因：{reason}）' if reason else ''}，並清空其待審請求。"
                ),
                allowed_mentions=discord.AllowedMentions.none(),
            )
        else:
            unbanned = await asyncio.to_thread(tts_engine.unban_clone_user, target_uid)
            msg = f"✅ 已解除 <@{target_uid}> 的語音克隆申請限制。" if unbanned else f"ℹ️ <@{target_uid}> 目前不在黑名單中。"
            await ctx.send(msg, allowed_mentions=discord.AllowedMentions.none())
