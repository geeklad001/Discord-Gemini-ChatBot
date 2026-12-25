"""User voice clone submission, public sharing requests, and slot management handlers."""

from __future__ import annotations

import asyncio
import os
import re
import time
from datetime import datetime
from pathlib import Path
from typing import Optional

import discord
from discord.ext import commands

from engines import assistant_db, tts_engine


class CloneSubmissionMixin:
    """Mixin providing user-facing !voiceclone guide, submission, list, delete, cancel, and public request flows."""

    @staticmethod
    def _parse_user_id_token(token: Optional[str]) -> Optional[int]:
        raw = (token or "").strip()
        m = re.match(r"^<@!?(\d+)>$", raw) or re.match(r"^(\d+)$", raw)
        return int(m.group(1)) if m else None

    def _build_voice_clone_guide_embed(self, user_id: int) -> discord.Embed:
        clones = tts_engine.list_user_clones(user_id=user_id)
        pending = tts_engine.list_pending_clone_requests(user_id=user_id)
        max_slots = self.settings.tts_clone_max_per_user
        total_clones = tts_engine.count_total_user_clones()

        is_auto = self.settings.tts_clone_approval_mode != "manual"
        mode_desc = (
            "上傳音檔通過安全檢查與音訊處理後，將**立即啟用為你的私人專屬聲線**（僅限本人可用，無須等待審核）；"
            "若希望分享給全服大家使用，可加上 `public`（或 `公開`）一併申請成為公開聲線！"
            if is_auto
            else "上傳音檔後會先經過安全檢查與音訊處理，並送交機器人擁有者一鍵審核通過即可使用！"
        )

        embed = discord.Embed(
            title="🎙️ 專屬語音克隆（自助建立）" if is_auto else "🎙️ 專屬語音克隆（申請審核）",
            description=(
                f"目前你的專屬槽位：**{len(clones)} / {max_slots}**｜"
                f"伺服器總額度：**{total_clones} / {self.settings.tts_clone_max_total}**\n"
                + mode_desc
            ),
            color=0xA855F7,
        )
        embed.add_field(
            name="📤 如何建立聲線（私密上傳音檔）",
            value=(
                "• **請使用 `/voice clone_submit` 私密上傳音檔與逐字稿（僅您自己可見，其他人看不到上傳過程與音檔）**\n"
                "• **私人自用（預設）**：`/voice clone_submit audio:<音檔> transcript:大家好，今天一起來聊天吧！ name:溫柔旁白`\n"
                "• **同時申請成為公開聲線**：加上 `request_public:True`（可選填 `slot:1` 或 `2` 指定槽位）\n"
                "• 音檔要求：**3～15 秒**清晰人聲（`.wav/.mp3/.m4a/.ogg/.flac`，≤ 5MB），逐字稿 5～120 字"
            ),
            inline=False,
        )
        embed.add_field(
            name="🛠️ 管理我的聲線",
            value=(
                "`/voice clone_manage action:list` — 私密查看我的克隆槽位與公開／私人狀態\n"
                "`/voice clone_manage action:public target:<1|2>` — 將已建立的私人聲線申請開放為全服公開聲線\n"
                "`/voice clone_manage action:delete target:<1|2>` — 刪除指定槽位並釋放名額\n"
                "`/voice clone_manage action:cancel` — 取消待審申請（僅手動審核模式）\n"
                + (f"⏳ 目前有待審核申請 **#{pending[0]['id']}**（槽位 {pending[0]['slot']}）" if pending else "")
            ),
            inline=False,
        )
        embed.set_footer(text="成員克隆預設僅限本人使用並受隱私權限隔離；申請公開須經擁有者允許")
        return embed

    def _parse_clone_submission_args(
        self,
        raw: str,
        user_clones: list[dict],
        fallback_display_name: str,
    ) -> tuple[int, str, str, bool]:
        text = (raw or "").strip()
        max_slots = self.settings.tts_clone_max_per_user
        chosen_slot: Optional[int] = None
        request_public = False

        pub_tokens = {"public", "pub", "公開", "共享", "[公開]", "(公開)"}
        priv_tokens = {"private", "priv", "私人", "自用", "[私人]", "(私人)"}

        for _ in range(2):
            parts = text.split(maxsplit=1)
            if not parts:
                break
            head = parts[0].strip()
            head_low = head.lower()
            if chosen_slot is None and head.isdigit():
                cand = int(head)
                if 1 <= cand <= max_slots:
                    chosen_slot = cand
                    text = parts[1].strip() if len(parts) > 1 else ""
                    continue
            if head_low in pub_tokens:
                request_public = True
                text = parts[1].strip() if len(parts) > 1 else ""
                continue
            if head_low in priv_tokens:
                request_public = False
                text = parts[1].strip() if len(parts) > 1 else ""
                continue
            break

        if chosen_slot is None:
            used_slots = {int(c["slot"]) for c in user_clones}
            for s in range(1, max_slots + 1):
                if s not in used_slots:
                    chosen_slot = s
                    break
            if chosen_slot is None:
                chosen_slot = 1

        if "|" in text:
            raw_name, raw_prompt = text.split("|", 1)
        else:
            raw_name, raw_prompt = "", text

        voice_name = tts_engine.sanitize_clone_voice_name(
            raw_name,
            fallback=f"{fallback_display_name} #{chosen_slot}",
        )
        return chosen_slot, voice_name, raw_prompt.strip(), request_public

    async def _handle_clone_request_public(self, ctx: commands.Context, slot_arg: Optional[str]) -> None:
        if not self.synthesizer.is_f5_configured:
            self.logger.warning("⚠️ 成員嘗試申請公開語音克隆，但 TTS_API_URL 未設定。")
            await ctx.send("⚠️ 語音克隆服務目前尚未開放，請聯絡管理員。")
            return

        ban_row = await asyncio.to_thread(tts_engine.get_clone_ban, ctx.author.id)
        if ban_row is not None:
            reason_txt = f"（原因：{ban_row['reason']}）" if ban_row.get("reason") else ""
            await ctx.send(self._clip_reply(f"🚫 你已被限制申請語音克隆{reason_txt}。"))
            return

        is_owner = await self.is_bot_owner(ctx.author)
        cooldowns = getattr(self, "_clone_public_cooldowns", None)
        if cooldowns is None:
            cooldowns = {}
            self._clone_public_cooldowns = cooldowns
        if not is_owner and self.settings.tts_clone_cooldown_seconds > 0:
            last_pub = cooldowns.get(ctx.author.id)
            if last_pub is not None:
                elapsed = time.monotonic() - last_pub
                if 0 <= elapsed < self.settings.tts_clone_cooldown_seconds:
                    rem = max(1, int(self.settings.tts_clone_cooldown_seconds - elapsed))
                    await ctx.send(f"⏱️ 提交公開申請過於頻繁，請稍候 **{rem} 秒** 後再試。")
                    return

        clones = await asyncio.to_thread(tts_engine.list_user_clones, user_id=ctx.author.id)
        if not clones:
            await ctx.send(
                "ℹ️ 你目前還沒有已建立的語音克隆。若要建立並同時申請公開，請夾帶音檔傳送：\n"
                "`/voice clone_submit audio:<音檔> transcript:<音檔逐字稿> request_public:True`"
            )
            return

        chosen_slot: Optional[int] = None
        if slot_arg and slot_arg.strip().isdigit():
            chosen_slot = int(slot_arg.strip())
        elif len(clones) == 1:
            chosen_slot = int(clones[0]["slot"])
        else:
            await ctx.send("💡 你有多組克隆聲線，請指定槽位編號：`/voice clone_manage action:public target:<1|2>`")
            return

        target = next((c for c in clones if int(c["slot"]) == chosen_slot), None)
        if target is None:
            await ctx.send(f"❌ 你的槽位 **{chosen_slot}** 目前沒有已啟用的克隆聲線。")
            return
        if target.get("is_public"):
            await ctx.send(f"🌐 你的槽位 **{chosen_slot}**（**{target['voice_name']}**）已經是公開聲線囉！")
            return

        voice_id = str(target["voice_id"])

        def _read_local_clone_wav() -> Optional[bytes]:
            if not tts_engine.MANAGED_VOICE_ID_RE.match(voice_id):
                return None
            f5_dir = os.getenv("F5_TTS_DATA_DIR", "").strip()
            if f5_dir:
                clones_dir = (Path(f5_dir) / "user_clones").resolve()
            else:
                clones_dir = (assistant_db.DATA_DIR / "tts_voices" / "user_clones").resolve()
            candidate = (clones_dir / f"{voice_id}.wav").resolve()
            if not candidate.is_relative_to(clones_dir) or not candidate.is_file():
                return None
            return candidate.read_bytes()

        try:
            wav_bytes = await asyncio.to_thread(_read_local_clone_wav)
        except Exception:
            wav_bytes = None

        cooldowns[ctx.author.id] = time.monotonic()
        await self._notify_owners_clone_auto_audit(
            voice_id=voice_id,
            user_id=ctx.author.id,
            user_name=getattr(ctx.author, "display_name", str(ctx.author.id)),
            slot=chosen_slot,
            voice_name=target["voice_name"],
            prompt_text=target["prompt_text"],
            duration_sec=0.0,
            wav_bytes=wav_bytes,
            request_public=True,
        )
        await ctx.send(
            f"📨 已將你的槽位 **#{chosen_slot}**（**{target['voice_name']}**）送出「🌐 公開聲線」申請，待機器人擁有者允許後即開放全服成員選用！"
        )

    async def _submit_clone_auto(
        self,
        ctx: commands.Context,
        *,
        slot: int,
        voice_name: str,
        clean_prompt: str,
        wav_bytes: bytes,
        duration_sec: float,
        overwriting: bool,
        request_public: bool,
    ) -> None:
        async with self._get_clone_global_lock():
            if not overwriting:
                total_clones = await asyncio.to_thread(tts_engine.count_total_user_clones)
                if total_clones >= self.settings.tts_clone_max_total:
                    await ctx.send(
                        f"⚠️ 伺服器成員語音克隆總數已達上限（{total_clones}/{self.settings.tts_clone_max_total}），暫無法新增新槽位。"
                    )
                    return
            try:
                reg = await self.synthesizer.register_f5_voice(
                    audio_bytes=wav_bytes,
                    owner_user_id=ctx.author.id,
                    slot=slot,
                    name=voice_name,
                    prompt_text=clean_prompt,
                    public=False,
                    max_per_user=self.settings.tts_clone_max_per_user,
                    max_total=self.settings.tts_clone_max_total,
                )
            except ConnectionError as exc:
                self.logger.error(
                    f"❌ 語音克隆自動註冊失敗（後端未連線, user={ctx.author.id}, slot={slot}）: {exc}"
                )
                await ctx.send("⚠️ 語音克隆服務暫時無法使用，請稍後再試或通知管理員。")
                return
            except Exception as exc:
                self.logger.error(
                    f"❌ 語音克隆自動註冊失敗 (user={ctx.author.id}, slot={slot}): {exc}",
                    exc_info=True,
                )
                await ctx.send("❌ 語音克隆註冊失敗，請稍後再試或通知管理員。")
                return

            voice_id = reg["voice_id"]
            await asyncio.to_thread(
                tts_engine.upsert_user_clone,
                voice_id=voice_id,
                user_id=ctx.author.id,
                slot=slot,
                voice_name=voice_name,
                prompt_text=clean_prompt,
                is_public=False,
                approved_by=ctx.author.id,
            )
            await asyncio.to_thread(
                tts_engine.create_clone_request,
                guild_id=ctx.guild.id if ctx.guild else None,
                channel_id=ctx.channel.id if ctx.channel else None,
                user_id=ctx.author.id,
                user_name=getattr(ctx.author, "display_name", str(ctx.author.id)),
                slot=slot,
                voice_name=voice_name,
                prompt_text=clean_prompt,
                sanitized_audio_path="",
                duration_sec=duration_sec,
                status="auto_approved",
            )
            self.synthesizer.invalidate_voice_cache(voice_id)

        overwrite_note = "（已覆蓋此槽位舊聲線）" if overwriting else ""
        if request_public:
            pub_status_note = "🔒 目前已先啟用供你本人使用｜⏳ 已同步送出「🌐 公開聲線」申請，待擁有者允許後即開放全服使用"
            share_tip = f"• 你現在就可以先輸入 `/voice set {voice_name}` 或 `/voice panel` 切換自己使用！"
        else:
            pub_status_note = "🔒 僅限本人使用（未申請公開）"
            share_tip = (
                f"• 現在輸入 `/voice set {voice_name}` 或 `/voice panel` 即可切換使用！"
                f"（日後若想分享給大家用，可使用 `/voice clone_manage action:public target:{slot}` 申請公開）"
            )
        await ctx.send(
            self._clip_reply(
                f"✅ 你的專屬語音克隆已通過安全檢查並**立即啟用**！{overwrite_note}\n"
                f"• 槽位：**#{slot}**（`{voice_name}`｜ID:`{voice_id}`｜{pub_status_note}｜時長 `{duration_sec:.2f}` 秒）\n"
                + share_tip
            )
        )
        await self._notify_owners_clone_auto_audit(
            voice_id=voice_id,
            user_id=ctx.author.id,
            user_name=getattr(ctx.author, "display_name", str(ctx.author.id)),
            slot=slot,
            voice_name=voice_name,
            prompt_text=clean_prompt,
            duration_sec=duration_sec,
            wav_bytes=wav_bytes,
            request_public=request_public,
        )

    async def _submit_clone_manual(
        self,
        ctx: commands.Context,
        *,
        slot: int,
        voice_name: str,
        clean_prompt: str,
        wav_bytes: bytes,
        duration_sec: float,
        overwriting: bool,
        request_public: bool,
    ) -> None:
        async with self._get_clone_global_lock():
            wav_path = await asyncio.to_thread(tts_engine.save_pending_clone_wav, wav_bytes)
            req = await asyncio.to_thread(
                tts_engine.create_clone_request,
                guild_id=ctx.guild.id if ctx.guild else None,
                channel_id=ctx.channel.id if ctx.channel else None,
                user_id=ctx.author.id,
                user_name=getattr(ctx.author, "display_name", str(ctx.author.id)),
                slot=slot,
                voice_name=voice_name,
                prompt_text=clean_prompt,
                sanitized_audio_path=str(wav_path),
                duration_sec=duration_sec,
            )

        dm_cnt = await self._notify_owners_for_clone_review(req, wav_bytes, request_public=request_public)
        overwrite_note = "（審核通過後將覆蓋該槽位舊聲線）" if overwriting else ""
        dm_note = (
            "已透過私訊傳送試聽與一鍵審核卡片給機器人擁有者。"
            if dm_cnt > 0
            else "已寫入待審佇列（擁有者可使用 `/voice clone_manage action:pending` 查看與審核）。"
        )
        scope_tag = "🌐 申請公開聲線" if request_public else "🔒 申請私人自用"
        await ctx.send(
            self._clip_reply(
                f"📨 已送出語音克隆申請 **#{req['id']}**（{scope_tag}）！{overwrite_note}\n"
                f"• 槽位：**#{slot}**（`{voice_name}`） | 時長：`{duration_sec:.2f}` 秒\n"
                f"• {dm_note}"
            )
        )

    async def _handle_voiceclone_structured(
        self,
        ctx: commands.Context,
        *,
        transcript: str,
        name: str = "",
        slot: Optional[int] = None,
        request_public: bool = False,
    ) -> None:
        if not self.settings.enable_user_voice_clone:
            await self._send_voice_clone_notice(ctx)
            return
        attachments = list(getattr(ctx.message, "attachments", None) or [])
        if not attachments:
            await ctx.send(embed=await asyncio.to_thread(self._build_voice_clone_guide_embed, ctx.author.id))
            return
        await self._handle_clone_submission(
            ctx,
            "",
            attachments[0],
            structured_transcript=transcript,
            structured_name=name,
            structured_slot=slot,
            structured_request_public=request_public,
        )

    async def _handle_clone_submission(
        self,
        ctx: commands.Context,
        raw: str,
        attachment: discord.Attachment,
        *,
        structured_transcript: Optional[str] = None,
        structured_name: str = "",
        structured_slot: Optional[int] = None,
        structured_request_public: bool = False,
    ) -> None:
        async with self._get_clone_user_lock(ctx.author.id):
            if not self.synthesizer.is_f5_configured:
                self.logger.warning("⚠️ 成員嘗試申請語音克隆，但 TTS_API_URL 未設定。")
                await ctx.send("⚠️ 語音克隆服務目前尚未開放，請聯絡管理員。")
                return

            ban_row = await asyncio.to_thread(tts_engine.get_clone_ban, ctx.author.id)
            if ban_row is not None:
                reason_txt = f"（原因：{ban_row['reason']}）" if ban_row.get("reason") else ""
                await ctx.send(self._clip_reply(f"🚫 你已被限制申請語音克隆{reason_txt}。"))
                return

            pending = await asyncio.to_thread(tts_engine.list_pending_clone_requests, user_id=ctx.author.id)
            if pending:
                await ctx.send(
                    f"⏳ 你目前已有待審核的申請 **#{pending[0]['id']}**（槽位 {pending[0]['slot']}），"
                    "請等待審核完成或使用 `/voice clone_manage action:cancel` 取消後再重新提交。"
                )
                return

            is_owner = await self.is_bot_owner(ctx.author)
            if not is_owner and self.settings.tts_clone_cooldown_seconds > 0:
                last_ts = await asyncio.to_thread(tts_engine.get_user_last_clone_request_ts, ctx.author.id)
                if last_ts is not None:
                    elapsed = (datetime.now(tts_engine.TZ_TAIPEI) - last_ts).total_seconds()
                    if 0 <= elapsed < self.settings.tts_clone_cooldown_seconds:
                        rem = int(self.settings.tts_clone_cooldown_seconds - elapsed)
                        await ctx.send(f"⏱️ 提交過於頻繁，請稍候 **{rem} 秒** 後再提交新的語音克隆申請。")
                        return

            user_clones = await asyncio.to_thread(tts_engine.list_user_clones, user_id=ctx.author.id)
            fallback_name = getattr(ctx.author, "display_name", f"User{ctx.author.id}")
            if structured_transcript is not None:
                max_slots = self.settings.tts_clone_max_per_user
                if structured_slot is not None:
                    chosen_slot = int(structured_slot)
                    if not (1 <= chosen_slot <= max_slots):
                        await ctx.send(f"❌ 槽位編號必須介於 1～{max_slots} 之間。")
                        return
                    slot = chosen_slot
                else:
                    used_slots = {int(c["slot"]) for c in user_clones}
                    slot = next((s for s in range(1, max_slots + 1) if s not in used_slots), 1)
                voice_name = tts_engine.sanitize_clone_voice_name(
                    structured_name,
                    fallback=f"{fallback_name} #{slot}",
                )
                raw_prompt = str(structured_transcript).strip()
                request_public = bool(structured_request_public)
            else:
                slot, voice_name, raw_prompt, request_public = self._parse_clone_submission_args(
                    raw, user_clones, fallback_name
                )
            overwriting = any(int(c["slot"]) == slot for c in user_clones)
            if not overwriting:
                total_clones = await asyncio.to_thread(tts_engine.count_total_user_clones)
                if total_clones >= self.settings.tts_clone_max_total:
                    await ctx.send(
                        f"⚠️ 伺服器成員語音克隆總數已達上限（{total_clones}/{self.settings.tts_clone_max_total}），暫無法新增新槽位。"
                    )
                    return

            ok_prompt, clean_prompt_or_err = tts_engine.validate_clone_prompt_text(raw_prompt)
            if not ok_prompt:
                await ctx.send(f"❌ {clean_prompt_or_err}")
                return

            att_size = int(getattr(attachment, "size", 0) or 0)
            if att_size > tts_engine.CLONE_MAX_UPLOAD_BYTES:
                await ctx.send(
                    f"❌ 附件檔案過大（{att_size / (1024 * 1024):.1f} MB），上限為 {tts_engine.CLONE_MAX_UPLOAD_BYTES // (1024 * 1024)} MB。"
                )
                return

            att_name = str(getattr(attachment, "filename", "") or "")
            ext = Path(att_name).suffix.lower()
            if ext not in tts_engine.CLONE_ALLOWED_EXTENSIONS:
                await ctx.send(
                    f"❌ 不支援的音訊副檔名 `{ext or '未知'}`，僅接受 `wav / mp3 / m4a / ogg / flac`。"
                )
                return

            try:
                async with self._get_clone_ffmpeg_sem():
                    raw_bytes = await attachment.read()
                    wav_bytes, duration_sec = await tts_engine.sanitize_clone_audio_bytes(raw_bytes, att_name)
            except ValueError as exc:
                self.logger.info(f"⏭️ [VoiceClone] 成員 {ctx.author.id} 音檔檢查未通過: {exc}")
                await ctx.send(f"❌ 音檔檢查未通過：{exc}")
                return
            except Exception as exc:
                self.logger.error(f"❌ 語音克隆音訊處理異常 (user={ctx.author.id}, file={att_name}): {exc}", exc_info=True)
                await ctx.send("❌ 音訊處理暫時發生問題，請稍後再試或通知管理員。")
                return

            submit_fn = (
                self._submit_clone_auto
                if self.settings.tts_clone_approval_mode != "manual"
                else self._submit_clone_manual
            )
            await submit_fn(
                ctx,
                slot=slot,
                voice_name=voice_name,
                clean_prompt=clean_prompt_or_err,
                wav_bytes=wav_bytes,
                duration_sec=duration_sec,
                overwriting=overwriting,
                request_public=request_public,
            )

    async def _handle_clone_list(self, ctx: commands.Context, arg: Optional[str] = None) -> None:
        show_all = (arg or "").strip().lower() in ("all", "全部") and await self.is_bot_owner(ctx.author)
        clones = await asyncio.to_thread(tts_engine.list_user_clones, user_id=None if show_all else ctx.author.id)
        pending = await asyncio.to_thread(
            tts_engine.list_pending_clone_requests, user_id=None if show_all else ctx.author.id
        )

        title = (
            "🎙️ 全伺服器成員克隆清單"
            if show_all
            else f"🎙️ {str(ctx.author.display_name)[:64]} 的語音克隆槽位"
        )
        lines: list[str] = []
        if clones:
            for c in clones[:20]:
                vis = "🌐 公開" if c["is_public"] else "🔒 私人"
                owner_tag = f" (<@{c['user_id']}>)" if show_all else ""
                lines.append(f"• 槽位 **{c['slot']}**{owner_tag}：`{c['voice_name']}` ({vis}｜ID:`{c['voice_id']}`)")
        else:
            lines.append("• 目前尚無已啟用的克隆聲線。")

        if pending:
            lines.append("\n**⏳ 待審核申請**")
            for p in pending[:10]:
                owner_tag = f" <@{p['user_id']}>" if show_all else ""
                lines.append(f"• **#{p['id']}**{owner_tag} 槽位 {p['slot']}：`{p['voice_name']}` ({p['duration_sec']:.1f}s)")

        embed = discord.Embed(title=title, description="\n".join(lines)[:3900], color=0xA855F7)
        total_clones = await asyncio.to_thread(tts_engine.count_total_user_clones)
        embed.set_footer(
            text=f"個人上限：{self.settings.tts_clone_max_per_user} 組｜全服上限：{total_clones}/{self.settings.tts_clone_max_total}"
        )
        await ctx.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())

    async def _handle_clone_delete(self, ctx: commands.Context, slot_arg: Optional[str]) -> None:
        if not slot_arg or not slot_arg.strip().isdigit():
            await ctx.send("💡 用法：`/voice clone_manage action:delete target:<1|2>`（請指定要刪除的槽位編號）。")
            return
        slot = int(slot_arg.strip())
        voice_id = f"u_{ctx.author.id}_s{slot}"
        clones = await asyncio.to_thread(tts_engine.list_user_clones, user_id=ctx.author.id)
        target = next((c for c in clones if c["voice_id"] == voice_id), None)
        if target is None:
            await ctx.send(f"❌ 你的槽位 **{slot}** 目前沒有已註冊的克隆聲線。")
            return

        if not await self._revoke_managed_clone(
            voice_id,
            requester_user_id=ctx.author.id,
            log_context=f"user={ctx.author.id}",
        ):
            await ctx.send("⚠️ 暫時無法移除此聲線，語音服務目前無法回應，請稍後再試。")
            return

        await ctx.send(f"🗑️ 已刪除你的槽位 **{slot}** 克隆聲線：**{target['voice_name']}**。")

    async def _handle_clone_cancel(self, ctx: commands.Context) -> None:
        count = await self._clear_pending_requests(ctx.author.id, status="canceled", reviewer_id=ctx.author.id)
        if count == 0:
            await ctx.send("ℹ️ 你目前沒有待審核中的語音克隆申請。")
            return
        await ctx.send(f"🚫 已取消你的待審語音克隆申請（共 {count} 筆）並清除暫存音檔。")
