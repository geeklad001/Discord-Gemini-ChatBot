"""Interactive embeds, persistent review views, modals, and leaderboard views for tournaments."""

from __future__ import annotations

import asyncio
import math
import re
from typing import Any, Optional

import discord

from core.access_control import GuardedView, reject_if_blacklisted_interaction
from core.config import truncate_embed_text
from engines import tournament_engine


def _format_member_mentions(member_ids: list[int], member_names: list[str]) -> str:
    if not member_ids:
        return "（未知隊伍）"
    parts = []
    for idx, uid in enumerate(member_ids):
        name = member_names[idx] if idx < len(member_names) else str(uid)
        parts.append(f"<@{uid}> ({name})" if name and name != str(uid) else f"<@{uid}>")
    return "、".join(parts)


def _format_team_label(team_id: int, team_name: str = "") -> str:
    clean_name = str(team_name or "").strip()
    if clean_name:
        return f"隊伍 `#{team_id}`【{clean_name}】"
    return f"隊伍 `#{team_id}`"


def build_submission_review_embed(
    tournament: dict,
    submission: dict,
    conflicts: Optional[list[dict]] = None,
) -> discord.Embed:
    """Build the admin review embed for a tournament score submission."""
    status = str(submission.get("status") or "pending").lower()
    baseline = int(tournament.get("baseline_score") or 400000)

    status_meta = {
        "pending": ("⏳ 待審核比賽投稿", 0xF59E0B),
        "approved": ("✅ 已核准入榜", 0x22C55E),
        "rejected": ("❌ 已退回投稿", 0xEF4444),
        "revoked": ("🗑️ 已撤銷成績", 0x6B7280),
    }
    title_prefix, color = status_meta.get(status, ("📋 比賽投稿", 0x3B82F6))

    sub_id = submission.get("id")
    members_txt = _format_member_mentions(
        submission.get("member_ids") or [],
        submission.get("member_names") or [],
    )
    ai_score = submission.get("ai_score")
    final_score = int(submission.get("final_score") or 0)

    lines = [
        f"• **賽事**：{tournament.get('name', '社群比賽')} (`#{tournament.get('id')}`)",
        f"• **隊伍成員**：{members_txt}",
    ]
    if submission.get("team_name"):
        lines.append(f"• **隊伍名稱**：{submission['team_name']}")
    lines.extend(
        [
            f"• **投稿訊息**：[點擊前往原貼文]({submission.get('message_jump_url')})"
            if submission.get("message_jump_url")
            else "• **投稿訊息**：無跳轉連結",
            f"• **影片舉證**：{submission.get('video_evidence') or '（無）'}",
        ]
    )

    if ai_score is not None:
        ai_badge = f"🎯 達 {baseline:,} 基線" if int(ai_score) >= baseline else f"差基線 {baseline - int(ai_score):,} 分"
        lines.append(
            f"• **AI 讀圖預判**：**{int(ai_score):,} 分**（信心：`{submission.get('ai_confidence', 'low')}`｜{ai_badge}）"
        )
    else:
        lines.append("• **AI 讀圖預判**：⚠️ 無法自動判讀分數（請管理員點 `✏️ 修正分數並核准` 手動填入）")

    if submission.get("stage_hint"):
        lines.append(f"• **關卡提示**：{submission['stage_hint']}")
    if submission.get("ai_raw_note"):
        lines.append(f"• **辨識備註**：{submission['ai_raw_note']}")

    if status == "approved":
        qual_badge = f"🎖️ 達 {baseline:,} 基線" if final_score >= baseline else f"未達 {baseline:,} 基線"
        lines.append(f"• **正式採計分數**：**{final_score:,} 分**（{qual_badge}）")
    if submission.get("review_note"):
        lines.append(f"• **審核備註**：{submission['review_note']}")

    if conflicts and status == "pending":
        conflict_lines = []
        for c in conflicts:
            existing_names = "、".join(c.get("member_names") or [])
            conflict_lines.append(f"<@{c['user_id']}> 已登錄於隊伍 `#{c['team_id']}`（{existing_names}）")
        lines.append("\n🚨 **【嚴格禁跨隊衝突警示】**\n" + "\n".join(f"- {ln}" for ln in conflict_lines))

    embed = discord.Embed(
        title=f"{title_prefix} #{sub_id}",
        description=truncate_embed_text("\n".join(lines)),
        color=color,
    )
    if submission.get("image_url"):
        embed.set_thumbnail(url=submission["image_url"])
    embed.set_footer(
        text=f"4 人固定隊伍｜達標基線：{baseline:,} 分｜同隊取最高分｜嚴禁跨隊參賽"
    )
    return embed


