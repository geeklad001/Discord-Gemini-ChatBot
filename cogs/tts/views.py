"""Interactive Discord UI Views for voice selection and voice clone moderation."""

from __future__ import annotations

import asyncio
import io
import math
from typing import TYPE_CHECKING, Optional

import discord

from cogs.tts.pipeline import TtsJob
from core.access_control import GuardedView
from core.config import resolve_bot_display_name
from engines import tts_engine
from engines.tts.effects import EFFECTS, normalize_effect, normalize_strength

if TYPE_CHECKING:
    from cogs.tts_cog import TtsCog


def build_voice_select_options(
    current_voice_id: str,
    f5_voices: list[dict],
    *,
    prefer_japanese: bool = False,
    jp_only: bool = False,
    f5_public_only: bool = False,
) -> tuple[list[discord.SelectOption], list[discord.SelectOption]]:
    """Build Edge-TTS and F5-TTS dropdown options with the active voice marked as default."""
    edge_items = list(tts_engine.EDGE_VOICES.items())
    if jp_only:
        edge_items = [(vid, meta) for vid, meta in edge_items if meta["short_name"].startswith("ja-")]
    elif prefer_japanese:
        edge_items.sort(key=lambda kv: 0 if kv[1].get("category") == "ja-JP" else 1)

    edge_options = [
        discord.SelectOption(
            label=meta["label"][:100],
            value=vid,
            description=meta["description"][:100],
            default=(vid == current_voice_id),
        )
        for vid, meta in edge_items[:25]
    ]

    f5_options: list[discord.SelectOption] = []
    if not jp_only:
        for fv in f5_voices[:25]:
            if f5_public_only and not fv.get("public"):
                continue
            if f5_public_only:
                tag = "公開"
                desc_text = fv.get("description") or "公開特色聲線"
            else:
                tag = "公開" if fv.get("public") else "專屬授權"
                desc_text = fv.get("description") or f"{tag}特色聲線"
            f5_options.append(
                discord.SelectOption(
                    label=f"🎙️ {fv['name']}"[:100],
                    value=fv["id"][:100],
                    description=f"[{tag}] {desc_text}"[:100],
                    default=(fv["id"] == current_voice_id),
                )
            )
    return edge_options, f5_options


async def send_voice_preview(
    cog: "TtsCog",
    interaction: discord.Interaction,
    *,
    sample_text: str,
    voice_id: str,
    user_id: Optional[int],
    rate_pct: int,
    pitch_hz: int,
    fallback_voice: str,
    job_label: str,
    vc_queued_msg: str,
    followup_prefix: str,
    filename_prefix: str,
    log_context: str,
    effect: str = "none",
    effect_strength: int = 100,
) -> None:
    """Shared preview handler: enqueue into active VC if connected, else return ephemeral audio."""
    vc = cog._get_connected_vc(interaction.guild) if interaction.guild else None
    if interaction.guild and vc is not None:
        err_msg = await cog._check_vc_control_permission(interaction.guild, interaction.user, vc)
        if err_msg:
            await interaction.response.send_message(err_msg, ephemeral=True)
            return

    rem = cog._check_preview_cooldown(interaction.user.id)
    if rem is not None:
        await interaction.response.send_message(
            f"⏱️ 試聽過於頻繁，請稍候 **{max(1, int(math.ceil(rem)))} 秒** 後再試。",
            ephemeral=True,
        )
        return

    if interaction.guild and vc is not None:
        pipeline = cog._get_or_create_pipeline(interaction.guild.id)
        ok = pipeline.enqueue(
            TtsJob(
                text=sample_text,
                voice_id=voice_id,
                user_id=user_id,
                rate_pct=rate_pct,
                pitch_hz=pitch_hz,
                fallback_voice=fallback_voice,
                label=job_label,
                effect=effect,
                effect_strength=effect_strength,
            )
        )
        msg = vc_queued_msg if ok else "⚠️ 語音佇列已滿，請稍後再試。"
        await interaction.response.send_message(msg, ephemeral=True)
        return

    await interaction.response.defer(ephemeral=True)
    try:
        audio_bytes, ext, used_fb = await cog.synthesizer.synthesize(
            sample_text,
            voice_id,
            user_id=user_id,
            rate_pct=rate_pct,
            pitch_hz=pitch_hz,
            fallback_voice=fallback_voice,
            effect=effect,
            effect_strength=effect_strength,
        )
        fb_note = "\n（特色聲線服務暫時不可用，已自動改用預設聲線試聽）" if used_fb else ""
        await interaction.followup.send(
            content=f"{followup_prefix}{fb_note}",
            file=discord.File(io.BytesIO(audio_bytes), filename=f"{filename_prefix}.{ext}"),
            ephemeral=True,
        )
    except Exception as exc:
        cog.logger.error(f"❌ {log_context}試聽合成失敗 (voice={voice_id}): {exc}", exc_info=True)
        await interaction.followup.send("❌ 語音試聽暫時無法產生，請稍後再試。", ephemeral=True)


