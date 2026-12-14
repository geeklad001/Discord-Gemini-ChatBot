"""Lock helpers, disabled notice embeds, owner/applicant notifications, and clone cleanup helpers."""

from __future__ import annotations

import asyncio
import io
from typing import Optional

import discord
from discord.ext import commands

from cogs.tts.views import CloneAuditView, CloneReviewView
from engines import tts_engine


class CloneNotificationsMixin:
    """Mixin providing locks, disabled notices, owner/applicant notifications, and clone cleanup."""

    def _get_clone_user_lock(self, user_id: int) -> asyncio.Lock:
        return self._get_keyed_lock("_clone_user_locks", user_id)

    def _get_clone_review_lock(self, req_id: int) -> asyncio.Lock:
        return self._get_keyed_lock("_clone_review_locks", req_id)

    def _get_clone_global_lock(self) -> asyncio.Lock:
        lock = getattr(self, "_clone_global_lock", None)
        if lock is None:
            lock = asyncio.Lock()
            self._clone_global_lock = lock
        return lock

    def _get_clone_ffmpeg_sem(self) -> asyncio.Semaphore:
        sem = getattr(self, "_clone_ffmpeg_sem", None)
        if sem is None:
            sem = asyncio.Semaphore(2)
            self._clone_ffmpeg_sem = sem
        return sem

    def _format_owner_contact(self) -> str:
        if self.settings.bot_owner_ids:
            return "、".join(f"<@{uid}>" for uid in self.settings.bot_owner_ids)
        return "機器人擁有者（Bot Owner）"

    def _build_voice_clone_notice_embed(self) -> discord.Embed:
        owner_contact = self._format_owner_contact()
        embed = discord.Embed(
            title="🔒 專屬角色聲線申請說明",
            description=(
                "專屬語音克隆目前**不開放線上自助上傳或註冊**。\n"
                f"如欲新增專屬角色音色或個人聲音克隆，請直接聯絡 {owner_contact} 協助設定。"
            ),
            color=0xF59E0B,
        )
        embed.add_field(
            name="📩 申請前請準備",
            value=(
                "• 5～15 秒清晰無背景音樂的語音乾音檔（`.wav` / `.mp3`）與對應逐字稿\n"
                "• 告知希望設為「公開聲線（大家都能選）」或「僅限本人使用的私人聲線」"
            ),
            inline=False,
        )
        embed.add_field(
            name="⚡ 現在就能立刻使用的免費聲線",
            value=(
                "• 輸入 `/voice panel` 可直接切換內建 16 種標準聲線並微調語速／音高\n"
                "• 輸入 `/voice bot` 可設定機器人自己的說話聲音"
            ),
            inline=False,
        )
        embed.set_footer(text="此指令僅供申請說明，不會上傳或建立任何語音檔案")
        return embed

    async def _send_voice_clone_notice(self, ctx: commands.Context) -> None:
        await ctx.send(
            embed=self._build_voice_clone_notice_embed(),
            allowed_mentions=discord.AllowedMentions.none(),
        )

    async def _collect_owner_ids(self) -> list[int]:
        ids = list(self.settings.bot_owner_ids)
        if not ids:
            try:
                app_info = await self.bot.application_info()
                team = getattr(app_info, "team", None)
                owner_obj = getattr(team, "owner", None) or getattr(app_info, "owner", None)
                oid = getattr(owner_obj, "id", None)
                if isinstance(oid, int):
                    ids.append(oid)
            except Exception:
                pass
        return ids

    async def _notify_owners_embed(
        self,
        embed: discord.Embed,
        *,
        view: discord.ui.View,
        file_bytes: Optional[bytes] = None,
        filename: Optional[str] = None,
        log_label: str = "",
    ) -> int:
        owner_ids = await self._collect_owner_ids()
        if not owner_ids:
            return 0
        sent = 0
        for oid in owner_ids:
            try:
                owner_user = self.bot.get_user(oid) or await self.bot.fetch_user(oid)
                if owner_user is None:
                    continue
                send_kwargs: dict = {
                    "embed": embed,
                    "view": view,
                    "allowed_mentions": discord.AllowedMentions.none(),
                }
                if file_bytes and filename:
                    send_kwargs["file"] = discord.File(io.BytesIO(file_bytes), filename=filename)
                await owner_user.send(**send_kwargs)
                sent += 1
            except Exception as exc:
                self.logger.warning(f"⚠️ 無法私訊擁有者 {oid} {log_label}: {exc}")
        return sent

    async def _notify_owners_for_clone_review(
        self,
        req: dict,
        wav_bytes: bytes,
        *,
        request_public: bool = False,
    ) -> int:
        scope_req_str = (
            "🌐 **申請成為全服公開聲線**"
            if request_public
            else "🔒 **僅申請本人私人自用（未申請公開）**"
        )
        embed = discord.Embed(
            title=f"🎙️ 語音克隆審核申請 #{req['id']}",
            description=(
                f"成員 <@{req['user_id']}>（`{req['user_name']}`）申請建立 F5-TTS 聲線（{scope_req_str}）。\n"
                "音檔已通過本機 FFmpeg 淨化轉檔（24kHz 單聲道 WAV），請試聽上方附件後點選下方按鈕決定："
            ),
            color=0x38BDF8,
        )
        embed.add_field(
            name="申請資訊",
            value=(
                f"• 槽位：**#{req['slot']}**（`u_{req['user_id']}_s{req['slot']}`）\n"
                f"• 聲線名稱：**{req['voice_name']}**｜申請範圍：{scope_req_str}\n"
                f"• 音檔時長：`{req['duration_sec']:.2f}` 秒"
            ),
            inline=False,
        )
        embed.add_field(name="📝 提交逐字稿（Prompt Text）", value=req["prompt_text"][:1024], inline=False)
        embed.add_field(
            name="⌨️ 指令備援（重啟後亦有效）",
            value=(
                f"`/voice clone_manage action:approve target:{req['id']} private` ／ "
                f"`/voice clone_manage action:approve target:{req['id']} public` ／ "
                f"`/voice clone_manage action:reject target:{req['id']} [原因]`"
            ),
            inline=False,
        )
        return await self._notify_owners_embed(
            embed,
            view=CloneReviewView(req["id"], request_public=request_public),
            file_bytes=wav_bytes,
            filename=f"clone_review_{req['id']}.wav",
            log_label=f"審核語音克隆 #{req['id']}",
        )

    async def _notify_owners_clone_auto_audit(
        self,
        *,
        voice_id: str,
        user_id: int,
        user_name: str,
        slot: int,
        voice_name: str,
        prompt_text: str,
        duration_sec: float = 0.0,
        wav_bytes: Optional[bytes] = None,
        request_public: bool = False,
    ) -> int:
        if request_public:
            title = f"🌐 成員申請公開語音克隆審核（{voice_name}）"
            desc = (
                f"成員 <@{user_id}>（`{user_name}`）新增了語音克隆（目前已先啟用供其本人使用），"
                "並**申請將此聲線開放為全服皆可選用的公開聲線**！\n"
                "請試聽音檔後，點選下方按鈕決定是否允許成為公開聲線："
            )
            color = 0x38BDF8
            scope_note = "🌐 申請成為公開聲線（等待擁有者允許）"
        else:
            title = f"🔔 成員新增私人語音克隆通知（{voice_name}）"
            desc = (
                f"成員 <@{user_id}>（`{user_name}`）已通過安全檢查並新增一組**私人克隆聲線**（僅限本人使用，未申請公開）。\n"
                "此通知供擁有者知悉與安全備查；若發現違規內容可點擊下方按鈕撤銷刪除："
            )
            color = 0x10B981
            scope_note = "🔒 僅限本人私人使用（未申請公開）"

        dur_note = f" | 時長：`{duration_sec:.2f}` 秒" if duration_sec > 0 else ""
        embed = discord.Embed(title=title, description=desc, color=color)
        embed.add_field(
            name="聲線資訊",
            value=(
                f"• 槽位：**#{slot}**（`{voice_id}`）\n"
                f"• 聲線名稱：**{voice_name}**{dur_note}\n"
                f"• 狀態：{scope_note}"
            ),
            inline=False,
        )
        embed.add_field(name="📝 提交逐字稿", value=prompt_text[:1024], inline=False)
        embed.add_field(
            name="⌨️ 指令管理",
            value=f"`/voice clone_manage action:revoke target:{user_id} {slot}` ／ `/voice clone_manage action:ban target:{user_id} [原因]`",
            inline=False,
        )
        return await self._notify_owners_embed(
            embed,
            view=CloneAuditView(voice_id, request_public=request_public),
            file_bytes=wav_bytes,
            filename=f"audit_{voice_id}.wav",
            log_label=f"備查語音克隆 {voice_id}",
        )

    async def _dm_user_safe(self, user_id: int, message_text: str) -> None:
        try:
            user = self.bot.get_user(user_id) or await self.bot.fetch_user(user_id)
            if user is not None:
                await user.send(message_text)
        except Exception:
            pass

    async def _notify_clone_applicant(self, req: dict, message_text: str) -> None:
        uid = int(req["user_id"])
        ch_id = req.get("channel_id")
        if ch_id:
            ch = self.bot.get_channel(int(ch_id))
            if ch is not None and hasattr(ch, "send"):
                try:
                    await ch.send(
                        f"<@{uid}> {message_text}",
                        allowed_mentions=discord.AllowedMentions(everyone=False, roles=False, users=True),
                    )
                    return
                except Exception:
                    pass
        await self._dm_user_safe(uid, message_text)

    async def _revoke_managed_clone(
        self,
        voice_id: str,
        *,
        requester_user_id: Optional[int] = None,
        log_context: str = "",
    ) -> bool:
        """Delete a managed clone from F5 backend (when configured), DB records, and user/guild prefs."""
        if self.synthesizer.is_f5_configured:
            try:
                await self.synthesizer.delete_f5_voice(voice_id, requester_user_id=requester_user_id)
            except Exception as exc:
                ctx_note = f"{log_context}, " if log_context else ""
                self.logger.error(
                    f"❌ 撤銷/刪除克隆聲線失敗 ({ctx_note}voice_id={voice_id}): {exc}",
                    exc_info=True,
                )
                return False
        await asyncio.to_thread(tts_engine.delete_user_clone_record, voice_id)
        await asyncio.to_thread(tts_engine.reset_prefs_using_voice, f"f5:{voice_id}")
        self.synthesizer.invalidate_voice_cache(voice_id)
        return True

    @staticmethod
    async def _update_interaction_card(
        interaction: discord.Interaction,
        *,
        view: discord.ui.View,
        footer_text: Optional[str] = None,
    ) -> None:
        msg = getattr(interaction, "message", None)
        if msg is None:
            return
        try:
            embeds = list(getattr(msg, "embeds", None) or [])
            if footer_text and embeds:
                embeds[0].set_footer(text=footer_text)
            await msg.edit(embeds=embeds, view=view)
        except Exception:
            pass

    async def _clear_pending_requests(
        self,
        user_id: int,
        *,
        status: str,
        reviewer_id: int,
        review_note: str = "",
    ) -> int:
        pending = await asyncio.to_thread(tts_engine.list_pending_clone_requests, user_id=user_id)
        for p in pending:
            await asyncio.to_thread(
                tts_engine.update_clone_request_status,
                p["id"],
                status,
                reviewer_id=reviewer_id,
                review_note=review_note,
            )
            await asyncio.to_thread(tts_engine.delete_pending_clone_wav, p["sanitized_audio_path"])
        return len(pending)