def build_leaderboard_embed(
    tournament: dict,
    ranked_teams: list[dict],
    *,
    pending_count: int = 0,
    page: int = 1,
    per_page: int = 15,
) -> discord.Embed:
    """Build the live tournament leaderboard embed with 400k baseline divider."""
    baseline = int(tournament.get("baseline_score") or 400000)
    status_lbl = "進行中" if tournament.get("status") == "active" else "已封榜結算"
    total_teams = len(ranked_teams)
    qualified_count = sum(1 for t in ranked_teams if t["is_qualified"])
    total_pages = max(1, math.ceil(total_teams / per_page)) if total_teams else 1
    safe_page = max(1, min(total_pages, int(page or 1)))
    start = (safe_page - 1) * per_page
    slice_teams = ranked_teams[start : start + per_page]

    lines: list[str] = [
        f"• 狀態：**{status_lbl}** ｜ 參賽隊數：**{total_teams}** 隊 ｜ 達標（≥ {baseline:,}）：**{qualified_count}** 隊 ｜ 待審：**{pending_count}** 筆",
        "",
    ]

    if not slice_teams:
        lines.append("目前尚無已核准入榜的隊伍成績。")
    else:
        divider_drawn = False
        prev_was_qualified = False
        for t in slice_teams:
            is_q = bool(t["is_qualified"])
            if not is_q and prev_was_qualified and not divider_drawn:
                lines.append(f"─── 🎯 達標基線：{baseline:,} 分 ───")
                divider_drawn = True
            prev_was_qualified = is_q

            rank = int(t["rank"])
            medal = {1: "🥇", 2: "🥈", 3: "🥉"}.get(rank, f"`#{rank}`")
            badge = "🎖️" if is_q else "•"
            names = "、".join(t.get("member_names") or [])
            mentions = " ".join(f"<@{uid}>" for uid in (t.get("member_ids") or []))
            jump = f" [🔗]({t['best_jump_url']})" if t.get("best_jump_url") else ""
            label = _format_team_label(int(t["id"]), t.get("team_name") or "")
            lines.append(
                f"{medal} {badge} **{int(t['best_score']):,} 分**｜{label}：{mentions or names}{jump}"
            )
        if prev_was_qualified and not divider_drawn:
            lines.append(f"─── 🎯 以上皆達 {baseline:,} 分基線 ───")

    embed = discord.Embed(
        title=f"🏆 {tournament.get('name', '社群比賽')} — 成績排行榜",
        description=truncate_embed_text("\n".join(lines)),
        color=0xFFD166 if tournament.get("status") == "active" else 0x57F287,
    )
    embed.set_footer(
        text=f"第 {safe_page}/{total_pages} 頁｜4 人固定隊伍｜第一名冠軍 + 全達標隊伍（≥ {baseline:,}）將獲頒獎項"
    )
    return embed