def _sample_text_for_voice(voice_id: str, default_text: str, hk_text: str) -> str:
    vid_low = voice_id.lower()
    if "ja-jp" in vid_low:
        return "こんにちは、音声テストです。"
    if "zh-hk" in vid_low:
        return hk_text
    return default_text


class VoiceAdjustModal(discord.ui.Modal, title="調整語音"):
    rate = discord.ui.TextInput(label="語速（-50 至 +50%）", max_length=3)
    pitch = discord.ui.TextInput(label="音高（-30 至 +30 Hz）", max_length=3)
    strength = discord.ui.TextInput(label="音效強度（0 至 100%）", max_length=3)

    def __init__(self, view):
        super().__init__()
        self.voice_view = view
        data, prefix = view._current_settings()
        self.prefix = prefix
        self.rate.default = str(data[prefix + "rate_pct"])
        self.pitch.default = str(data[prefix + "pitch_hz"])
        self.strength.default = str(normalize_strength(data.get(prefix + "effect_strength", 100)))

    async def on_submit(self, interaction):
        if self.voice_view.is_finished() or self.prefix != self.voice_view._current_settings()[1]:
            await interaction.response.send_message("此面板已過期或已切換模式，請重新開啟微調。", ephemeral=True)
            return
        if not await self.voice_view.interaction_check(interaction):
            return
        try:
            rate, pitch, strength = int(str(self.rate)), int(str(self.pitch)), int(str(self.strength))
            if not (-50 <= rate <= 50 and -30 <= pitch <= 30 and 0 <= strength <= 100):
                raise ValueError
        except ValueError:
            await interaction.response.send_message("❌ 請輸入範圍內的整數。", ephemeral=True)
            return
        data, prefix = self.voice_view._current_settings()
        data.update({prefix + "rate_pct": rate, prefix + "pitch_hz": pitch, prefix + "effect_strength": strength})
        self.voice_view._rebuild_items()
        await interaction.response.edit_message(embed=self.voice_view.build_embed(), view=self.voice_view)


