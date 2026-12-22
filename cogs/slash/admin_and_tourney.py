"""Admin, tournament, ranking, channel binding, and blacklist Slash Command groups."""

import asyncio
import shlex
from typing import Optional

import discord
from discord import app_commands

from cogs.slash.i18n import _T
from core.config import FLASH_LITE_PRESET_MODELS, is_bot_owner
from core.llm_profiles import load_all_profiles
from engines import tournament_engine


class SlashAdminTourneyMixin:
    """Slash commands for /tourney, /rank, /channel, /blacklist, and /admin."""

    # 保持頂層 `/` 選單對機器人擁有者、活動管理員與一般成員皆可見，權限仍由後端嚴格檢查；
    # 避免 Discord `default_member_permissions=32` 在無伺服器管理權限時把整個 `/tourney` 等指令隱藏。
    tourney = app_commands.Group(
        name="tourney",
        description=_T(
            "Community tournament control panel (4-player)",
            "🏆 社群比賽控制台（4人固定隊伍・狀態／開賽／審核／結算）",
        ),
    )
    channel = app_commands.Group(
        name="channel",
        description=_T(
            "Per-channel mode bindings and feature toggles",
            "📺 多頻道綁定與單頻道功能開關",
        ),
    )
    blacklist = app_commands.Group(
        name="blacklist",
        description=_T("Manage bot access blacklist", "🚫 機器人黑名單管理"),
    )
    admin = app_commands.Group(
        name="admin",
        description=_T("Admin & owner system management commands", "⚙️ 管理員與擁有者系統指令"),
    )

    # ------------------------------------------------------------------
    # 🏆 /tourney
    # ------------------------------------------------------------------
    @tourney.command(
        name="start",
        description=_T(
            "Start a new tournament and bind submission channel",
            "建立新比賽並綁定投稿頻道（預設 40 萬基線、固定 4 人隊伍）",
        ),
    )
    @app_commands.describe(
        channel=_T("Text channel for score submissions", "接收參賽投稿的文字頻道"),
        baseline=_T("Qualifying baseline score (default 400000)", "達標基線分數（預設 400000）"),
        name=_T("Tournament display name", "比賽名稱"),
    )
    async def tourney_start(
        self,
        interaction: discord.Interaction,
        channel: discord.TextChannel,
        baseline: app_commands.Range[int, 1000, 10000000] = 400000,
        name: str = "進擊的殭屍 EP2 社群衝分賽",
    ) -> None:
        await self._run_cog_command(
            interaction,
            "TournamentCog",
            ephemeral=False,
            runner=lambda cog, ctx: cog.tourney_command.callback(
                cog, ctx, action="start", arg=f"<#{channel.id}> {baseline} {name}".strip()
            ),
        )

    @tourney.command(
        name="status",
        description=_T("View active or latest tournament status", "查看目前進行中或最近一場比賽狀態"),
    )
    async def tourney_status(self, interaction: discord.Interaction) -> None:
        await self._run_cog_command(
            interaction,
            "TournamentCog",
            ephemeral=True,
            runner=lambda cog, ctx: cog.tourney_command.callback(cog, ctx, action="status", arg=None),
        )

    @tourney.command(
        name="pending",
        description=_T("List tournament submissions awaiting review", "列出目前待審核的比賽投稿清單"),
    )
    async def tourney_pending(self, interaction: discord.Interaction) -> None:
        await self._run_cog_command(
            interaction,
            "TournamentCog",
            ephemeral=True,
            runner=lambda cog, ctx: cog.tourney_command.callback(cog, ctx, action="pending", arg=None),
        )

    @tourney.command(
        name="scan",
        description=_T("Rescan a submission by message link or ID", "補掃描指定投稿訊息（貼上訊息連結或訊息 ID）"),
    )
    @app_commands.describe(message_ref=_T("Message URL or numeric message ID", "投稿訊息連結或純數字訊息 ID"))
    async def tourney_scan(self, interaction: discord.Interaction, message_ref: str) -> None:
        await self._run_cog_command(
            interaction,
            "TournamentCog",
            ephemeral=True,
            runner=lambda cog, ctx: cog.tourney_command.callback(cog, ctx, action="scan", arg=message_ref),
        )

    @tourney.command(
        name="manual",
        description=_T("Manually log a 4-player team's approved score", "手動補登一組 4 人固定隊伍的核准成績"),
    )
    @app_commands.describe(
        score=_T("Verified official score", "正式採計分數"),
        member1=_T("Team member 1", "隊伍成員 1"),
        member2=_T("Team member 2", "隊伍成員 2"),
        member3=_T("Team member 3", "隊伍成員 3"),
        member4=_T("Team member 4", "隊伍成員 4"),
    )
    async def tourney_manual(
        self,
        interaction: discord.Interaction,
        score: app_commands.Range[int, 0, 10000000],
        member1: discord.User,
        member2: discord.User,
        member3: discord.User,
        member4: discord.User,
    ) -> None:
        members = [member1, member2, member3, member4]
        arg_str = f"{score} " + " ".join(f"<@{u.id}>" for u in members)
        await self._run_cog_command(
            interaction,
            "TournamentCog",
            ephemeral=True,
            mentions=members,
            runner=lambda cog, ctx: cog.tourney_command.callback(
                cog, ctx, action="manual", arg=arg_str
            ),
        )

    @tourney.command(
        name="rename",
        description=_T("Set or clear a team's optional display name", "設定或清除隊伍的可選顯示名稱"),
    )
    @app_commands.describe(
        team_id=_T("Team ID (e.g. 1)", "隊伍編號（例如 1）"),
        team_name=_T("New team name (blank to clear)", "新隊名（留空代表清除隊名）"),
    )
    async def tourney_rename(
        self,
        interaction: discord.Interaction,
        team_id: app_commands.Range[int, 1, 1000000],
        team_name: str = "",
    ) -> None:
        arg_str = f"{team_id} {team_name}".strip()
        await self._run_cog_command(
            interaction,
            "TournamentCog",
            ephemeral=True,
            runner=lambda cog, ctx: cog.tourney_command.callback(
                cog, ctx, action="rename", arg=arg_str
            ),
        )

    @tourney.command(
        name="revoke",
        description=_T("Revoke an approved submission and recalculate", "撤銷單筆已核准投稿並重算排行榜"),
    )
    @app_commands.describe(submission_id=_T("Submission ID (number after #)", "投稿編號（#後方的數字）"))
    async def tourney_revoke(
        self,
        interaction: discord.Interaction,
        submission_id: app_commands.Range[int, 1, 1000000],
    ) -> None:
        await self._run_cog_command(
            interaction,
            "TournamentCog",
            ephemeral=True,
            runner=lambda cog, ctx: cog.tourney_command.callback(
                cog, ctx, action="revoke", arg=str(submission_id)
            ),
        )

    @tourney.command(
        name="dq",
        description=_T("Disqualify a team and unlock its members", "取消指定隊伍參賽資格並解除成員鎖定"),
    )
    @app_commands.describe(
        team_id=_T("Team ID", "隊伍編號"),
        reason=_T("Disqualification reason (optional)", "取消資格原因（選填）"),
    )
    async def tourney_dq(
        self,
        interaction: discord.Interaction,
        team_id: app_commands.Range[int, 1, 1000000],
        reason: str = "",
    ) -> None:
        arg_str = f"{team_id} {reason}".strip()
        await self._run_cog_command(
            interaction,
            "TournamentCog",
            ephemeral=True,
            runner=lambda cog, ctx: cog.tourney_command.callback(cog, ctx, action="dq", arg=arg_str),
        )

    async def _autocomplete_tourney_teams(
        self,
        interaction: discord.Interaction,
        current: str,
    ) -> list[app_commands.Choice[int]]:
        if not await self._has_admin_or_owner_user(getattr(interaction, "user", None)):
            return []
        try:
            guild_id = int(getattr(interaction, "guild_id", 0) or 0)
            tourney = await asyncio.to_thread(
                tournament_engine.get_active_tournament_for_guild,
                guild_id,
            )
            if not tourney:
                return []
            ranked = await asyncio.to_thread(tournament_engine.get_leaderboard, int(tourney["id"]))
            q = (current or "").strip().lower()
            choices: list[app_commands.Choice[int]] = []
            for t in ranked:
                tid = int(t["id"])
                tname = str(t.get("team_name") or "").strip()
                members = "、".join(t.get("member_names") or [])
                display_team = f"【{tname}】" if tname else members
                label = f"#{tid}｜{int(t['best_score']):,}分｜{display_team}"[:100]
                if not q or q in label.lower() or q == str(tid):
                    choices.append(app_commands.Choice(name=label, value=tid))
                if len(choices) >= 25:
                    break
            return choices
        except Exception:
            return []

    @tourney_rename.autocomplete("team_id")
    @tourney_dq.autocomplete("team_id")
    async def tourney_team_id_autocomplete(
        self,
        interaction: discord.Interaction,
        current: str,
    ) -> list[app_commands.Choice[int]]:
        return await self._autocomplete_tourney_teams(interaction, current)

    @tourney_revoke.autocomplete("submission_id")
    async def tourney_submission_id_autocomplete(
        self,
        interaction: discord.Interaction,
        current: str,
    ) -> list[app_commands.Choice[int]]:
        if not await self._has_admin_or_owner_user(getattr(interaction, "user", None)):
            return []
        try:
            guild_id = int(getattr(interaction, "guild_id", 0) or 0)
            tourney = await asyncio.to_thread(
                tournament_engine.get_active_tournament_for_guild,
                guild_id,
            )
            if not tourney:
                return []
            approved = await asyncio.to_thread(
                tournament_engine.list_approved_submissions,
                int(tourney["id"]),
                25,
            )
            q = (current or "").strip().lower()
            choices: list[app_commands.Choice[int]] = []
            for s in approved:
                sid = int(s["id"])
                members = "、".join(s.get("member_names") or [])
                label = f"投稿 #{sid}｜{int(s['final_score']):,}分｜{members}"[:100]
                if not q or q in label.lower() or q == str(sid):
                    choices.append(app_commands.Choice(name=label, value=sid))
                if len(choices) >= 25:
                    break
            return choices
        except Exception:
            return []

    @tourney.command(
        name="awards",
        description=_T(
            "Export winner & qualified teams (.md / .csv)",
            "輸出頒獎名單（冠軍 + 所有達標隊伍 .md / .csv 附件）",
        ),
    )
    async def tourney_awards(self, interaction: discord.Interaction) -> None:
        await self._run_cog_command(
            interaction,
            "TournamentCog",
            ephemeral=False,
            runner=lambda cog, ctx: cog.tourney_command.callback(cog, ctx, action="awards", arg=None),
        )

    @tourney.command(
        name="close",
        description=_T(
            "Close tournament & generate final awards",
            "正式封榜結算並產出最終頒獎名單（停止自動收件）",
        ),
    )
    async def tourney_close(self, interaction: discord.Interaction) -> None:
        await self._run_cog_command(
            interaction,
            "TournamentCog",
            ephemeral=False,
            runner=lambda cog, ctx: cog.tourney_command.callback(cog, ctx, action="close", arg=None),
        )

    # ------------------------------------------------------------------
    # 🏆 /rank
    # ------------------------------------------------------------------
    @app_commands.command(
        name="rank",
        description=_T("View tournament leaderboard or your team rank", "🏆 查看目前比賽排行榜或自己的隊伍成績"),
    )
    @app_commands.describe(
        me=_T(
            "Show only your own team rank & baseline gap",
            "是否只查看自己所屬隊伍名次與基線差距",
        ),
        page=_T("Leaderboard page number (default 1)", "排行榜頁碼（預設第 1 頁）"),
        private=_T(
            "Show only to you (always private for me=True)",
            "是否僅自己可見（查自己隊伍時一律私密）",
        ),
    )
    async def rank_slash(
        self,
        interaction: discord.Interaction,
        me: bool = False,
        page: app_commands.Range[int, 1, 50] = 1,
        private: bool = False,
    ) -> None:
        arg_str = "me" if me else (str(page) if page > 1 else None)
        await self._run_cog_command(
            interaction,
            "TournamentCog",
            ephemeral=bool(me or private),
            runner=lambda cog, ctx: cog.rank_command.callback(cog, ctx, arg=arg_str),
        )

    # ------------------------------------------------------------------
    # 📺 /channel
    # ------------------------------------------------------------------
    @channel.command(name="inspect", description=_T("Inspect effective channel settings", "查看頻道實際功能與回覆位置"))
    @app_commands.describe(target=_T("Target channel", "目標文字頻道"))
    async def channel_inspect(self, interaction: discord.Interaction, target: Optional[discord.TextChannel] = None):
        await self._run_cog_command(
            interaction, "AssistantCog", ephemeral=True,
            runner=lambda cog, ctx: cog._handle_channel_command(
                ctx, action="inspect", arg=f"<#{target.id}>" if target else None
            ),
        )

    @channel.command(
        name="list",
        description=_T("List all channel bindings and feature toggles", "查看所有頻道綁定與單頻道功能開關"),
    )
    async def channel_list(self, interaction: discord.Interaction) -> None:
        await self._run_cog_command(
            interaction,
            "AssistantCog",
            ephemeral=True,
            runner=lambda cog, ctx: cog._handle_channel_command(ctx, action="list", arg=None),
        )

    @channel.command(
        name="bind",
        description=_T("Bind a channel to an interaction mode", "將頻道綁定至指定互動模式"),
    )
    @app_commands.describe(
        target=_T("Text channel to bind", "要綁定的文字頻道"),
        mode=_T("Channel interaction mode", "選擇頻道互動模式"),
    )
    @app_commands.choices(
        mode=[
            app_commands.Choice(
                name=_T("General — Standard chat, wiki, games & TRPG", "💬 一般對話 — 日常群聊、知識庫與桌遊跑團"),
                value="general",
            ),
            app_commands.Choice(
                name=_T("Japanese — Bilingual JP learning & audio", "🌸 日語共學 — 雙語學習與日語朗讀模式"),
                value="japanese",
            ),
            app_commands.Choice(
                name=_T("TRPG — Dedicated tabletop RPG adventure", "🗡️ TRPG 跑團 — 專注劇本冒險與骰子檢定"),
                value="rpg",
            ),
            app_commands.Choice(
                name=_T("Disabled — Ignore chat and commands here", "⛔ 停用頻道 — 讓機器人完全忽略此頻道"),
                value="disabled",
            ),
        ]
    )
    async def channel_bind(
        self,
        interaction: discord.Interaction,
        target: discord.TextChannel,
        mode: str = "general",
    ) -> None:
        await self._run_cog_command(
            interaction,
            "AssistantCog",
            ephemeral=True,
            runner=lambda cog, ctx: cog._handle_channel_command(
                ctx, action="bind", arg=f"<#{target.id}> {mode}"
            ),
        )

    @channel.command(
        name="unbind",
        description=_T(
            "Remove custom binding and restore default rules",
            "解除指定頻道的自訂綁定，回復預設規則",
        ),
    )
    @app_commands.describe(target=_T("Text channel to unbind", "要解除綁定的文字頻道"))
    async def channel_unbind(
        self,
        interaction: discord.Interaction,
        target: discord.TextChannel,
    ) -> None:
        await self._run_cog_command(
            interaction,
            "AssistantCog",
            ephemeral=True,
            runner=lambda cog, ctx: cog._handle_channel_command(
                ctx, action="unbind", arg=f"<#{target.id}>"
            ),
        )

    @channel.command(
        name="flag",
        description=_T("Toggle a specific feature flag for a channel", "切換單頻道的特定功能開關"),
    )
    @app_commands.describe(
        flag_name=_T("Channel feature flag to configure", "選擇要設定的功能開關項目"),
        state=_T("Flag state (on, off, or default)", "選擇設定狀態（開啟／關閉／回復預設）"),
        target=_T("Target text channel (blank for current)", "目標文字頻道（留空為當前頻道）"),
    )
    @app_commands.choices(
        flag_name=[
            app_commands.Choice(
                name=_T("Wiki — Auto knowledge lookup & /wiki", "📚 知識庫 — 自動檢索攻略與 /wiki 指令"),
                value="wiki",
            ),
            app_commands.Choice(
                name=_T("Memory — Long-term memory read & write", "🧠 長期記憶 — 讀取與寫入對話長期記憶"),
                value="memory",
            ),
            app_commands.Choice(
                name=_T("Tools — AI function calling (todo/remind)", "🛠️ 助理工具 — 允許 AI 呼叫待辦與提醒"),
                value="tools",
            ),
            app_commands.Choice(
                name=_T("Games — Board games & 1-in-8B life sim", "🎮 桌遊模擬 — 棋盤對戰與 80 億分之 1"),
                value="games",
            ),
            app_commands.Choice(
                name=_T("Flashcards — JP flashcards, quiz & shadow", "🌸 單字卡 — 日語抽卡、搶答與跟讀測驗"),
                value="card",
            ),
            app_commands.Choice(
                name=_T("Voice & TTS — Voice channel reading & proxy", "🔊 語音朗讀 — 語音頻道自動朗讀與代說"),
                value="voice",
            ),
            app_commands.Choice(
                name=_T("Auto-Reply — Reply without @mention", "💬 自動回覆 — 免 @提及直接參與頻道聊天"),
                value="autoreply",
            ),
        ],
        state=[
            app_commands.Choice(
                name=_T("On — Force enable in this channel", "✅ 開啟 — 在此頻道強制啟用"),
                value="on",
            ),
            app_commands.Choice(
                name=_T("Off — Force disable in this channel", "⛔ 關閉 — 在此頻道強制停用"),
                value="off",
            ),
            app_commands.Choice(
                name=_T("Default — Follow global bot settings", "🔄 預設 — 跟隨機器人全域設定"),
                value="default",
            ),
        ],
    )
    async def channel_flag(
        self,
        interaction: discord.Interaction,
        flag_name: str,
        state: str,
        target: Optional[discord.TextChannel] = None,
    ) -> None:
        arg_str = f"{flag_name} {state}" + (f" <#{target.id}>" if target is not None else "")
        await self._run_cog_command(
            interaction,
            "AssistantCog",
            ephemeral=True,
            runner=lambda cog, ctx: cog._handle_channel_command(ctx, action="flag", arg=arg_str),
        )

    @channel.command(
        name="style",
        description=_T(
            "Set or clear a channel's custom persona note",
            "設定或清除指定頻道的專屬互動風格備註",
        ),
    )
    @app_commands.describe(
        target=_T("Target text channel", "目標文字頻道"),
        note=_T("Style note (leave blank to clear)", "風格備註（留空即清除）"),
    )
    async def channel_style(
        self,
        interaction: discord.Interaction,
        target: discord.TextChannel,
        note: str = "",
    ) -> None:
        arg_str = f"<#{target.id}> {note}".strip()
        await self._run_cog_command(
            interaction,
            "AssistantCog",
            ephemeral=True,
            runner=lambda cog, ctx: cog._handle_channel_command(ctx, action="style", arg=arg_str),
        )

    # ------------------------------------------------------------------
    # 🚫 /blacklist
    # ------------------------------------------------------------------
    @blacklist.command(
        name="list",
        description=_T(
            "View server (and owner global) bot blacklist",
            "查看本伺服器（及擁有者全服）機器人黑名單",
        ),
    )
    async def blacklist_list(self, interaction: discord.Interaction) -> None:
        await self._run_cog_command(
            interaction,
            "AssistantCog",
            ephemeral=True,
            runner=lambda cog, ctx: cog._handle_blacklist_command(ctx, action="list", arg=None),
        )

    @blacklist.command(
        name="add",
        description=_T(
            "Add a user to the bot access blacklist",
            "將成員加入機器人黑名單（封鎖指令、聊天與按鈕互動）",
        ),
    )
    @app_commands.describe(
        user=_T("Target user", "目標成員"),
        reason=_T("Block reason (optional)", "封鎖原因（選填）"),
        global_scope=_T("Apply globally across servers (Owner only)", "是否設為全服黑名單（僅擁有者可用）"),
    )
    async def blacklist_add(
        self,
        interaction: discord.Interaction,
        user: discord.User,
        reason: str = "",
        global_scope: bool = False,
    ) -> None:
        prefix = "global " if global_scope else ""
        arg_str = f"{prefix}<@{user.id}> {reason}".strip()
        await self._run_cog_command(
            interaction,
            "AssistantCog",
            ephemeral=True,
            mentions=[user],
            runner=lambda cog, ctx: cog._handle_blacklist_command(ctx, action="add", arg=arg_str),
        )

    @blacklist.command(
        name="remove",
        description=_T("Remove a user from the bot blacklist", "將成員從機器人黑名單移除"),
    )
    @app_commands.describe(
        user=_T("Target user", "目標成員"),
        global_scope=_T("Remove from global blacklist (Owner only)", "是否解除全服黑名單（僅擁有者可用）"),
    )
    async def blacklist_remove(
        self,
        interaction: discord.Interaction,
        user: discord.User,
        global_scope: bool = False,
    ) -> None:
        prefix = "global " if global_scope else ""
        arg_str = f"{prefix}<@{user.id}>".strip()
        await self._run_cog_command(
            interaction,
            "AssistantCog",
            ephemeral=True,
            mentions=[user],
            runner=lambda cog, ctx: cog._handle_blacklist_command(
                ctx, action="remove", arg=arg_str
            ),
        )

    # ------------------------------------------------------------------
    # ⚙️ /admin
    # ------------------------------------------------------------------
    @admin.command(name="background", description=_T("Pause or resume background inference", "暫停或恢復本實例背景推論"))
    @app_commands.describe(paused=_T("True to pause, false to resume, omit for status", "開啟暫停、關閉恢復、留空查詢"))
    async def admin_background(self, interaction: discord.Interaction, paused: Optional[bool] = None):
        from core.video_qos import video_queue
        if not await is_bot_owner(self.bot, self.settings, interaction.user):
            await interaction.response.send_message("🔒 僅限機器人擁有者。", ephemeral=True)
            return
        queue = video_queue()
        if paused is not None:
            queue.set_paused(paused)
        state = "已暫停" if queue.paused else "已開啟"
        await interaction.response.send_message(
            f"本實例影片與教材背景推論{state}。已送出的請求可能仍會完成。重啟後恢復預設。",
            ephemeral=True,
        )

    @admin.command(
        name="setup",
        description=_T(
            "Open setup wizard or run health check (Owner)",
            "開啟系統設定面板或執行環境健康檢查（擁有者專用）",
        ),
    )
    @app_commands.describe(check=_T("Run environment & AI connectivity check", "是否直接執行環境與 AI 連線健檢"))
    async def admin_setup(
        self,
        interaction: discord.Interaction,
        check: bool = False,
    ) -> None:
        await self._run_cog_command(
            interaction,
            "SetupCog",
            ephemeral=True,
            runner=lambda cog, ctx: cog.setup_command.callback(
                cog, ctx, action="check" if check else None
            ),
        )

    @admin.command(
        name="reload",
        description=_T(
            "Hot-reload config and wiki entries (Admin)",
            "免重啟重新載入設定與知識庫（管理員／擁有者）",
        ),
    )
    async def admin_reload(self, interaction: discord.Interaction) -> None:
        await self._run_cog_command(
            interaction,
            "AssistantCog",
            ephemeral=True,
            runner=lambda cog, ctx: cog.reload_command.callback(cog, ctx),
        )

    @admin.command(
        name="reset",
        description=_T(
            "Archive channel chat context (or undo)",
            "封存當前頻道對話上下文（或勾選 undo 復原）",
        ),
    )
    @app_commands.describe(undo=_T("Undo the latest reset and restore context", "是否撤銷最近一次重設、恢復上下文"))
    async def admin_reset(
        self,
        interaction: discord.Interaction,
        undo: bool = False,
    ) -> None:
        await self._run_cog_command(
            interaction,
            "AssistantCog",
            ephemeral=False,
            runner=lambda cog, ctx: cog.reset_context.callback(
                cog, ctx, action="undo" if undo else None
            ),
        )

    @admin.command(
        name="context",
        description=_T(
            "Inspect channel context window & summary",
            "查看當前頻道對話視窗與滾動摘要狀態",
        ),
    )
    @app_commands.describe(clear=_T("Clear older rolling conversation summary", "是否清除較早對話摘要"))
    async def admin_context(
        self,
        interaction: discord.Interaction,
        clear: bool = False,
    ) -> None:
        await self._run_cog_command(
            interaction,
            "AssistantCog",
            ephemeral=True,
            runner=lambda cog, ctx: cog.context_command.callback(
                cog, ctx, action="clear" if clear else None
            ),
        )

    @admin.command(
        name="models",
        description=_T(
            "View model rotation, cooldown & status (Owner)",
            "檢視目前模型輪替順序、冷卻時間與運行狀態（擁有者專用）",
        ),
    )
    async def admin_models(self, interaction: discord.Interaction) -> None:
        await self._run_cog_command(
            interaction,
            "AssistantCog",
            ephemeral=True,
            runner=lambda cog, ctx: cog._handle_models_command(ctx),
        )

    @admin.command(
        name="model_use",
        description=_T(
            "Hot-switch primary AI model/profile (Owner)",
            "免重啟熱切換首選 AI 模型或設定檔（擁有者專用）",
        ),
    )
    @app_commands.describe(model=_T("Target model or Profile ID (autocompleted)", "目標模型或 Profile ID（支援自動補全）"))
    async def admin_model_use(
        self,
        interaction: discord.Interaction,
        model: str,
    ) -> None:
        await self._run_cog_command(
            interaction,
            "AssistantCog",
            ephemeral=True,
            runner=lambda cog, ctx: cog._handle_models_command(ctx, action="use", arg=model),
        )

    @admin_model_use.autocomplete("model")
    async def admin_model_use_autocomplete(
        self,
        interaction: discord.Interaction,
        current: str,
    ) -> list[app_commands.Choice[str]]:
        if not await is_bot_owner(self.bot, self.settings, getattr(interaction, "user", None)):
            return []
        try:
            q = (current or "").strip().lower()
            profiles = load_all_profiles(self.settings)
            seen: set[str] = set()
            candidates: list[tuple[str, str]] = []

            for pid, prof in profiles.items():
                if pid in seen:
                    continue
                seen.add(pid)
                label = f"{pid} [{prof.backend}: {prof.model}]"[:100]
                candidates.append((label, pid))

            for m in list(self.settings.models_to_try) + list(FLASH_LITE_PRESET_MODELS):
                if m not in seen:
                    seen.add(m)
                    candidates.append((f"{m} [gemini]"[:100], m))

            choices: list[app_commands.Choice[str]] = []
            for label, val in candidates:
                if not q or q in label.lower() or q in val.lower():
                    choices.append(app_commands.Choice(name=label[:100], value=val[:100]))
                if len(choices) >= 25:
                    break
            return choices
        except Exception:
            return []

    @admin.command(
        name="model_profile",
        description=_T("Manage per-model parameter profiles (Owner)", "管理每模型專屬參數設定檔（擁有者專用）"),
    )
    @app_commands.describe(
        action=_T("Profile management action", "選擇設定檔管理操作"),
        profile_id=_T("Profile ID (e.g. qwen4-35b)", "設定檔 ID（例如 qwen4-35b）"),
        model=_T("Backend API model identifier", "實際送往後端 API 的模型名稱"),
        base_url=_T(
            "OpenAI-compatible endpoint URL",
            "OpenAI 相容端點 URL（例如 http://127.0.0.1:8080/v1）",
        ),
        api_key_env=_T(
            "Env var holding API key (e.g. OPENAI_API_KEY)",
            "存放金鑰的環境變數名稱（例如 OPENAI_API_KEY）",
        ),
        temperature=_T("Sampling temperature (0.0 ~ 2.0)", "取樣溫度 (0.0 ~ 2.0)"),
        top_p=_T("Nucleus sampling top_p (0.0 ~ 1.0)", "核取樣 top_p (0.0 ~ 1.0)"),
        max_tokens=_T("Max output tokens per reply (1 ~ 200000)", "單次回覆最大 Token 數 (1 ~ 200000)"),
        reasoning_effort=_T("Reasoning effort level", "思考推論強度"),
        strip_think_tags=_T("Auto-strip <think>...</think> tags", "是否自動濾除 <think>...</think> 推論標籤"),
        extra_params=_T(
            "Extra key=value params (e.g. timeout=60)",
            "其他 key=value 參數（例如 presence_penalty=0.1 timeout=60）",
        ),
    )
    @app_commands.choices(
        action=[
            app_commands.Choice(
                name=_T("List — Show all saved model profiles", "📋 查看清單 — 列出所有已儲存的模型設定檔"),
                value="list",
            ),
            app_commands.Choice(
                name=_T("Add — Create a new model profile", "➕ 新增設定檔 — 建立新的模型參數設定檔"),
                value="add",
            ),
            app_commands.Choice(
                name=_T("Update — Modify an existing model profile", "✏️ 更新設定 — 修改既有的模型參數設定檔"),
                value="set",
            ),
            app_commands.Choice(
                name=_T("Delete — Remove a saved model profile", "🗑️ 刪除設定檔 — 移除指定的模型設定檔"),
                value="del",
            ),
        ],
        reasoning_effort=[
            app_commands.Choice(
                name=_T("None — Disable explicit reasoning tokens", "⚪ 無 (none) — 不輸出額外思考推論"),
                value="none",
            ),
            app_commands.Choice(
                name=_T("Minimal — Fastest light reasoning", "🔹 極低 (minimal) — 最快速輕量推論"),
                value="minimal",
            ),
            app_commands.Choice(
                name=_T("Low — Short reasoning budget", "🔸 低 (low) — 簡短推論以平衡速度"),
                value="low",
            ),
            app_commands.Choice(
                name=_T("Medium — Balanced reasoning depth", "🔶 中 (medium) — 兼顧準確度與反應速度"),
                value="medium",
            ),
            app_commands.Choice(
                name=_T("High — Maximum deep reasoning budget", "🔥 高 (high) — 深度推論思考模式"),
                value="high",
            ),
        ],
    )
    async def admin_model_profile(
        self,
        interaction: discord.Interaction,
        action: str = "list",
        profile_id: Optional[str] = None,
        model: Optional[str] = None,
        base_url: Optional[str] = None,
        api_key_env: Optional[str] = None,
        temperature: Optional[app_commands.Range[float, 0.0, 2.0]] = None,
        top_p: Optional[app_commands.Range[float, 0.0, 1.0]] = None,
        max_tokens: Optional[app_commands.Range[int, 1, 200000]] = None,
        reasoning_effort: Optional[str] = None,
        strip_think_tags: Optional[bool] = None,
        extra_params: str = "",
    ) -> None:
        parts: list[str] = [action]
        if action != "list":
            if profile_id:
                parts.append(shlex.quote(profile_id.strip()))
            if model:
                parts.append(f"model={shlex.quote(model.strip())}")
            if base_url:
                parts.append(f"base_url={shlex.quote(base_url.strip())}")
            if api_key_env:
                parts.append(f"api_key_env={shlex.quote(api_key_env.strip())}")
            if temperature is not None:
                parts.append(f"temperature={temperature}")
            if top_p is not None:
                parts.append(f"top_p={top_p}")
            if max_tokens is not None:
                parts.append(f"max_tokens={max_tokens}")
            if reasoning_effort is not None:
                parts.append(f"reasoning_effort={reasoning_effort}")
            if strip_think_tags is not None:
                parts.append(f"strip_think_tags={'true' if strip_think_tags else 'false'}")
            if extra_params.strip():
                parts.append(extra_params.strip())
        arg_str = " ".join(parts)
        await self._run_cog_command(
            interaction,
            "AssistantCog",
            ephemeral=True,
            runner=lambda cog, ctx: cog._handle_models_command(ctx, action="profile", arg=arg_str),
        )

    @admin_model_profile.autocomplete("profile_id")
    async def admin_model_profile_id_autocomplete(
        self,
        interaction: discord.Interaction,
        current: str,
    ) -> list[app_commands.Choice[str]]:
        if not await is_bot_owner(self.bot, self.settings, getattr(interaction, "user", None)):
            return []
        try:
            q = (current or "").strip().lower()
            profiles = load_all_profiles(self.settings)
            choices: list[app_commands.Choice[str]] = []
            for pid, prof in profiles.items():
                label = f"{pid} ({prof.backend}: {prof.model})"[:100]
                if not q or q in label.lower() or q in pid.lower():
                    choices.append(app_commands.Choice(name=label, value=pid[:100]))
                if len(choices) >= 25:
                    break
            return choices
        except Exception:
            return []

    @admin.command(
        name="stats",
        description=_T(
            "View LLM calls, fallback & wiki stats (Owner)",
            "檢視 LLM 模型呼叫、Fallback 與 Wiki 未命中統計（擁有者專用）",
        ),
    )
    @app_commands.describe(
        days=_T("Lookback window in days (default 7)", "統計天數（預設 7 天）"),
        reset=_T("Clear historical statistics records", "是否清空歷史統計紀錄"),
    )
    async def admin_stats(
        self,
        interaction: discord.Interaction,
        days: app_commands.Range[int, 1, 365] = 7,
        reset: bool = False,
    ) -> None:
        await self._run_cog_command(
            interaction,
            "AssistantCog",
            ephemeral=True,
            runner=lambda cog, ctx: cog.stats_command.callback(
                cog, ctx, arg="reset" if reset else str(days)
            ),
        )

    @admin.command(
        name="wiki_pending",
        description=_T("Open the wiki pending submissions review UI", "開啟知識庫待審提案審核面板"),
    )
    async def admin_wiki_pending(self, interaction: discord.Interaction) -> None:
        await self._run_cog_command(
            interaction,
            "WikiCog",
            ephemeral=True,
            runner=lambda cog, ctx: cog.wiki_command.callback(cog, ctx, query="pending"),
        )

    @admin.command(
        name="feedback_manage",
        description=_T("Triage, resolve, or export user feedback", "處理或匯出使用者回饋紀錄"),
    )
    @app_commands.describe(
        action=_T("Feedback management action", "選擇回饋管理操作"),
        feedback_id=_T("Feedback ID (optional for export)", "回饋編號（export 時可留空）"),
        note=_T("Resolution note or export filter (optional)", "處理備註或匯出條件（選填）"),
    )
    @app_commands.choices(
        action=[
            app_commands.Choice(
                name=_T("Done — Mark resolved with optional note", "✅ 標記完成 — 結案並可附帶處理說明"),
                value="done",
            ),
            app_commands.Choice(
                name=_T("Triage — Mark as reviewed / in progress", "🔍 列入追蹤 — 標記為已檢視或處理中"),
                value="triage",
            ),
            app_commands.Choice(
                name=_T("Close — Archive without action", "🔒 直接結案 — 關閉不再追蹤此筆回饋"),
                value="close",
            ),
            app_commands.Choice(
                name=_T("Reopen — Return item to open queue", "🔄 重新開啟 — 將已結案回饋退回待處理"),
                value="reopen",
            ),
            app_commands.Choice(
                name=_T("Delete — Permanently remove feedback item", "🗑️ 刪除紀錄 — 永久移除該筆回饋"),
                value="del",
            ),
            app_commands.Choice(
                name=_T("Export — Download feedback report file", "📤 匯出報表 — 下載回饋紀錄附件"),
                value="export",
            ),
        ]
    )
    async def admin_feedback_manage(
        self,
        interaction: discord.Interaction,
        action: str,
        feedback_id: Optional[app_commands.Range[int, 1, 1000000]] = None,
        note: str = "",
    ) -> None:
        if action == "export":
            arg_str: Optional[str] = note.strip() or None
        elif feedback_id is None:
            await interaction.response.send_message(
                f"❓ 執行 `{action}` 請填入 `feedback_id`（回饋編號）。",
                ephemeral=True,
            )
            return
        else:
            arg_str = f"{feedback_id} {note}".strip()

        await self._run_cog_command(
            interaction,
            "AssistantCog",
            ephemeral=True,
            runner=lambda cog, ctx: cog.feedback_command.callback(
                cog, ctx, action=action, arg=arg_str
            ),
        )

    @admin.command(
        name="sync",
        description=_T(
            "Sync slash commands to guild or globally",
            "將 `/` 斜線指令同步至本伺服器（管理員）或全域（擁有者）",
        ),
    )
    @app_commands.describe(scope=_T("Sync scope (guild recommended for instant)", "選擇斜線指令同步範圍"))
    @app_commands.choices(
        scope=[
            app_commands.Choice(
                name=_T("Guild (Instant) — Sync to this server now", "⚡ 本伺服器（即時生效）— 立即更新本服選單"),
                value="guild",
            ),
            app_commands.Choice(
                name=_T("Global (Owner) — Sync across all servers", "🌐 全域同步（擁有者）— 推送至所有伺服器"),
                value="global",
            ),
            app_commands.Choice(
                name=_T("Clear Guild — Remove server command overrides", "🧹 清除本服 — 移除此伺服器專屬指令覆寫"),
                value="clear",
            ),
        ]
    )
    async def admin_sync(
        self,
        interaction: discord.Interaction,
        scope: str = "guild",
    ) -> None:
        await interaction.response.defer(ephemeral=True)
        msg = await self._sync_slash_commands(
            guild=interaction.guild,
            scope=scope,
            actor=interaction.user,
        )
        await interaction.followup.send(msg, ephemeral=True)