def build_awards_embed(tournament: dict, awards: dict) -> discord.Embed:
    """Build summary Embed showing champion + all teams above baseline."""
    baseline = int(awards.get("baseline_score") or tournament.get("baseline_score") or 400000)
    embed = discord.Embed(
        title=f"🏅 {tournament.get('name', '社群比賽')} — 頒獎結算名單",
        description=(
            f"賽事 ID：`#{tournament.get('id')}`｜狀態：`{tournament.get('status')}`｜"
            f"總計分隊伍：**{awards.get('total_teams', 0)}** 隊｜達標隊伍：**{len(awards.get('qualified_teams', []))}** 隊"
        ),
        color=0xFACC15,
    )
    champ = awards.get("champion")
    if champ:
        mentions = " ".join(f"<@{uid}>" for uid in champ["member_ids"])
        champ_label = _format_team_label(int(champ["id"]), champ.get("team_name") or "")
        champ_val = f"**{champ['best_score']:,} 分**｜{champ_label}：{mentions}"
        if champ.get("best_jump_url"):
            champ_val += f"\n🔗 [查看最高分原貼文]({champ['best_jump_url']})"
    else:
        champ_val = "尚無已入榜隊伍"
    embed.add_field(name="🥇 第一名冠軍隊伍", value=champ_val[:1024], inline=False)

    qualified = awards.get("qualified_teams") or []
    if qualified:
        q_lines = []
        for t in qualified[:20]:
            mentions = " ".join(f"<@{uid}>" for uid in t["member_ids"])
            t_label = _format_team_label(int(t["id"]), t.get("team_name") or "")
            q_lines.append(f"`#{t['rank']}` **{t['best_score']:,} 分**（{t_label}）— {mentions}")
        if len(qualified) > 20:
            q_lines.append(f"... 其餘 {len(qualified) - 20} 隊請查閱附件完整名單。")
        q_val = "\n".join(q_lines)
    else:
        q_val = f"目前尚無隊伍達到 {baseline:,} 分基線。"
    embed.add_field(name=f"🎖️ 所有達標基線隊伍（≥ {baseline:,} 分）", value=q_val[:1024], inline=False)
    if awards.get("pending_count", 0) > 0:
        embed.set_footer(text=f"⚠️ 仍有 {awards['pending_count']} 筆待審核投稿未入榜，請執行 /tourney pending 確認。")
    return embed


class TournamentReviewView(GuardedView):
    """Persistent admin review buttons (events dispatched centrally via TournamentCog.on_interaction)."""

    def __init__(self, submission_id: int, status: str = "pending"):
        super().__init__(timeout=None)
        sid = int(submission_id)
        clean_status = str(status or "pending").lower()
        if clean_status == "pending":
            btn_approve = discord.ui.Button(
                label="✅ 核准入榜",
                style=discord.ButtonStyle.success,
                custom_id=f"tourney:approve:{sid}",
                row=0,
            )
            btn_edit = discord.ui.Button(
                label="✏️ 修正分數並核准",
                style=discord.ButtonStyle.primary,
                custom_id=f"tourney:edit:{sid}",
                row=0,
            )
            btn_reject = discord.ui.Button(
                label="❌ 退回投稿",
                style=discord.ButtonStyle.danger,
                custom_id=f"tourney:reject:{sid}",
                row=0,
            )

            async def _noop(interaction: discord.Interaction):
                return

            btn_approve.callback = _noop
            btn_edit.callback = _noop
            btn_reject.callback = _noop
            self.add_item(btn_approve)
            self.add_item(btn_edit)
            self.add_item(btn_reject)
        elif clean_status == "approved":
            btn_revoke = discord.ui.Button(
                label="🗑️ 撤銷此筆成績",
                style=discord.ButtonStyle.secondary,
                custom_id=f"tourney:revoke:{sid}",
                row=0,
            )

            async def _noop_revoke(interaction: discord.Interaction):
                return

            btn_revoke.callback = _noop_revoke
            self.add_item(btn_revoke)