class _BaseVoiceSelectView(GuardedView):
    """Shared timeout, owner check, and dropdown wiring for voice selection views."""

    _not_owner_error = "❌ 這不是你的設定選單。"

    def __init__(self, cog: "TtsCog", owner_id: int, *, timeout: float = 180):
        super().__init__(timeout=timeout)
        self.cog = cog
        self.owner_id = owner_id
        self.message: Optional[discord.Message] = None
        self.f5_page = 0

    async def on_timeout(self) -> None:
        for child in self.children:
            if hasattr(child, "disabled"):
                child.disabled = True
        if self.message is not None:
            try:
                await self.message.edit(view=self)
            except Exception:
                pass

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if not await super().interaction_check(interaction):
            return False
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(self._not_owner_error, ephemeral=True)
            return False
        return True

    def _attach_voice_dropdowns(
        self,
        current_voice_id: str,
        f5_voices: list[dict],
        *,
        edge_placeholder: str,
        f5_placeholder: str,
        prefer_japanese: bool = False,
        jp_only: bool = False,
        f5_public_only: bool = False,
    ) -> None:
        if f5_public_only:
            f5_voices = [fv for fv in f5_voices if fv.get("public")]
        else:
            f5_voices = sorted(f5_voices, key=lambda fv: bool(fv.get("public")))
        pages = math.ceil(len(f5_voices) / 25)
        if not jp_only and pages > 1:
            self.f5_page %= pages
            page_button = discord.ui.Button(label=f"特色聲線下一頁（{self.f5_page + 1}/{pages}）", row=4)

            async def next_page(interaction):
                self.f5_page = (self.f5_page + 1) % pages
                self._rebuild_items()
                await interaction.response.edit_message(embed=self.build_embed(), view=self)

            page_button.callback = next_page
            self.add_item(page_button)
        edge_options, f5_options = build_voice_select_options(
            current_voice_id,
            f5_voices[self.f5_page * 25 :][:25],
            prefer_japanese=prefer_japanese,
            jp_only=jp_only,
            f5_public_only=f5_public_only,
        )
        edge_select = discord.ui.Select(
            placeholder=edge_placeholder,
            min_values=1,
            max_values=1,
            options=edge_options,
            row=0,
        )
        edge_select.callback = self.on_select_edge
        self.add_item(edge_select)

        if f5_options:
            f5_select = discord.ui.Select(
                placeholder=f5_placeholder,
                min_values=1,
                max_values=1,
                options=f5_options,
                row=1,
            )
            f5_select.callback = self.on_select_f5
            self.add_item(f5_select)

    def _attach_effect_controls(self) -> None:
        data, prefix = self._current_settings()
        current = normalize_effect(data.get(prefix + "effect", "none"))
        select = discord.ui.Select(
            placeholder="🎛️ 選擇音效",
            row=3,
            options=[
                discord.SelectOption(label=label[:100], value=key, default=key == current)
                for key, label in list(EFFECTS.items())[:25]
            ],
        )

        async def choose(interaction):
            data, prefix = self._current_settings()
            data[prefix + "effect"] = normalize_effect(interaction.data["values"][0])
            self._rebuild_items()
            await interaction.response.edit_message(embed=self.build_embed(), view=self)

        select.callback = choose
        self.add_item(select)
        for label, callback, style in (
            ("🎚️ 語速 / 音高 / 強度", self.on_adjust, discord.ButtonStyle.secondary),
            ("💾 儲存", self.on_save, discord.ButtonStyle.success),
            ("取消", self.on_cancel, discord.ButtonStyle.secondary),
        ):
            button = discord.ui.Button(label=label, style=style, row=4)
            button.callback = callback
            self.add_item(button)

    async def on_adjust(self, interaction):
        await interaction.response.send_modal(VoiceAdjustModal(self))

    async def on_cancel(self, interaction):
        self.stop()
        await interaction.response.edit_message(content="已取消未儲存的語音設定。", embed=None, view=None)

    async def _apply_voice_choice(self, interaction: discord.Interaction, voice_id: str) -> None:
        raise NotImplementedError

    async def on_select_edge(self, interaction: discord.Interaction) -> None:
        vid = interaction.data["values"][0]
        valid = any(
            isinstance(item, discord.ui.Select) and item.row in (0, 1) and any(opt.value == vid for opt in item.options)
            for item in self.children
        )
        if not valid:
            await interaction.response.send_message("此聲線已不在選單中，請重新選擇。", ephemeral=True)
            return
        await self._apply_voice_choice(interaction, vid)

    async def on_select_f5(self, interaction: discord.Interaction) -> None:
        await self.on_select_edge(interaction)


