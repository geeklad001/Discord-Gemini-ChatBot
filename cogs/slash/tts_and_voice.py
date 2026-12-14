"""Voice channel playback (/tts) and personal/bot/clone voice settings (/voice) Slash Commands."""

from typing import Optional

import discord
from discord import app_commands

from cogs.slash.i18n import _T
from engines import tts_engine


class SlashTtsVoiceMixin:
    """Slash commands for /tts and /voice (100% parity with !join/!leave/!say/!skip/!tts/!voice/!botvoice/!voiceclone)."""

    tts = app_commands.Group(
        name="tts",
        description=_T(
            "Voice channel playback & TTS permission settings",
            "🔊 語音頻道連線、代說朗讀與 TTS 頻道權限控制",
        ),
    )
    voice = app_commands.Group(
        name="voice",
        description=_T(
            "Personal voices, bot AI voices & voice cloning",
            "🎙️ 個人聲線、機器人 AI 聲線與專屬語音克隆",
        ),
    )

    # ------------------------------------------------------------------
    # 🔊 /tts (13 subcommands)
    # ------------------------------------------------------------------
    @tts.command(
        name="join",
        description=_T("Join your current voice channel", "讓機器人加入你目前所在的語音頻道"),
    )
    async def tts_join(self, interaction: discord.Interaction) -> None:
        await self._run_cog_command(
            interaction,
            "TtsCog",
            ephemeral=False,
            runner=lambda cog, ctx: cog.join_command.callback(cog, ctx),
        )

    @tts.command(
        name="leave",
        description=_T("Leave the voice channel and clear queue", "讓機器人離開語音頻道並清空佇列"),
    )
    async def tts_leave(self, interaction: discord.Interaction) -> None:
        await self._run_cog_command(
            interaction,
            "TtsCog",
            ephemeral=False,
            runner=lambda cog, ctx: cog.leave_command.callback(cog, ctx),
        )

    @tts.command(
        name="say",
        description=_T("Speak text aloud in your voice channel", "立即在語音頻道代為朗讀指定文字"),
    )
    @app_commands.describe(text=_T("Text content to speak aloud", "要朗讀的文字內容"))
    async def tts_say(self, interaction: discord.Interaction, text: str) -> None:
        await self._run_cog_command(
            interaction,
            "TtsCog",
            ephemeral=True,
            fallback_msg="🔊 已加入語音朗讀佇列！",
            runner=lambda cog, ctx: cog.say_command.callback(cog, ctx, text=text),
        )

    @tts.command(
        name="skip",
        description=_T("Skip the currently playing TTS audio", "跳過目前正在播放的語音段落"),
    )
    async def tts_skip(self, interaction: discord.Interaction) -> None:
        await self._run_cog_command(
            interaction,
            "TtsCog",
            ephemeral=True,
            runner=lambda cog, ctx: cog.skip_command.callback(cog, ctx),
        )

    @tts.command(
        name="status",
        description=_T(
            "View voice connection & TTS engine status",
            "查看目前語音連線與 TTS 引擎狀態（擁有者可看顯存詳情）",
        ),
    )
    async def tts_status(self, interaction: discord.Interaction) -> None:
        await self._run_cog_command(
            interaction,
            "TtsCog",
            ephemeral=True,
            runner=lambda cog, ctx: cog.tts_command.callback(cog, ctx, action="status", arg=None),
        )

    @tts.command(
        name="channels",
        description=_T("List proxy TTS channels and ignore list", "查看目前伺服器 TTS 對象頻道與忽略清單"),
    )
    async def tts_channels(self, interaction: discord.Interaction) -> None:
        await self._run_cog_command(
            interaction,
            "TtsCog",
            ephemeral=True,
            runner=lambda cog, ctx: cog.tts_command.callback(cog, ctx, action="channels", arg=None),
        )

    @tts.command(
        name="channel",
        description=_T(
            "Manage proxy TTS target channels (Admin)",
            "管理代說對象文字頻道（add / remove / clear / list）",
        ),
    )
    @app_commands.describe(
        action=_T("Channel management action", "選擇頻道管理操作"),
        target=_T(
            "Target text channel (optional for add/remove)",
            "目標文字頻道（執行 add / remove 時選填，留空為當前頻道）",
        ),
    )
    @app_commands.choices(
        action=[
            app_commands.Choice(
                name=_T("List — Show bound proxy TTS channels", "📋 查看清單 — 列出目前綁定的代說頻道"),
                value="list",
            ),
            app_commands.Choice(
                name=_T("Add — Enable proxy TTS in target channel", "➕ 加入綁定 — 啟用指定頻道的自動代說"),
                value="add",
            ),
            app_commands.Choice(
                name=_T("Remove — Unbind target channel from TTS", "➖ 移除綁定 — 取消指定頻道的自動代說"),
                value="remove",
            ),
            app_commands.Choice(
                name=_T("Clear — Reset to voice channel chat only", "🧹 清空全部 — 僅保留語音房內建文字區"),
                value="clear",
            ),
        ]
    )
    async def tts_channel(
        self,
        interaction: discord.Interaction,
        action: str = "list",
        target: Optional[discord.TextChannel] = None,
    ) -> None:
        arg_str = f"{action} <#{target.id}>" if target is not None else action
        await self._run_cog_command(
            interaction,
            "TtsCog",
            ephemeral=True,
            runner=lambda cog, ctx: cog.tts_command.callback(cog, ctx, action="channel", arg=arg_str),
        )

    @tts.command(
        name="bind",
        description=_T("Add a channel to proxy TTS list (Admin)", "將指定頻道加入 TTS 代說對象頻道（管理員／擁有者）"),
    )
    @app_commands.describe(target=_T("Target text channel (blank for current)", "目標文字頻道（留空為當前頻道）"))
    async def tts_bind(
        self,
        interaction: discord.Interaction,
        target: Optional[discord.TextChannel] = None,
    ) -> None:
        arg_str = f"<#{target.id}>" if target is not None else None
        await self._run_cog_command(
            interaction,
            "TtsCog",
            ephemeral=True,
            runner=lambda cog, ctx: cog.tts_command.callback(cog, ctx, action="bind", arg=arg_str),
        )

    @tts.command(
        name="unbind",
        description=_T(
            "Unbind one or all proxy TTS channels (Admin)",
            "解除指定或全部 TTS 代說對象頻道（管理員／擁有者）",
        ),
    )
    @app_commands.describe(
        target=_T("Channel to unbind (blank for current)", "要解除的目標文字頻道（留空為當前頻道）"),
        clear_all=_T(
            "Clear all bindings and use VC chat only",
            "是否直接清空全部綁定、恢復僅監聽語音內建文字區",
        ),
    )
    async def tts_unbind(
        self,
        interaction: discord.Interaction,
        target: Optional[discord.TextChannel] = None,
        clear_all: bool = False,
    ) -> None:
        arg_str = "all" if clear_all else (f"<#{target.id}>" if target is not None else None)
        await self._run_cog_command(
            interaction,
            "TtsCog",
            ephemeral=True,
            runner=lambda cog, ctx: cog.tts_command.callback(cog, ctx, action="unbind", arg=arg_str),
        )

    @tts.command(
        name="ignore",
        description=_T(
            "Ignore or unignore a channel for TTS (Admin)",
            "將頻道加入或移除 TTS 忽略清單（管理員／擁有者）",
        ),
    )
    @app_commands.describe(
        action=_T("Ignore action to perform", "選擇忽略操作"),
        target=_T("Target text channel (blank for current)", "目標文字頻道（留空為當前頻道）"),
    )
    @app_commands.choices(
        action=[
            app_commands.Choice(
                name=_T("Ignore — Mute TTS auto-reading in channel", "🔇 加入忽略 — 禁止在該頻道自動朗讀"),
                value="ignore",
            ),
            app_commands.Choice(
                name=_T("Unignore — Resume TTS reading in channel", "🔊 解除忽略 — 恢復該頻道的朗讀功能"),
                value="unignore",
            ),
        ]
    )
    async def tts_ignore(
        self,
        interaction: discord.Interaction,
        action: str = "ignore",
        target: Optional[discord.TextChannel] = None,
    ) -> None:
        arg_str = f"<#{target.id}>" if target is not None else None
        await self._run_cog_command(
            interaction,
            "TtsCog",
            ephemeral=True,
            runner=lambda cog, ctx: cog.tts_command.callback(cog, ctx, action=action, arg=arg_str),
        )

    @tts.command(
        name="toggle",
        description=_T(
            "Toggle AI reading, proxy, or VC-only (Admin)",
            "切換 AI 朗讀、真人代說或同語音房限制（管理員／擁有者）",
        ),
    )
    @app_commands.describe(
        target=_T("TTS feature to configure", "選擇要切換的語音功能"),
        state=_T("Desired state (toggle, on, or off)", "設定狀態（切換／開啟／關閉）"),
        ai_scope=_T("For AI target: which chat mode to apply", "僅限 AI 朗讀模式：套用的頻道範圍"),
    )
    @app_commands.choices(
        target=[
            app_commands.Choice(
                name=_T("AI Reading — Bot reads AI chat replies", "🤖 AI 朗讀 — 自動朗讀機器人的對話回覆"),
                value="ai",
            ),
            app_commands.Choice(
                name=_T("Proxy TTS — Bot reads users' typed chat", "💬 真人代說 — 自動朗讀群友輸入的文字"),
                value="proxy",
            ),
            app_commands.Choice(
                name=_T("VC-Only — Only read users in same VC", "🎧 同房限制 — 僅代說目前也在語音房內的人"),
                value="vconly",
            ),
        ],
        state=[
            app_commands.Choice(
                name=_T("Toggle — Flip current on/off state", "🔄 切換 — 反轉目前的開啟或關閉狀態"),
                value="toggle",
            ),
            app_commands.Choice(
                name=_T("On — Enable this TTS feature", "✅ 開啟 — 強制啟用此語音功能"),
                value="on",
            ),
            app_commands.Choice(
                name=_T("Off — Disable this TTS feature", "⛔ 關閉 — 強制停用此語音功能"),
                value="off",
            ),
        ],
        ai_scope=[
            app_commands.Choice(
                name=_T("All — Both Japanese & General modes", "🌐 全部頻道 — 同時套用至日語與一般對話"),
                value="all",
            ),
            app_commands.Choice(
                name=_T("Japanese — Only Japanese learning mode", "🌸 日語頻道 — 僅朗讀日語共學模式的回覆"),
                value="jp",
            ),
            app_commands.Choice(
                name=_T("General — Only general chat mode", "💬 一般頻道 — 僅朗讀日常群聊模式的回覆"),
                value="general",
            ),
        ],
    )
    async def tts_toggle(
        self,
        interaction: discord.Interaction,
        target: str,
        state: str = "toggle",
        ai_scope: str = "all",
    ) -> None:
        if target == "ai":
            parts: list[str] = []
            if ai_scope != "all":
                parts.append(ai_scope)
            if state != "toggle":
                parts.append(state)
            arg_str = " ".join(parts) or None
        else:
            arg_str = None if state == "toggle" else state
        await self._run_cog_command(
            interaction,
            "TtsCog",
            ephemeral=True,
            runner=lambda cog, ctx: cog.tts_command.callback(cog, ctx, action=target, arg=arg_str),
        )

    @tts.command(
        name="clear",
        description=_T("Clear the current voice playback queue (Admin)", "清空目前語音播放佇列（管理員／擁有者）"),
    )
    async def tts_clear(self, interaction: discord.Interaction) -> None:
        await self._run_cog_command(
            interaction,
            "TtsCog",
            ephemeral=True,
            runner=lambda cog, ctx: cog.tts_command.callback(cog, ctx, action="clear", arg=None),
        )

    @tts.command(
        name="owner",
        description=_T(
            "Manage voice engine preload & keepalive (Owner)",
            "語音服務進階控制：預載、卸載、重載聲線或常駐設定（擁有者專用）",
        ),
    )
    @app_commands.describe(
        action=_T("Engine maintenance action", "選擇語音引擎維護操作"),
        keepalive_value=_T(
            "For keepalive: on, off, or idle seconds",
            "僅常駐設定時有效：填 on / off / 閒置秒數（留空查狀態）",
        ),
    )
    @app_commands.choices(
        action=[
            app_commands.Choice(
                name=_T("Preload — Warm up TTS clone engine in VRAM", "⚡ 預載引擎 — 預先載入語音克隆模型至顯存"),
                value="preload",
            ),
            app_commands.Choice(
                name=_T("Unload — Free TTS clone VRAM immediately", "🧹 卸載釋放 — 立即釋放語音克隆模型顯存"),
                value="unload",
            ),
            app_commands.Choice(
                name=_T("Reload Voices — Refresh saved voice profiles", "🔄 重載聲線 — 重新讀取磁碟中的聲線設定"),
                value="reloadvoices",
            ),
            app_commands.Choice(
                name=_T("Keepalive — View or set idle auto-unload", "⏱️ 常駐設定 — 查詢或調整閒置自動卸載時間"),
                value="keepalive",
            ),
        ]
    )
    async def tts_owner(
        self,
        interaction: discord.Interaction,
        action: str,
        keepalive_value: str = "",
    ) -> None:
        await self._run_cog_command(
            interaction,
            "TtsCog",
            ephemeral=True,
            runner=lambda cog, ctx: cog.tts_command.callback(
                cog, ctx, action=action, arg=keepalive_value.strip() or None
            ),
        )

    # ------------------------------------------------------------------
    # 🎙️ /voice (11 subcommands)
    # ------------------------------------------------------------------
    async def _autocomplete_edge_voices(
        self,
        interaction: discord.Interaction,
        current: str,
    ) -> list[app_commands.Choice[str]]:
        if not self.settings.enable_voice_tts or self.bot.get_cog("TtsCog") is None:
            return []
        try:
            q = (current or "").strip().lower()
            choices: list[app_commands.Choice[str]] = []
            for meta in tts_engine.EDGE_VOICES.values():
                short_name = str(meta.get("short_name") or "")
                label = str(meta.get("label") or short_name)
                disp = f"{label} ({short_name})"[:100]
                if not q or q in disp.lower() or q in short_name.lower():
                    choices.append(app_commands.Choice(name=disp, value=short_name[:100]))
                if len(choices) >= 25:
                    break
            return choices
        except Exception:
            return []

    @voice.command(
        name="panel",
        description=_T("Open personal voice, rate & pitch menu", "開啟個人語音聲線、語速與音高互動選單"),
    )
    async def voice_panel(self, interaction: discord.Interaction) -> None:
        await self._run_cog_command(
            interaction,
            "TtsCog",
            ephemeral=True,
            runner=lambda cog, ctx: cog.voice_command.callback(cog, ctx, sub=None, arg=None),
        )

    @voice.command(
        name="set",
        description=_T("Set your personal TTS voice (autocompleted)", "切換個人專屬朗讀聲線（支援即時搜尋）"),
    )
    @app_commands.describe(voice_name=_T("Voice name, keyword, or clone ID", "聲線名稱、關鍵字或克隆 ID"))
    async def voice_set(self, interaction: discord.Interaction, voice_name: str) -> None:
        await self._run_cog_command(
            interaction,
            "TtsCog",
            ephemeral=True,
            runner=lambda cog, ctx: cog.voice_command.callback(cog, ctx, sub=voice_name, arg=None),
        )

    @voice_set.autocomplete("voice_name")
    async def voice_set_autocomplete(
        self,
        interaction: discord.Interaction,
        current: str,
    ) -> list[app_commands.Choice[str]]:
        return await self._autocomplete_edge_voices(interaction, current)

    @voice.command(
        name="rate",
        description=_T("Adjust your speaking speed (-50% to +50%)", "調整個人語速百分比（-50 到 +50）"),
    )
    @app_commands.describe(percent=_T("Speed percentage (e.g. -15 or 20)", "語速百分比（例如 -15 或 20）"))
    async def voice_rate(
        self,
        interaction: discord.Interaction,
        percent: app_commands.Range[int, -50, 50],
    ) -> None:
        await self._run_cog_command(
            interaction,
            "TtsCog",
            ephemeral=True,
            runner=lambda cog, ctx: cog.voice_command.callback(cog, ctx, sub="rate", arg=str(percent)),
        )

    @voice.command(
        name="pitch",
        description=_T("Adjust your voice pitch in Hz (-30 to +30)", "調整個人音高微調 Hz（-30 到 +30）"),
    )
    @app_commands.describe(hz=_T("Pitch offset in Hz (e.g. -10 or 15)", "音高調整 Hz（例如 -10 或 15）"))
    async def voice_pitch(
        self,
        interaction: discord.Interaction,
        hz: app_commands.Range[int, -30, 30],
    ) -> None:
        await self._run_cog_command(
            interaction,
            "TtsCog",
            ephemeral=True,
            runner=lambda cog, ctx: cog.voice_command.callback(cog, ctx, sub="pitch", arg=str(hz)),
        )

    @voice.command(
        name="mute",
        description=_T(
            "Toggle auto-reading of your own messages",
            "切換或開關「不要自動朗讀自己打的文字」",
        ),
    )
    @app_commands.describe(state=_T("Self-mute reading state", "選擇個人代說開關狀態"))
    @app_commands.choices(
        state=[
            app_commands.Choice(
                name=_T("Toggle — Flip personal auto-read state", "🔄 切換 — 反轉目前的個人靜音狀態"),
                value="toggle",
            ),
            app_commands.Choice(
                name=_T("Mute (Off) — Stop reading my messages", "🔇 關閉代說 — 不要自動朗讀我打的文字"),
                value="off",
            ),
            app_commands.Choice(
                name=_T("Unmute (On) — Resume reading my messages", "🔊 恢復代說 — 恢復自動朗讀我打的文字"),
                value="on",
            ),
        ]
    )
    async def voice_mute(
        self,
        interaction: discord.Interaction,
        state: str = "toggle",
    ) -> None:
        await self._run_cog_command(
            interaction,
            "TtsCog",
            ephemeral=True,
            runner=lambda cog, ctx: cog.voice_command.callback(cog, ctx, sub=state, arg=None),
        )

    @voice.command(
        name="reset",
        description=_T("Reset your voice, rate & pitch to defaults", "將個人聲線、語速與音高恢復為系統預設值"),
    )
    async def voice_reset(self, interaction: discord.Interaction) -> None:
        await self._run_cog_command(
            interaction,
            "TtsCog",
            ephemeral=True,
            runner=lambda cog, ctx: cog.voice_command.callback(cog, ctx, sub="reset", arg=None),
        )

    @voice.command(
        name="list",
        description=_T("List all built-in, public & personal voices", "列出所有可用內建與公開／個人聲線清單"),
    )
    async def voice_list(self, interaction: discord.Interaction) -> None:
        await self._run_cog_command(
            interaction,
            "TtsCog",
            ephemeral=True,
            runner=lambda cog, ctx: cog.voice_command.callback(cog, ctx, sub="list", arg=None),
        )

    @voice.command(
        name="bot",
        description=_T(
            "Configure bot's own AI voice (general / jp)",
            "設定機器人自己說話的聲線（一般對話／jp 日語共學）",
        ),
    )
    @app_commands.describe(
        mode=_T("Which bot chat voice to configure", "選擇要設定的機器人對話模式"),
        action=_T("Bot voice action", "選擇機器人聲線操作"),
        value=_T(
            "Voice name or value for set/rate/pitch",
            "執行換聲線／語速／音高時填寫數值或聲線名",
        ),
    )
    @app_commands.choices(
        mode=[
            app_commands.Choice(
                name=_T("General — Daily chat & TRPG voice", "💬 一般對話 — 群聊與跑團使用的聲線"),
                value="general",
            ),
            app_commands.Choice(
                name=_T("Japanese — Bilingual JP learning voice", "🌸 日語共學 — 日語教學頻道專用聲線"),
                value="jp",
            ),
        ],
        action=[
            app_commands.Choice(
                name=_T("Panel — Open interactive bot voice UI", "🎛️ 互動面板 — 開啟機器人聲線設定選單"),
                value="panel",
            ),
            app_commands.Choice(
                name=_T("List — Show available bot voices", "📋 聲線清單 — 查看可用內建與克隆聲線"),
                value="list",
            ),
            app_commands.Choice(
                name=_T("Reset — Restore default bot voice", "🔄 恢復預設 — 重置機器人聲線與語速音高"),
                value="reset",
            ),
            app_commands.Choice(
                name=_T("Set Voice — Assign voice by name or ID", "🎙️ 指定聲線 — 搭配 value 填入聲線名稱"),
                value="set",
            ),
            app_commands.Choice(
                name=_T("Set Rate — Adjust speed (-50 to +50)", "⏩ 調整語速 — 搭配 value 填入百分比"),
                value="rate",
            ),
            app_commands.Choice(
                name=_T("Set Pitch — Adjust pitch (-30 to +30)", "🎵 調整音高 — 搭配 value 填入 Hz 數值"),
                value="pitch",
            ),
        ],
    )
    async def voice_bot(
        self,
        interaction: discord.Interaction,
        mode: str = "general",
        action: str = "panel",
        value: str = "",
    ) -> None:
        tokens: list[str] = ["jp"] if mode == "jp" else []
        clean_val = value.strip()
        if action == "set":
            tokens.append(clean_val if clean_val else "list")
        elif action in ("list", "reset", "rate", "pitch"):
            tokens.append(action)
            if clean_val:
                tokens.append(clean_val)
        arg_str = " ".join(tokens) if tokens else None
        await self._run_cog_command(
            interaction,
            "TtsCog",
            ephemeral=True,
            runner=lambda cog, ctx: cog.botvoice_command.callback(cog, ctx, arg=arg_str),
        )

    @voice.command(
        name="clone_guide",
        description=_T("View voice cloning status, rules & guide", "查看專屬語音克隆狀態、規則與操作教學"),
    )
    async def voice_clone_guide(self, interaction: discord.Interaction) -> None:
        await self._run_cog_command(
            interaction,
            "TtsCog",
            ephemeral=False,
            runner=lambda cog, ctx: cog.voiceclone_command.callback(cog, ctx, _arg=None),
        )

    @voice.command(
        name="clone_submit",
        description=_T(
            "Upload 3-15s voice clip & text to clone",
            "上傳 3～15 秒人聲音檔與逐字稿申請／建立語音克隆",
        ),
    )
    @app_commands.describe(
        audio=_T(
            "3-15s clear voice clip (.wav/.mp3, <= 5MB)",
            "3～15 秒清晰人聲音檔（.wav/.mp3/.m4a/.ogg/.flac，≤ 5MB）",
        ),
        transcript=_T("Exact spoken words in clip (5-120 chars)", "音檔實際唸出的逐字稿內容（5～120 字）"),
        name=_T("Custom voice profile name (optional)", "自訂聲線名稱（選填）"),
        slot=_T("Slot number 1..5 (optional)", "槽位編號 1 或 2（選填）"),
        request_public=_T(
            "Also request sharing as server public voice",
            "是否同時申請開放為全服公開聲線",
        ),
    )
    async def voice_clone_submit(
        self,
        interaction: discord.Interaction,
        audio: discord.Attachment,
        transcript: str,
        name: str = "",
        slot: Optional[app_commands.Range[int, 1, 5]] = None,
        request_public: bool = False,
    ) -> None:
        parts: list[str] = []
        if request_public:
            parts.append("public")
        if slot is not None:
            parts.append(str(slot))
        clean_name = name.strip()
        clean_text = transcript.strip()
        parts.append(f"{clean_name} | {clean_text}" if clean_name else clean_text)
        arg_str = " ".join(parts)
        await self._run_cog_command(
            interaction,
            "TtsCog",
            ephemeral=True,
            attachments=[audio],
            runner=lambda cog, ctx: cog.voiceclone_command.callback(cog, ctx, _arg=arg_str),
        )

    @voice.command(
        name="clone_manage",
        description=_T(
            "Manage your voice clone slots or admin review",
            "管理個人語音克隆槽位或擁有者審核／封鎖操作",
        ),
    )
    @app_commands.describe(
        action=_T("Voice clone management action", "選擇語音克隆管理操作"),
        target=_T(
            "Slot, request ID, or user (if required)",
            "槽位編號、申請 ID 或目標使用者（依操作需求選填）",
        ),
    )
    @app_commands.choices(
        action=[
            app_commands.Choice(
                name=_T("List — View your voice clone slots", "📋 我的槽位 — 查看目前個人克隆聲線"),
                value="list",
            ),
            app_commands.Choice(
                name=_T("Public — List approved server public voices", "🌐 公開聲線 — 查看全服已開放的克隆聲線"),
                value="public",
            ),
            app_commands.Choice(
                name=_T("Delete — Remove one of your clone slots", "🗑️ 刪除槽位 — 刪除自己指定的克隆聲線"),
                value="delete",
            ),
            app_commands.Choice(
                name=_T("Cancel — Withdraw pending public request", "↩️ 撤回申請 — 取消等待審核的公開聲線"),
                value="cancel",
            ),
            app_commands.Choice(
                name=_T("Pending (Owner) — View clone review queue", "📬 待審清單（擁有者）— 查看公開聲線申請"),
                value="pending",
            ),
            app_commands.Choice(
                name=_T("Approve (Owner) — Publish pending voice", "✅ 核准公開（擁有者）— 通過並開放聲線"),
                value="approve",
            ),
            app_commands.Choice(
                name=_T("Reject (Owner) — Decline pending request", "❌ 退回申請（擁有者）— 拒絕公開聲線申請"),
                value="reject",
            ),
            app_commands.Choice(
                name=_T("Revoke (Owner) — Unpublish a public voice", "🔒 撤銷公開（擁有者）— 下架已公開聲線"),
                value="revoke",
            ),
            app_commands.Choice(
                name=_T("Ban (Owner) — Block user from cloning", "🚫 封鎖克隆（擁有者）— 禁止指定成員克隆"),
                value="ban",
            ),
            app_commands.Choice(
                name=_T("Unban (Owner) — Restore user clone access", "🔓 解除封鎖（擁有者）— 恢復成員克隆權限"),
                value="unban",
            ),
            app_commands.Choice(
                name=_T("Enable (Owner) — Turn voice cloning on", "🟢 啟用功能（擁有者）— 開啟全服語音克隆"),
                value="on",
            ),
            app_commands.Choice(
                name=_T("Disable (Owner) — Turn voice cloning off", "🔴 停用功能（擁有者）— 暫時關閉語音克隆"),
                value="off",
            ),
        ]
    )
    async def voice_clone_manage(
        self,
        interaction: discord.Interaction,
        action: str,
        target: str = "",
    ) -> None:
        arg_str = f"{action} {target}".strip()
        await self._run_cog_command(
            interaction,
            "TtsCog",
            ephemeral=True,
            runner=lambda cog, ctx: cog.voiceclone_command.callback(cog, ctx, _arg=arg_str),
        )