class TournamentEditScoreModal(discord.ui.Modal, title="✏️ 修正分數並核准入榜"):
    """Modal allowing tournament admins to input or correct a submission's score."""

    def __init__(
        self,
        cog: Any,
        submission_id: int,
        *,
        default_score: Optional[int] = None,
        default_team_name: str = "",
        source_message: Optional[discord.Message] = None,
    ):
        super().__init__()
        self.cog = cog
        self.submission_id = int(submission_id)
        self.source_message = source_message
        self.score_input = discord.ui.TextInput(
            label="最終採計分數（純整數或含逗號皆可）",
            default=str(default_score) if default_score is not None else "",
            placeholder="例如：428500",
            required=True,
            max_length=20,
        )
        self.team_name_input = discord.ui.TextInput(
            label="隊伍名稱（選填，留空可不填）",
            default=str(default_team_name or "")[:32],
            placeholder="非必要，可直接留空",
            required=False,
            max_length=32,
        )
        self.note_input = discord.ui.TextInput(
            label="審核備註（選填）",
            required=False,
            max_length=200,
        )
        self.add_item(self.score_input)
        self.add_item(self.team_name_input)
        self.add_item(self.note_input)

    async def on_submit(self, interaction: discord.Interaction):
        if await reject_if_blacklisted_interaction(interaction, bot=self.cog.bot, settings=self.cog.settings):
            return
        if not await self.cog._has_admin_or_owner_user(interaction.user):
            await interaction.response.send_message("🔒 僅限伺服器管理員或機器人擁有者可以審核比賽分數。", ephemeral=True)
            return

        digits = re.sub(r"[^\d]", "", str(self.score_input.value or ""))
        if not digits:
            await interaction.response.send_message("❌ 請輸入有效的數字分數。", ephemeral=True)
            return
        score_val = int(digits)
        note_val = str(self.note_input.value or "").strip()
        raw_tname = str(self.team_name_input.value or "").strip()

        res = await asyncio.to_thread(
            tournament_engine.approve_submission,
            self.submission_id,
            final_score=score_val,
            reviewer_id=interaction.user.id,
            review_note=note_val,
            team_name=raw_tname if raw_tname else None,
        )
        if not res.get("ok"):
            err = res.get("error")
            if err == "cross_team_conflict":
                conflicts = res.get("conflicts") or []
                msg = "；".join(f"<@{c['user_id']}> 已登錄於隊伍 #{c['team_id']}" for c in conflicts)
                await interaction.response.send_message(
                    f"🚫 無法核准：違反「嚴格禁止跨隊」規則（{msg}）。",
                    ephemeral=True,
                )
            elif err == "invalid_team_size":
                await interaction.response.send_message(
                    f"🚫 無法核准：本賽制固定需 {res.get('min_team_size', 4)} 位成員（此筆僅 {res.get('actual_size', 0)} 人）。",
                    ephemeral=True,
                )
            else:
                await interaction.response.send_message(f"❌ 核准失敗：`{err}`", ephemeral=True)
            return

        sub = res["submission"]
        tourney = await asyncio.to_thread(tournament_engine.get_tournament_by_id, sub["tournament_id"])
        if self.source_message is not None and tourney is not None:
            try:
                await self.source_message.edit(
                    embed=build_submission_review_embed(tourney, sub),
                    view=TournamentReviewView(sub["id"], status="approved"),
                )
            except discord.HTTPException:
                pass

        qual_txt = "（已達 40 萬基線！🎯）" if res.get("is_qualified") else ""
        rec_txt = "已刷新隊伍最高分" if res.get("improved") else f"保留原隊伍最高分 {res.get('best_score', 0):,}"
        await interaction.response.send_message(
            f"✅ 投稿 `#{self.submission_id}` 已以 **{score_val:,} 分** 核准入榜！{rec_txt}{qual_txt}",
            ephemeral=True,
        )