class VoiceSelectView(_BaseVoiceSelectView):
    """Interactive personal voice & speed/pitch selector open to all users (no clone upload)."""

    _not_owner_error = "❌ 這不是你的聲線設定選單，請自己輸入 `/voice panel` 開啟選單。"

    def __init__(
        self,
        cog: "TtsCog",
        owner_id: int,
        pref: dict,
        f5_voices: list[dict],
    ):
        self.pref = {"effect": "none", "effect_strength": 100, **pref}
        self.original_pref = self.pref.copy()
        self.reset_requested = False
        self.f5_voices = list(f5_voices)
        super().__init__(cog, owner_id)
        self._rebuild_items()

    def build_embed(self) -> discord.Embed:
        cur_label = tts_engine.get_voice_display_label(self.pref["voice_id"], self.f5_voices)
        rate_str = tts_engine.format_edge_rate(self.pref["rate_pct"])
        pitch_str = tts_engine.format_edge_pitch(self.pref["pitch_hz"])
        effect_note = f"{EFFECTS[normalize_effect(self.pref.get('effect', 'none'))]}（{normalize_strength(self.pref.get('effect_strength', 100))}%）"
        mode_note = "自訂設定" if self.pref.get("is_custom") else "預設聲線"
        mute_note = "🔇 已關閉（不會朗讀你在文字區打的字）" if self.pref.get("proxy_muted") else "🔊 開啟中"
        if getattr(self.cog.settings, "enable_user_voice_clone", False):
            if getattr(self.cog.settings, "tts_clone_approval_mode", "auto") == "manual":
                clone_note = (
                    "支援 `/voice clone_submit` 申請專屬克隆聲線"
                    "（上傳 3～15 秒清晰音檔＋逐字稿，待擁有者審核通過後啟用；輸入 `/voice clone_guide` 查看教學）"
                )
            else:
                clone_note = (
                    "支援 `/voice clone_submit` 自助建立私人克隆聲線"
                    "（上傳 3～15 秒清晰音檔＋逐字稿，安檢通過立即啟用；輸入 `/voice clone_guide` 查看教學）"
                )
        else:
            clone_note = "想使用自訂角色聲線？可輸入 `/voice clone_guide` 查看申請與聯絡說明"

        embed = discord.Embed(
            title="🎙️ 個人語音聲線設定",
            description=(
                f"• **目前聲線**：{cur_label}（{mode_note}）\n"
                f"• **語速 / 音高**：`{rate_str}` / `{pitch_str}`\n"
                f"• **音效 / 強度**：{effect_note}\n"
                f"• **自動代說朗讀**：{mute_note}\n"
                f"• **專屬語音克隆**：{clone_note}\n"
                "• 按「語速 / 音高 / 強度」調整數值，可先試聽再儲存。"
            ),
            color=0x38BDF8,
        )
        if self.f5_voices:
            embed.set_footer(text=f"⚡ 上排為內建標準聲線；下排為目前開放的 {len(self.f5_voices)} 組特色聲線")
        else:
            embed.set_footer(text="⚡ 選擇聲線與音效後，按儲存套用")
        return embed

    def _rebuild_items(self) -> None:
        self.clear_items()
        self._attach_voice_dropdowns(
            self.pref["voice_id"],
            self.f5_voices,
            edge_placeholder="⚡ 選擇內建標準聲線",
            f5_placeholder="🎙️ 選擇特色／專屬聲線",
        )

        self._attach_effect_controls()

        btn_reset = discord.ui.Button(
            label="🔄 恢復預設聲線",
            style=discord.ButtonStyle.secondary,
            row=2,
        )
        btn_reset.callback = self.on_reset
        self.add_item(btn_reset)

        btn_preview = discord.ui.Button(
            label="🔊 試聽目前聲線",
            style=discord.ButtonStyle.primary,
            row=2,
        )
        btn_preview.callback = self.on_preview
        self.add_item(btn_preview)

        is_muted = bool(self.pref.get("proxy_muted"))
        btn_toggle_mute = discord.ui.Button(
            label="🔊 恢復朗讀我的文字" if is_muted else "🔇 不要朗讀我的文字",
            style=discord.ButtonStyle.success if is_muted else discord.ButtonStyle.danger,
            row=2,
        )
        btn_toggle_mute.callback = self.on_toggle_mute
        self.add_item(btn_toggle_mute)

    def _current_settings(self):
        return self.pref, ""

    async def on_toggle_mute(self, interaction: discord.Interaction) -> None:
        self.pref["proxy_muted"] = not bool(self.pref.get("proxy_muted"))
        self._rebuild_items()
        await interaction.response.edit_message(embed=self.build_embed(), view=self)

    async def _apply_voice_choice(self, interaction: discord.Interaction, voice_id: str) -> None:
        self.pref["voice_id"] = voice_id
        self._rebuild_items()
        await interaction.response.edit_message(embed=self.build_embed(), view=self)

    async def on_reset(self, interaction: discord.Interaction) -> None:
        self.reset_requested = True
        self.pref.update(
            voice_id=self.cog.settings.tts_default_voice,
            rate_pct=0,
            pitch_hz=0,
            effect="none",
            effect_strength=100,
            proxy_muted=False,
        )
        self._rebuild_items()
        await interaction.response.edit_message(embed=self.build_embed(), view=self)

    async def on_save(self, interaction: discord.Interaction) -> None:
        fields = {
            key: self.pref[key]
            for key in ("voice_id", "rate_pct", "pitch_hz", "proxy_muted", "effect", "effect_strength")
            if self.reset_requested or self.pref[key] != self.original_pref.get(key)
        }
        if fields:
            await asyncio.to_thread(
                tts_engine.set_user_voice_pref,
                self.owner_id,
                default_voice=self.cog.settings.tts_default_voice,
                **fields,
            )
        self.stop()
        await interaction.response.edit_message(content="✅ 已儲存語音設定。", embed=None, view=None)

    async def on_preview(self, interaction: discord.Interaction) -> None:
        vid = self.pref["voice_id"]
        sample_text = _sample_text_for_voice(
            vid,
            default_text="你好，這是語音聲線測試。",
            hk_text="你好，呢個係語音聲線測試。",
        )
        label_str = tts_engine.get_voice_display_label(vid, self.f5_voices)
        await send_voice_preview(
            self.cog,
            interaction,
            sample_text=sample_text,
            voice_id=vid,
            user_id=self.owner_id,
            rate_pct=self.pref["rate_pct"],
            pitch_hz=self.pref["pitch_hz"],
            fallback_voice=self.cog.settings.tts_default_voice,
            job_label=f"試聽:{interaction.user.display_name}",
            vc_queued_msg="🔊 已加入語音頻道試聽佇列！",
            followup_prefix=f"🔊 **{label_str}** 試聽：",
            filename_prefix="voice_preview",
            log_context=f"個人聲線 (user={self.owner_id}) ",
            effect=normalize_effect(self.pref.get("effect")),
            effect_strength=normalize_strength(self.pref.get("effect_strength", 100)),
        )