class TournamentRejectModal(discord.ui.Modal, title="❌ 退回比賽投稿"):
    """Modal allowing tournament admins to specify a rejection reason."""

    def __init__(
        self,
        cog: Any,
        submission_id: int,
        *,
        source_message: Optional[discord.Message] = None,
    ):
        super().__init__()
        self.cog = cog
        self.submission_id = int(submission_id)
        self.source_message = source_message
        self.reason_input = discord.ui.TextInput(
            label="退回原因",
            placeholder="例如：非 EP2 結算、缺少完整影片或成員重複跨隊",
            required=True,
            max_length=200,
        )
        self.add_item(self.reason_input)

    async def on_submit(self, interaction: discord.Interaction):
        if await reject_if_blacklisted_interaction(interaction, bot=self.cog.bot, settings=self.cog.settings):
            return
        if not await self.cog._has_admin_or_owner_user(interaction.user):
            await interaction.response.send_message("🔒 僅限伺服器管理員或機器人擁有者可以退回投稿。", ephemeral=True)
            return

        reason = str(self.reason_input.value or "").strip()
        res = await asyncio.to_thread(
            tournament_engine.reject_submission,
            self.submission_id,
            reviewer_id=interaction.user.id,
            review_note=reason,
        )
        if not res.get("ok"):
            await interaction.response.send_message(f"❌ 退回失敗：`{res.get('error')}`", ephemeral=True)
            return

        sub = res["submission"]
        tourney = await asyncio.to_thread(tournament_engine.get_tournament_by_id, sub["tournament_id"])
        if self.source_message is not None and tourney is not None:
            try:
                await self.source_message.edit(
                    embed=build_submission_review_embed(tourney, sub),
                    view=TournamentReviewView(sub["id"], status="rejected"),
                )
            except discord.HTTPException:
                pass
        await interaction.response.send_message(
            f"❌ 已退回投稿 `#{self.submission_id}`（原因：{reason}）。",
            ephemeral=True,
        )


class TournamentLeaderboardView(GuardedView):
    """Paginated public leaderboard view for !rank."""

    def __init__(self, tournament_id: int, *, page: int = 1, per_page: int = 15):
        super().__init__(timeout=300)
        self.tournament_id = int(tournament_id)
        self.page = max(1, int(page or 1))
        self.per_page = per_page
        self.message: Optional[discord.Message] = None

    async def on_timeout(self) -> None:
        for child in self.children:
            if hasattr(child, "disabled"):
                child.disabled = True
        if self.message is not None:
            try:
                await self.message.edit(view=self)
            except Exception:
                pass

    async def _render_update(self, interaction: discord.Interaction) -> None:
        tourney = await asyncio.to_thread(tournament_engine.get_tournament_by_id, self.tournament_id)
        if not tourney:
            await interaction.response.send_message("ℹ️ 找不到該場比賽資料。", ephemeral=True)
            return
        ranked = await asyncio.to_thread(tournament_engine.get_leaderboard, self.tournament_id)
        pending = await asyncio.to_thread(tournament_engine.list_pending_submissions, self.tournament_id, 100)
        total_pages = max(1, math.ceil(len(ranked) / self.per_page)) if ranked else 1
        self.page = max(1, min(total_pages, self.page))
        await interaction.response.edit_message(
            embed=build_leaderboard_embed(
                tourney,
                ranked,
                pending_count=len(pending),
                page=self.page,
                per_page=self.per_page,
            ),
            view=self,
        )

    @discord.ui.button(label="⬅️ 上一頁", style=discord.ButtonStyle.secondary, row=0)
    async def on_prev(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.page = max(1, self.page - 1)
        await self._render_update(interaction)

    @discord.ui.button(label="🔄 刷新排行", style=discord.ButtonStyle.primary, row=0)
    async def on_refresh(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._render_update(interaction)

    @discord.ui.button(label="➡️ 下一頁", style=discord.ButtonStyle.secondary, row=0)
    async def on_next(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.page += 1
        await self._render_update(interaction)