class BotVoiceSelectView(_BaseVoiceSelectView):
    """Interactive guild-wide Bot AI voice & speed/pitch selector (Edge-TTS + public F5-TTS only)."""

    _not_owner_error = "❌ 這不是你開啟的設定選單，請自行輸入 `/voice bot` 開啟選單。"

    def __init__(
        self,
        cog: "TtsCog",
        owner_id: int,
        guild_id: int,
        g_cfg: dict,
        public_f5_voices: list[dict],
        mode: str = "general",
        bot_name: Optional[str] = None,
    ):
        self.guild_id = guild_id
        self.g_cfg = dict(g_cfg)
        self.original_cfg = dict(g_cfg)
        self.reset_modes: set[str] = set()
        self.public_f5_voices = [fv for fv in public_f5_voices if fv.get("public")]
        self.mode = "jp" if mode == "jp" else "general"
        guild_obj = cog.bot.get_guild(guild_id) if hasattr(getattr(cog, "bot", None), "get_guild") else None
        self.bot_name = (bot_name or "").strip()[:24] or resolve_bot_display_name(
            getattr(cog, "bot", None),
            guild=guild_obj,
            settings=getattr(cog, "settings", None),
        )
        super().__init__(cog, owner_id)
        self._rebuild_items()

    def build_embed(self) -> discord.Embed:
        gen_label = tts_engine.get_voice_display_label(self.g_cfg["ai_voice_id"], self.public_f5_voices)
        gen_rate = tts_engine.format_edge_rate(self.g_cfg["ai_rate_pct"])
        gen_pitch = tts_engine.format_edge_pitch(self.g_cfg["ai_pitch_hz"])
        gen_on = (
            "開啟"
            if self.g_cfg["ai_read_general"]
            else ("僅限綁定對象頻道" if self.g_cfg["allowed_channels"] else "關閉")
        )
        gen_mark = " 👉（編輯中）" if self.mode == "general" else ""

        lines = [
            f"• **💬 一般對話聲線**{gen_mark}：{gen_label}｜語速 `{gen_rate}` / 音高 `{gen_pitch}`（自動朗讀：**{gen_on}**）"
        ]
        if self.cog.settings.enable_japanese_mode or self.mode == "jp":
            jp_label = tts_engine.get_voice_display_label(self.g_cfg["ai_jp_voice_id"], self.public_f5_voices)
            jp_rate = tts_engine.format_edge_rate(self.g_cfg["ai_jp_rate_pct"])
            jp_pitch = tts_engine.format_edge_pitch(self.g_cfg["ai_jp_pitch_hz"])
            jp_on = "開啟" if self.g_cfg["ai_read_jp"] else "關閉"
            jp_mark = " 👉（編輯中）" if self.mode == "jp" else ""
            lines.append(
                f"• **🌸 日語共學聲線**{jp_mark}：{jp_label}｜語速 `{jp_rate}` / 音高 `{jp_pitch}`（自動朗讀：**{jp_on}**）"
            )

        data, prefix = self._current_settings()
        lines.append(
            f"• **音效 / 強度**：{EFFECTS[normalize_effect(data.get(prefix + 'effect'))]} / {normalize_strength(data.get(prefix + 'effect_strength', 100))}%（按「儲存」後套用）"
        )
        lines.append(
            "• 按「語速 / 音高 / 強度」調整目前模式，可先試聽再儲存。"
        )
        embed = discord.Embed(
            title=f"🤖 {self.bot_name} 的語音聲線設定"[:250],
            description="\n".join(lines),
            color=0xA855F7,
        )
        if self.mode == "jp":
            embed.set_footer(text="🌸 日語共學模式僅使用標準日語聲線（不使用克隆或非日語聲線）")
        elif self.public_f5_voices:
            embed.set_footer(
                text=f"⚡ 上排為內建標準聲線；下排為 {len(self.public_f5_voices)} 組公開特色聲線（不包含私人聲線）"
            )
        else:
            embed.set_footer(text=f"⚡ 全體成員皆可隨時切換 {self.bot_name} 的說話風格")
        return embed

    def _rebuild_items(self) -> None:
        self.clear_items()
        cur_vid = self.g_cfg["ai_jp_voice_id"] if self.mode == "jp" else self.g_cfg["ai_voice_id"]
        edge_ph = (
            f"🌸 設定 {self.bot_name}「日語共學」標準聲線"[:100]
            if self.mode == "jp"
            else f"🤖 設定 {self.bot_name}「一般對話」標準聲線"[:100]
        )
        self._attach_voice_dropdowns(
            cur_vid,
            self.public_f5_voices,
            edge_placeholder=edge_ph,
            f5_placeholder=f"🎙️ 設定 {self.bot_name} 公開特色聲線"[:100],
            prefer_japanese=(self.mode == "jp"),
            jp_only=(self.mode == "jp"),
            f5_public_only=True,
        )

        if self.cog.settings.enable_japanese_mode:
            toggle_label = "🌸 切換編輯：日語聲線" if self.mode == "general" else "💬 切換編輯：一般聲線"
            btn_toggle = discord.ui.Button(
                label=toggle_label,
                style=discord.ButtonStyle.secondary,
                row=2,
            )
            btn_toggle.callback = self.on_toggle_mode
            self.add_item(btn_toggle)

        self._attach_effect_controls()

        btn_reset = discord.ui.Button(
            label="🔄 恢復預設",
            style=discord.ButtonStyle.secondary,
            row=2,
        )
        btn_reset.callback = self.on_reset
        self.add_item(btn_reset)

        btn_preview = discord.ui.Button(
            label=f"🔊 試聽 {self.bot_name} 聲線"[:80],
            style=discord.ButtonStyle.primary,
            row=2,
        )
        btn_preview.callback = self.on_preview
        self.add_item(btn_preview)

    def _current_settings(self):
        return self.g_cfg, "ai_jp_" if self.mode == "jp" else "ai_"

    async def _apply_voice_choice(self, interaction: discord.Interaction, voice_id: str) -> None:
        self.g_cfg[("ai_jp_" if self.mode == "jp" else "ai_") + "voice_id"] = voice_id
        self._rebuild_items()
        await interaction.response.edit_message(embed=self.build_embed(), view=self)

    async def on_toggle_mode(self, interaction: discord.Interaction) -> None:
        self.mode = "jp" if self.mode == "general" else "general"
        self._rebuild_items()
        await interaction.response.edit_message(embed=self.build_embed(), view=self)

    async def on_reset(self, interaction: discord.Interaction) -> None:
        data, prefix = self._current_settings()
        self.reset_modes.add(prefix)
        data.update(
            {
                prefix + "voice_id": self.cog.settings.tts_jp_voice
                if self.mode == "jp"
                else self.cog.settings.tts_default_voice,
                prefix + "rate_pct": 0,
                prefix + "pitch_hz": 0,
                prefix + "effect": "none",
                prefix + "effect_strength": 100,
            }
        )
        self._rebuild_items()
        await interaction.response.edit_message(embed=self.build_embed(), view=self)

    async def on_save(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None or interaction.guild.id != self.guild_id:
            await interaction.response.send_message("❌ 此設定僅能在原伺服器儲存。", ephemeral=True)
            return
        fields = {}
        for prefix in ("ai_", "ai_jp_"):
            for key in ("voice_id", "rate_pct", "pitch_hz"):
                fields[prefix + key] = self.g_cfg[prefix + key]
            fields[prefix + "effect"] = normalize_effect(self.g_cfg.get(prefix + "effect"))
            fields[prefix + "effect_strength"] = normalize_strength(self.g_cfg.get(prefix + "effect_strength", 100))
        fields = {
            key: value
            for key, value in fields.items()
            if value != self.original_cfg.get(key, "none" if key.endswith("effect") else 100)
        }
        for prefix in self.reset_modes:
            default = self.cog.settings.tts_jp_voice if prefix == "ai_jp_" else self.cog.settings.tts_default_voice
            if self.g_cfg[prefix + "voice_id"] == default:
                fields[prefix + "voice_id"] = ""
        if fields:
            await self.cog._update_guild_settings(self.guild_id, **fields)
        self.stop()
        await interaction.response.edit_message(content="✅ 已儲存語音設定。", embed=None, view=None)

    async def on_preview(self, interaction: discord.Interaction) -> None:
        if self.mode == "jp":
            vid = self.g_cfg["ai_jp_voice_id"]
            rate_pct = self.g_cfg["ai_jp_rate_pct"]
            pitch_hz = self.g_cfg["ai_jp_pitch_hz"]
            fallback = self.cog.settings.tts_jp_voice
            sample_text = "こんにちは、私はあなたの日本語パートナーです。"
        else:
            vid = self.g_cfg["ai_voice_id"]
            rate_pct = self.g_cfg["ai_rate_pct"]
            pitch_hz = self.g_cfg["ai_pitch_hz"]
            fallback = self.cog.settings.tts_default_voice
            sample_text = _sample_text_for_voice(
                vid,
                default_text="你好，我是你的 AI 聊天夥伴，這是語音試聽。",
                hk_text="你好，我係你嘅 AI 聊天夥伴。",
            )

        label_str = tts_engine.get_voice_display_label(vid, self.public_f5_voices)
        await send_voice_preview(
            self.cog,
            interaction,
            sample_text=sample_text,
            voice_id=vid,
            user_id=None,
            rate_pct=rate_pct,
            pitch_hz=pitch_hz,
            fallback_voice=fallback,
            job_label=f"試聽:{self.bot_name}",
            vc_queued_msg=f"🔊 已將 {self.bot_name} 聲線試聽加入語音頻道佇列！",
            followup_prefix=f"🔊 {self.bot_name} 目前聲線（**{label_str}**）試聽：",
            filename_prefix="bot_voice_preview",
            log_context=f"機器人聲線 (guild={self.guild_id}) ",
            effect=normalize_effect(self.g_cfg.get(("ai_jp_" if self.mode == "jp" else "ai_") + "effect")),
            effect_strength=normalize_strength(
                self.g_cfg.get(("ai_jp_" if self.mode == "jp" else "ai_") + "effect_strength", 100)
            ),
        )


class CloneReviewView(GuardedView):
    """Persistent 1-click owner approval buttons delivered via DM for user voice clone requests."""

    def __init__(self, req_id: int, *, request_public: bool = True, disabled: bool = False):
        super().__init__(timeout=None)
        self.add_item(
            discord.ui.Button(
                label="✅ 核准為私人聲線",
                style=discord.ButtonStyle.success,
                custom_id=f"vc_approve_priv:{req_id}",
                disabled=disabled,
            )
        )
        if request_public:
            self.add_item(
                discord.ui.Button(
                    label="🌐 核准為公開聲線",
                    style=discord.ButtonStyle.primary,
                    custom_id=f"vc_approve_pub:{req_id}",
                    disabled=disabled,
                )
            )
        self.add_item(
            discord.ui.Button(
                label="❌ 拒絕申請",
                style=discord.ButtonStyle.danger,
                custom_id=f"vc_reject:{req_id}",
                disabled=disabled,
            )
        )


class CloneAuditView(GuardedView):
    """Persistent post-hoc owner moderation buttons for auto-approved user voice clones."""

    def __init__(
        self,
        voice_id: str,
        *,
        request_public: bool = False,
        promote_disabled: bool = False,
        all_disabled: bool = False,
    ):
        super().__init__(timeout=None)
        if request_public:
            self.add_item(
                discord.ui.Button(
                    label="🌐 允許成為公開聲線",
                    style=discord.ButtonStyle.primary,
                    custom_id=f"vc_promote_pub:{voice_id}",
                    disabled=all_disabled or promote_disabled,
                )
            )
            self.add_item(
                discord.ui.Button(
                    label="🔒 維持私人（不公開）",
                    style=discord.ButtonStyle.secondary,
                    custom_id=f"vc_keep_priv:{voice_id}",
                    disabled=all_disabled or promote_disabled,
                )
            )
        self.add_item(
            discord.ui.Button(
                label="🗑️ 撤銷刪除此聲線",
                style=discord.ButtonStyle.danger,
                custom_id=f"vc_audit_revoke:{voice_id}",
                disabled=all_disabled,
            )
        )
