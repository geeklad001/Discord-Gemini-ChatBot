"""Tournament submission listener, admin persistent interaction handler, and ranking commands."""

from __future__ import annotations

import asyncio
import io
import logging
import re
from typing import Optional

import discord
from discord.ext import commands

from cogs.tournament_views import (
    TournamentEditScoreModal,
    TournamentLeaderboardView,
    TournamentRejectModal,
    TournamentReviewView,
    build_awards_embed,
    build_leaderboard_embed,
    build_submission_review_embed,
)
from core.access_control import reject_if_blacklisted_interaction
from core.config import MAX_IMAGE_ATTACHMENT_BYTES, BotSettings, is_bot_owner
from engines import tournament_engine, video_engine

_URL_RE = re.compile(r"https?://[^\s<>\"']+", re.IGNORECASE)
_CHANNEL_REF_RE = re.compile(r"(?:<#(\d+)>|^(\d{15,22})$)")
_USER_REF_RE = re.compile(r"<@!?(\d+)>|\b(\d{15,22})\b")
_MSG_LINK_RE = re.compile(r"(?:https?://(?:canary\.|ptb\.)?discord(?:app)?\.com/channels/(\d+)/(\d+)/(\d+)|^(\d{15,22})$)")
_TEAM_NAME_LINE_RE = re.compile(r"(?:^|\n)\s*(?:隊名|隊伍名稱|隊伍|team)\s*[:：]\s*([^\n]+)", re.IGNORECASE)

_IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".webp", ".bmp")


def _extract_optional_team_name(text: str) -> str:
    m = _TEAM_NAME_LINE_RE.search(str(text or ""))
    if not m:
        return ""
    return tournament_engine.sanitize_team_name(m.group(1))


def _extract_image_attachments(message: discord.Message) -> list:
    images = []
    for att in getattr(message, "attachments", None) or ():
        ctype = (getattr(att, "content_type", "") or "").lower()
        fname = (getattr(att, "filename", "") or "").lower()
        if ctype.startswith("image/") or fname.endswith(_IMAGE_EXTS):
            images.append(att)
    return images


def _extract_video_evidence(message: discord.Message) -> str:
    for att in getattr(message, "attachments", None) or ():
        if video_engine.is_video_attachment(att):
            fname = getattr(att, "filename", "video")
            url = getattr(att, "url", "")
            return f"🎬 影片附件：`{fname}`" + (f" ({url})" if url else "")
    text = str(getattr(message, "content", "") or "")
    urls = _URL_RE.findall(text)
    if urls:
        return f"🔗 影片連結：{urls[0][:300]}"
    return ""


def _collect_team_members(message: discord.Message) -> tuple[list[int], list[str]]:
    seen: dict[int, str] = {}
    author = getattr(message, "author", None)
    if author is not None and not getattr(author, "bot", False) and getattr(author, "id", None):
        uid = int(author.id)
        seen[uid] = str(getattr(author, "display_name", None) or getattr(author, "name", None) or uid)

    for u in getattr(message, "mentions", None) or ():
        if getattr(u, "bot", False):
            continue
        uid = getattr(u, "id", None)
        if uid:
            uid_int = int(uid)
            if uid_int not in seen:
                seen[uid_int] = str(getattr(u, "display_name", None) or getattr(u, "name", None) or uid_int)

    ordered = sorted(seen.items(), key=lambda kv: kv[0])
    return [uid for uid, _ in ordered], [name for _, name in ordered]


def _parse_channel_id(token: Optional[str]) -> Optional[int]:
    if not token:
        return None
    m = _CHANNEL_REF_RE.match(token.strip())
    if not m:
        return None
    val = m.group(1) or m.group(2)
    return int(val) if val else None


class TournamentCog(commands.Cog):
    """社群賽事投稿審核（AI 讀分 + 嚴格禁跨隊）與即時排行榜指令。"""

    def __init__(
        self,
        bot: commands.Bot,
        gemini_client,
        settings: BotSettings,
        logger: logging.Logger,
    ):
        self.bot = bot
        self.gemini_client = gemini_client
        self.settings = settings
        self.logger = logger

    async def _has_admin_or_owner_user(self, user) -> bool:
        if user is None:
            return False
        if await is_bot_owner(self.bot, self.settings, user):
            return True
        perms = getattr(user, "guild_permissions", None)
        return bool(
            perms
            and (
                getattr(perms, "administrator", False)
                or getattr(perms, "manage_guild", False)
            )
        )

    async def _has_admin_or_owner(self, ctx: commands.Context) -> bool:
        return await self._has_admin_or_owner_user(getattr(ctx, "author", None))

    async def _process_submission(
        self,
        message: discord.Message,
        tournament: dict,
        *,
        reply_fn=None,
    ) -> None:
        """Validate submission evidence, run AI vision OCR, persist pending row, and send review card."""
        send_reply = reply_fn or (
            lambda **kw: message.reply(
                **kw,
                mention_author=False,
                allowed_mentions=discord.AllowedMentions.none(),
            )
        )

        member_ids, member_names = _collect_team_members(message)
        images = _extract_image_attachments(message)
        video_ev = _extract_video_evidence(message)

        min_sz = int(tournament.get("min_team_size") or tournament_engine.FIXED_TEAM_SIZE)
        max_sz = int(tournament.get("max_team_size") or tournament_engine.FIXED_TEAM_SIZE)
        problems: list[str] = []
        if not images:
            problems.append("缺少**結算分數截圖**（圖片附件）")
        if not video_ev:
            problems.append("缺少**通關影片附件或影片連結**（YouTube / Drive 等網址）")
        if len(member_ids) < min_sz or len(member_ids) > max_sz:
            if min_sz == max_sz:
                problems.append(
                    f"本賽制為 **{min_sz} 人固定隊伍**（含發文者本人共需 {min_sz} 位不同成員，請再 `@` {min_sz - 1} 位隊友；目前偵測到 {len(member_ids)} 人）"
                )
            else:
                problems.append(f"隊伍人數需為 **{min_sz}～{max_sz}** 人（目前偵測到 {len(member_ids)} 人）")

        if problems:
            await send_reply(
                content=(
                    "📋 偵測到比賽投稿資料不完整，暫未建立審核單：\n"
                    + "\n".join(f"• {p}" for p in problems)
                    + "\n請補充後重新發送（同訊息請 `@3位隊友` ＋ `影片或連結` ＋ `結算截圖`；隊名可選填，非必要）。"
                )
            )
            return

        ocr_res = {"score": None, "confidence": "low", "stage_hint": "", "note": ""}
        first_img = images[0]
        img_size = getattr(first_img, "size", 0) or 0
        if img_size <= MAX_IMAGE_ATTACHMENT_BYTES:
            try:
                img_bytes = await first_img.read()
                if img_bytes and len(img_bytes) <= MAX_IMAGE_ATTACHMENT_BYTES:
                    ocr_res = await tournament_engine.extract_score_from_image_bytes(
                        self.gemini_client,
                        self.settings,
                        img_bytes,
                        getattr(first_img, "content_type", "image/png") or "image/png",
                        logger=self.logger,
                    )
            except Exception as exc:
                self.logger.warning(f"⚠️ 讀取比賽結算圖失敗: {exc}")

        note_parts = []
        if ocr_res.get("stage_hint"):
            note_parts.append(ocr_res["stage_hint"])
        if ocr_res.get("note"):
            note_parts.append(ocr_res["note"])

        team_name = _extract_optional_team_name(getattr(message, "content", "") or "")
        sub = await asyncio.to_thread(
            tournament_engine.create_submission,
            tournament_id=int(tournament["id"]),
            member_ids=member_ids,
            member_names=member_names,
            submitter_id=int(message.author.id),
            submitter_name=str(getattr(message.author, "display_name", message.author.id)),
            message_id=int(message.id),
            channel_id=int(message.channel.id),
            message_jump_url=str(getattr(message, "jump_url", "") or ""),
            image_url=str(getattr(first_img, "url", "") or ""),
            video_evidence=video_ev,
            team_name=team_name,
            ai_score=ocr_res.get("score"),
            ai_confidence=ocr_res.get("confidence", "low"),
            ai_raw_note="｜".join(note_parts)[:300],
        )
        if sub.get("already_exists"):
            return

        conflicts = await asyncio.to_thread(
            tournament_engine.check_member_conflicts,
            int(tournament["id"]),
            sub["member_ids"],
            sub["team_key"],
        )
        embed = build_submission_review_embed(tournament, sub, conflicts=conflicts)
        view = TournamentReviewView(sub["id"], status="pending")
        await send_reply(embed=embed, view=view)

    async def handle_submission_message(self, message: discord.Message) -> bool:
        """Intercept messages in an active tournament submission channel. Returns True if handled."""
        cid = getattr(getattr(message, "channel", None), "id", 0) or 0
        tournament = tournament_engine.get_active_tournament_by_submission_channel(cid)
        if not tournament:
            return False

        await self._process_submission(message, tournament)
        return True

    @commands.Cog.listener("on_interaction")
    async def _on_tournament_interaction(self, interaction: discord.Interaction) -> None:
        """Handle persistent tourney:<action>:<sub_id> buttons cleanly across restarts."""
        data = getattr(interaction, "data", None) or {}
        custom_id = str(data.get("custom_id") or "")
        if not custom_id.startswith("tourney:"):
            return

        if await reject_if_blacklisted_interaction(interaction, bot=self.bot, settings=self.settings):
            return
        resp = getattr(interaction, "response", None)
        if resp is not None and resp.is_done():
            return

        parts = custom_id.split(":", 2)
        if len(parts) != 3:
            return
        _, action, raw_sid = parts
        try:
            sub_id = int(raw_sid)
        except ValueError:
            return

        if not await self._has_admin_or_owner_user(getattr(interaction, "user", None)):
            await interaction.response.send_message(
                "🔒 僅限伺服器管理員或機器人擁有者可以審核或操作比賽分數。",
                ephemeral=True,
            )
            return

        sub = await asyncio.to_thread(tournament_engine.get_submission, sub_id)
        if not sub:
            await interaction.response.send_message("❌ 找不到該筆比賽投稿紀錄。", ephemeral=True)
            return

        tourney = await asyncio.to_thread(tournament_engine.get_tournament_by_id, int(sub["tournament_id"]))
        if not tourney:
            await interaction.response.send_message("❌ 找不到所屬比賽資料。", ephemeral=True)
            return

        if action == "approve":
            if sub.get("ai_score") is None:
                await interaction.response.send_modal(
                    TournamentEditScoreModal(
                        self,
                        sub_id,
                        default_score=None,
                        default_team_name=sub.get("team_name") or "",
                        source_message=getattr(interaction, "message", None),
                    )
                )
                return

            res = await asyncio.to_thread(
                tournament_engine.approve_submission,
                sub_id,
                final_score=int(sub["ai_score"]),
                reviewer_id=interaction.user.id,
            )
            if not res.get("ok"):
                err = res.get("error")
                if err == "cross_team_conflict":
                    conflicts = res.get("conflicts") or []
                    msg = "；".join(f"<@{c['user_id']}> 已登錄於隊伍 #{c['team_id']}" for c in conflicts)
                    await interaction.response.send_message(
                        f"🚫 無法核准：違反「嚴格禁止跨隊」規則（{msg}）。請改點 `❌ 退回投稿`。",
                        ephemeral=True,
                    )
                elif err == "invalid_team_size":
                    await interaction.response.send_message(
                        f"🚫 無法核准：本賽制固定需 {res.get('min_team_size', 4)} 位成員（此筆僅 {res.get('actual_size', 0)} 人）。請改點 `❌ 退回投稿`。",
                        ephemeral=True,
                    )
                else:
                    await interaction.response.send_message(f"❌ 核准失敗：`{err}`", ephemeral=True)
                return

            updated_sub = res["submission"]
            await interaction.response.edit_message(
                embed=build_submission_review_embed(tourney, updated_sub),
                view=TournamentReviewView(sub_id, status="approved"),
            )
            qual_txt = "（已達 40 萬基線 🎯）" if res.get("is_qualified") else ""
            rec_txt = "已刷新隊伍最高分" if res.get("improved") else f"保留原隊伍最高分 {res.get('best_score', 0):,}"
            await interaction.followup.send(
                f"✅ 投稿 `#{sub_id}` 已核准（**{int(sub['ai_score']):,} 分**）！{rec_txt}{qual_txt}",
                ephemeral=True,
            )
            return

        if action == "edit":
            if sub.get("status") != "pending":
                await interaction.response.send_message(
                    f"ℹ️ 投稿 `#{sub_id}` 目前狀態為 `{sub.get('status')}`，無法再編輯。",
                    ephemeral=True,
                )
                return
            await interaction.response.send_modal(
                TournamentEditScoreModal(
                    self,
                    sub_id,
                    default_score=sub.get("ai_score"),
                    default_team_name=sub.get("team_name") or "",
                    source_message=getattr(interaction, "message", None),
                )
            )
            return

        if action == "reject":
            if sub.get("status") == "approved":
                await interaction.response.send_message("ℹ️ 此筆投稿已核准，請改用撤銷成績按鈕。", ephemeral=True)
                return
            await interaction.response.send_modal(
                TournamentRejectModal(
                    self,
                    sub_id,
                    source_message=getattr(interaction, "message", None),
                )
            )
            return

        if action == "revoke":
            res = await asyncio.to_thread(
                tournament_engine.revoke_submission,
                sub_id,
                reviewer_id=interaction.user.id,
                review_note="由管理員手動撤銷成績",
            )
            if not res.get("ok"):
                await interaction.response.send_message(f"❌ 撤銷失敗：`{res.get('error')}`", ephemeral=True)
                return
            updated_sub = res["submission"]
            await interaction.response.edit_message(
                embed=build_submission_review_embed(tourney, updated_sub),
                view=TournamentReviewView(sub_id, status="revoked"),
            )
            await interaction.followup.send(
                f"🗑️ 已撤銷投稿 `#{sub_id}` 並重算排行榜（該隊當前最高分：{res.get('best_score', 0):,} 分）。",
                ephemeral=True,
            )

    @commands.command(name="rank", aliases=["ranking", "leaderboard", "排行", "排行榜"])
    async def rank_command(self, ctx: commands.Context, *, arg: Optional[str] = None):
        """查看目前比賽即時排行榜（!rank [me|頁碼]）。"""
        guild_id = int(getattr(getattr(ctx, "guild", None), "id", 0) or 0)
        tourney = await asyncio.to_thread(
            tournament_engine.get_active_tournament_for_guild,
            guild_id,
            include_latest_closed=True,
        )
        if not tourney:
            await ctx.send("ℹ️ 此伺服器目前尚未建立任何比賽記錄。", allowed_mentions=discord.AllowedMentions.none())
            return

        clean = (arg or "").strip().lower()
        if clean in ("me", "my", "我", "我的"):
            standing = await asyncio.to_thread(
                tournament_engine.get_member_standing,
                int(tourney["id"]),
                int(ctx.author.id),
            )
            if not standing:
                await ctx.send(
                    f"ℹ️ <@{ctx.author.id}> 目前尚未在 **{tourney['name']}** 擁有已核准入榜的成績。",
                    allowed_mentions=discord.AllowedMentions.none(),
                )
                return
            baseline = int(tourney["baseline_score"])
            ranked = await asyncio.to_thread(tournament_engine.get_leaderboard, int(tourney["id"]))
            champ_score = int(ranked[0]["best_score"]) if ranked else int(standing["best_score"])
            diff_base = baseline - int(standing["best_score"])
            base_txt = (
                f"🎖️ **已達 {baseline:,} 分基線！**"
                if diff_base <= 0
                else f"距離 {baseline:,} 分基線還差 **{diff_base:,} 分**"
            )
            diff_top = champ_score - int(standing["best_score"])
            top_txt = "🏆 目前暫居第一名！" if standing["rank"] == 1 else f"距離第一名還差 **{diff_top:,} 分**"
            mentions = " ".join(f"<@{uid}>" for uid in standing["member_ids"])
            team_name_tag = f"【{standing['team_name']}】" if standing.get("team_name") else ""
            embed = discord.Embed(
                title=f"📊 我的比賽成績 — {tourney['name']}",
                description=(
                    f"• **目前名次**：第 **{standing['rank']}** 名（隊伍 `#{standing['id']}`{team_name_tag}）\n"
                    f"• **隊伍成員**：{mentions}\n"
                    f"• **最高核准分數**：**{int(standing['best_score']):,} 分**\n"
                    f"• **基線狀態**：{base_txt}\n"
                    f"• **冠軍差距**：{top_txt}"
                ),
                color=0x22C55E if diff_base <= 0 else 0x3B82F6,
            )
            await ctx.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())
            return

        page = 1
        if clean.isdigit():
            page = max(1, int(clean))
        ranked = await asyncio.to_thread(tournament_engine.get_leaderboard, int(tourney["id"]))
        pending = await asyncio.to_thread(tournament_engine.list_pending_submissions, int(tourney["id"]), 100)
        view = TournamentLeaderboardView(int(tourney["id"]), page=page)
        sent = await ctx.send(
            embed=build_leaderboard_embed(tourney, ranked, pending_count=len(pending), page=page),
            view=view,
            allowed_mentions=discord.AllowedMentions.none(),
        )
        view.message = sent

    @commands.command(name="tourney", aliases=["tournament", "比賽", "賽事"])
    async def tourney_command(
        self,
        ctx: commands.Context,
        action: Optional[str] = None,
        *,
        arg: Optional[str] = None,
    ):
        """管理員比賽控制台：start / pending / scan / manual / rename / revoke / dq / awards / close。"""
        act = (action or "status").strip().lower()
        rest = (arg or "").strip()
        guild_id = int(getattr(getattr(ctx, "guild", None), "id", 0) or 0)
        no_mention = discord.AllowedMentions.none()

        if act in ("status", "info", "查看", "狀態"):
            tourney = await asyncio.to_thread(
                tournament_engine.get_active_tournament_for_guild,
                guild_id,
                include_latest_closed=True,
            )
            if not tourney:
                await ctx.send("ℹ️ 目前沒有比賽紀錄。管理員可用 `/tourney start channel:#投稿頻道 [baseline:400000] [name:比賽名稱]` 開賽。", allowed_mentions=no_mention)
                return
            ranked = await asyncio.to_thread(tournament_engine.get_leaderboard, int(tourney["id"]))
            pending = await asyncio.to_thread(tournament_engine.list_pending_submissions, int(tourney["id"]), 100)
            qual_cnt = sum(1 for t in ranked if t["is_qualified"])
            min_sz = int(tourney.get("min_team_size") or tournament_engine.FIXED_TEAM_SIZE)
            max_sz = int(tourney.get("max_team_size") or tournament_engine.FIXED_TEAM_SIZE)
            size_txt = f"固定 **{min_sz}** 人" if min_sz == max_sz else f"{min_sz}～{max_sz} 人"
            embed = discord.Embed(
                title=f"🏁 賽事狀態：{tourney['name']} (`#{tourney['id']}`)",
                description=(
                    f"• **狀態**：`{tourney['status']}`\n"
                    f"• **投稿頻道**：<#{tourney['submission_channel_id']}>\n"
                    f"• **隊伍人數限制**：{size_txt}（隊名可選、無須預先登記隊伍）\n"
                    f"• **排行查詢**：使用 `/rank`（`/rank me:True` 查個人隊伍）\n"
                    f"• **達標基線**：**{int(tourney['baseline_score']):,} 分**\n"
                    f"• **目前進度**：入榜 **{len(ranked)}** 隊（達標 **{qual_cnt}** 隊）｜待審 **{len(pending)}** 筆"
                ),
                color=0x38BDF8,
            )
            await ctx.send(embed=embed, allowed_mentions=no_mention)
            return

        if not await self._has_admin_or_owner(ctx):
            await ctx.send("🔒 比賽管理指令僅限伺服器管理員或機器人擁有者使用；成員請使用 `/rank` 查看排行。", allowed_mentions=no_mention)
            return

        if act in ("start", "open", "create", "開賽"):
            tokens = rest.split()
            sub_cid = getattr(ctx.channel, "id", 0)
            baseline = 400000
            name_tokens: list[str] = []
            for tok in tokens:
                maybe_cid = _parse_channel_id(tok)
                if maybe_cid and sub_cid == getattr(ctx.channel, "id", 0):
                    sub_cid = maybe_cid
                elif tok.isdigit() and baseline == 400000 and int(tok) >= 1000 and not name_tokens:
                    baseline = int(tok)
                else:
                    name_tokens.append(tok)
            t_name = " ".join(name_tokens).strip() or "進擊的殭屍 EP2 社群衝分賽"
            guild_obj = getattr(ctx, "guild", None)
            if guild_obj is not None and hasattr(guild_obj, "get_channel_or_thread"):
                resolved_ch = guild_obj.get_channel_or_thread(sub_cid)
                if resolved_ch is None and hasattr(self.bot, "fetch_channel"):
                    try:
                        fetched_ch = await self.bot.fetch_channel(sub_cid)
                    except Exception:
                        fetched_ch = None
                    if (
                        fetched_ch is not None
                        and getattr(getattr(fetched_ch, "guild", None), "id", None) == guild_id
                    ):
                        resolved_ch = fetched_ch
                if resolved_ch is None:
                    await ctx.send(
                        f"❌ 指定的投稿頻道 (`{sub_cid}`) 不屬於目前伺服器，無法跨伺服器綁定。",
                        allowed_mentions=no_mention,
                    )
                    return
                resolved_ch_gid = getattr(getattr(resolved_ch, "guild", None), "id", None)
                if resolved_ch_gid is not None and resolved_ch_gid != guild_id:
                    await ctx.send(
                        f"❌ 指定的投稿頻道 (`{sub_cid}`) 不屬於目前伺服器，無法跨伺服器綁定。",
                        allowed_mentions=no_mention,
                    )
                    return
            try:
                tourney = await asyncio.to_thread(
                    tournament_engine.create_tournament,
                    guild_id,
                    t_name,
                    sub_cid,
                    baseline_score=baseline,
                    leaderboard_channel_id=0,
                    min_team_size=tournament_engine.FIXED_TEAM_SIZE,
                    max_team_size=tournament_engine.FIXED_TEAM_SIZE,
                    created_by=ctx.author.id,
                )
            except ValueError as exc:
                await ctx.send(f"❌ 無法開賽：{exc}", allowed_mentions=no_mention)
                return

            await ctx.send(
                f"✅ 比賽 **{tourney['name']}** (`#{tourney['id']}`) 已開賽！\n"
                f"• 投稿收件頻道：<#{sub_cid}>（請選手 `@3位隊友` ＋ 影片/連結 ＋ 結算截圖；隊名可選填，直接傳成績即可）\n"
                f"• 隊伍限制：**固定 {int(tourney['min_team_size'])} 人**｜嚴格禁止跨隊參賽｜達標基線：**{int(tourney['baseline_score']):,} 分**\n"
                f"• 查詢排行榜：所有人隨時可用 `/rank`（或 `/rank me:True`）呼叫顯示",
                allowed_mentions=no_mention,
            )
            return

        tourney = await asyncio.to_thread(
            tournament_engine.get_active_tournament_for_guild,
            guild_id,
            include_latest_closed=(act in ("awards", "export", "頒獎", "匯出")),
        )
        if not tourney:
            await ctx.send("❌ 此伺服器目前沒有進行中的比賽。", allowed_mentions=no_mention)
            return
        tid = int(tourney["id"])

        if act in ("rename", "name", "改名", "隊名"):
            tokens = rest.split(None, 1)
            if not tokens or not tokens[0].lstrip("#").isdigit():
                await ctx.send("❓ 用法：`/tourney rename team_id:<隊伍編號> [team_name:新隊名]`（不填新隊名則清除隊名）", allowed_mentions=no_mention)
                return
            team_id = int(tokens[0].lstrip("#"))
            new_name = tokens[1] if len(tokens) > 1 else ""
            res = await asyncio.to_thread(tournament_engine.rename_team, tid, team_id, new_name)
            if not res.get("ok"):
                await ctx.send(f"❌ 找不到隊伍 `#{team_id}`。", allowed_mentions=no_mention)
                return
            saved_name = res["team"].get("team_name") or ""
            msg = (
                f"✅ 已將隊伍 `#{team_id}` 的可選隊名更新為 **【{saved_name}】**。"
                if saved_name
                else f"✅ 已清除隊伍 `#{team_id}` 的隊名。"
            )
            await ctx.send(msg, allowed_mentions=no_mention)
            return

        if act in ("pending", "review", "待審"):
            pending = await asyncio.to_thread(tournament_engine.list_pending_submissions, tid, 20)
            if not pending:
                await ctx.send("✅ 目前沒有待審核的比賽投稿！", allowed_mentions=no_mention)
                return
            lines = []
            for p in pending:
                ai_txt = f"{p['ai_score']:,}" if p.get("ai_score") is not None else "待手動"
                names = "、".join(p["member_names"])
                jump = f"[原貼文]({p['message_jump_url']})" if p.get("message_jump_url") else "無連結"
                lines.append(f"• `#{p['id']}`｜AI `{ai_txt}`｜{names}｜{jump}")
            embed = discord.Embed(
                title=f"⏳ 待審核比賽投稿清單 ({len(pending)} 筆)",
                description="\n".join(lines)[:4000],
                color=0xF59E0B,
            )
            await ctx.send(embed=embed, allowed_mentions=no_mention)
            return

        if act in ("scan", "rescan", "補掃"):
            m = _MSG_LINK_RE.match(rest)
            if not m:
                await ctx.send("❓ 用法：`/tourney scan message_ref:<訊息ID或訊息連結>`", allowed_mentions=no_mention)
                return
            expected_sub_cid = int(tourney["submission_channel_id"])
            url_gid = int(m.group(1)) if m.group(1) else None
            msg_cid = int(m.group(2)) if m.group(2) else expected_sub_cid
            msg_id = int(m.group(3) or m.group(4))
            if url_gid is not None and guild_id > 0 and url_gid != guild_id:
                await ctx.send(
                    "❌ 該訊息連結屬於其他伺服器，無法跨伺服器補掃。",
                    allowed_mentions=no_mention,
                )
                return
            if msg_cid != expected_sub_cid:
                await ctx.send(
                    f"❌ 只能補掃本場比賽綁定的投稿頻道（<#{expected_sub_cid}>）內的訊息，無法跨頻道或跨伺服器補掃。",
                    allowed_mentions=no_mention,
                )
                return
            ch = self.bot.get_channel(msg_cid) if hasattr(self.bot, "get_channel") else None
            if ch is None and hasattr(self.bot, "fetch_channel"):
                try:
                    ch = await self.bot.fetch_channel(msg_cid)
                except Exception:
                    ch = None
            if ch is None or not hasattr(ch, "fetch_message"):
                await ctx.send("❌ 無法存取目標頻道。", allowed_mentions=no_mention)
                return
            ch_guild_id = getattr(getattr(ch, "guild", None), "id", None)
            if guild_id > 0 and ch_guild_id != guild_id:
                await ctx.send(
                    "❌ 目標頻道不屬於目前伺服器，無法跨伺服器補掃。",
                    allowed_mentions=no_mention,
                )
                return
            try:
                target_msg = await ch.fetch_message(msg_id)
            except Exception as exc:
                await ctx.send(f"❌ 找不到該則訊息：{exc}", allowed_mentions=no_mention)
                return
            await self._process_submission(target_msg, tourney)
            await ctx.send(f"✅ 已完成訊息 `{msg_id}` 的補掃檢查。", allowed_mentions=no_mention)
            return

        if act in ("manual", "add", "補登"):
            tokens = rest.split()
            score_val = None
            if tokens:
                digits = re.sub(r"[^\d]", "", tokens[0])
                if digits:
                    score_val = int(digits)
            if score_val is None or score_val < 0 or score_val > tournament_engine.MAX_TOURNAMENT_SCORE:
                await ctx.send("❓ 用法：`/tourney manual score:<分數> member1:@隊友1 member2:@隊友2 member3:@隊友3 member4:@隊友4`", allowed_mentions=no_mention)
                return

            member_map: dict[int, str] = {}
            for u in getattr(getattr(ctx, "message", None), "mentions", None) or ():
                if not getattr(u, "bot", False) and getattr(u, "id", None):
                    member_map[int(u.id)] = str(getattr(u, "display_name", None) or u.id)
            for m_uid in _USER_REF_RE.findall(rest[len(tokens[0]):] if tokens else ""):
                uid_str = m_uid[0] or m_uid[1]
                if uid_str:
                    uid = int(uid_str)
                    if uid not in member_map:
                        member_obj = ctx.guild.get_member(uid) if ctx.guild and hasattr(ctx.guild, "get_member") else None
                        member_map[uid] = str(getattr(member_obj, "display_name", uid))

            min_sz = int(tourney.get("min_team_size") or tournament_engine.FIXED_TEAM_SIZE)
            max_sz = int(tourney.get("max_team_size") or tournament_engine.FIXED_TEAM_SIZE)
            if len(member_map) < min_sz or len(member_map) > max_sz:
                await ctx.send(
                    f"❌ 本賽制為固定 **{min_sz}** 人隊伍，請標記剛好 {min_sz} 位不同成員（目前 {len(member_map)} 位）。",
                    allowed_mentions=no_mention,
                )
                return

            ordered = sorted(member_map.items(), key=lambda kv: kv[0])
            sub = await asyncio.to_thread(
                tournament_engine.create_submission,
                tournament_id=tid,
                member_ids=[u for u, _ in ordered],
                member_names=[n for _, n in ordered],
                submitter_id=int(ctx.author.id),
                submitter_name=str(getattr(ctx.author, "display_name", ctx.author.id)),
                message_id=int(getattr(getattr(ctx, "message", None), "id", 0) or (tid * 100000 + score_val)),
                channel_id=int(getattr(ctx.channel, "id", 0)),
                message_jump_url=str(getattr(getattr(ctx, "message", None), "jump_url", "") or ""),
                video_evidence="📝 管理員手動補登",
                ai_score=score_val,
                ai_confidence="high",
                ai_raw_note="管理員手動登錄",
            )
            res = await asyncio.to_thread(
                tournament_engine.approve_submission,
                int(sub["id"]),
                final_score=score_val,
                reviewer_id=int(ctx.author.id),
                review_note="管理員手動補登",
            )
            if not res.get("ok"):
                err = res.get("error")
                if err == "cross_team_conflict":
                    conflicts = res.get("conflicts") or []
                    msg = "；".join(f"<@{c['user_id']}> 已登錄於隊伍 #{c['team_id']}" for c in conflicts)
                    await ctx.send(f"🚫 無法補登：違反嚴格禁跨隊規則（{msg}）。", allowed_mentions=no_mention)
                elif err == "invalid_team_size":
                    await ctx.send(
                        f"🚫 無法補登：本賽制固定需 {res.get('min_team_size', 4)} 位成員（目前 {res.get('actual_size', 0)} 位）。",
                        allowed_mentions=no_mention,
                    )
                else:
                    await ctx.send(f"❌ 補登失敗：`{err}`", allowed_mentions=no_mention)
                return
            await ctx.send(
                f"✅ 已手動登錄隊伍 `#{res['team']['id']}` 分數 **{score_val:,} 分**（可用 `/rank` 查看排行）。",
                allowed_mentions=no_mention,
            )
            return

        if act in ("revoke", "撤銷"):
            if not rest.isdigit():
                await ctx.send("❓ 用法：`/tourney revoke submission_id:<投稿編號>`", allowed_mentions=no_mention)
                return
            res = await asyncio.to_thread(
                tournament_engine.revoke_submission,
                int(rest),
                reviewer_id=int(ctx.author.id),
                review_note="管理員指令撤銷",
            )
            if not res.get("ok"):
                await ctx.send(f"❌ 撤銷失敗：`{res.get('error')}`", allowed_mentions=no_mention)
                return
            await ctx.send(
                f"🗑️ 已撤銷投稿 `#{rest}`（該隊重算後最高分：{res.get('best_score', 0):,} 分）。",
                allowed_mentions=no_mention,
            )
            return

        if act in ("dq", "disqualify", "取消資格"):
            tokens = rest.split(None, 1)
            if not tokens or not tokens[0].lstrip("#").isdigit():
                await ctx.send("❓ 用法：`/tourney dq team_id:<隊伍編號> [reason:原因]`", allowed_mentions=no_mention)
                return
            team_id = int(tokens[0].lstrip("#"))
            reason = tokens[1] if len(tokens) > 1 else "管理員取消參賽資格"
            res = await asyncio.to_thread(
                tournament_engine.disqualify_team,
                tid,
                team_id,
                reviewer_id=int(ctx.author.id),
                reason=reason,
            )
            if not res.get("ok"):
                await ctx.send(f"❌ 操作失敗：`{res.get('error')}`", allowed_mentions=no_mention)
                return
            await ctx.send(f"⛔ 已取消隊伍 `#{team_id}` 資格並重算排行榜（已解鎖成員綁定）。", allowed_mentions=no_mention)
            return

        if act in ("awards", "export", "頒獎", "匯出"):
            awards = await asyncio.to_thread(tournament_engine.get_tournament_awards, tid)
            md_txt = tournament_engine.format_awards_markdown(tourney, awards)
            csv_txt = tournament_engine.format_awards_csv(tourney, awards)
            files = [
                discord.File(io.BytesIO(md_txt.encode("utf-8")), filename=f"tournament_{tid}_awards.md"),
                discord.File(io.BytesIO(csv_txt.encode("utf-8-sig")), filename=f"tournament_{tid}_awards.csv"),
            ]
            await ctx.send(
                embed=build_awards_embed(tourney, awards),
                files=files,
                allowed_mentions=no_mention,
            )
            return

        if act in ("close", "end", "封榜", "結算"):
            closed = await asyncio.to_thread(tournament_engine.close_tournament, tid)
            awards = await asyncio.to_thread(tournament_engine.get_tournament_awards, tid)
            md_txt = tournament_engine.format_awards_markdown(closed or tourney, awards)
            csv_txt = tournament_engine.format_awards_csv(closed or tourney, awards)
            files = [
                discord.File(io.BytesIO(md_txt.encode("utf-8")), filename=f"tournament_{tid}_final.md"),
                discord.File(io.BytesIO(csv_txt.encode("utf-8-sig")), filename=f"tournament_{tid}_final.csv"),
            ]
            await ctx.send(
                content=f"🏁 比賽 **{tourney['name']}** (`#{tid}`) 已正式封榜結算！已停止自動收件並產出最終頒獎名單：",
                embed=build_awards_embed(closed or tourney, awards),
                files=files,
                allowed_mentions=no_mention,
            )
            return

        await ctx.send(
            "❓ 未知的 `/tourney` 子指令。可用：`start`、`pending`、`scan`、`manual`、`rename`、`revoke`、`dq`、`awards`、`close`、`status`。",
            allowed_mentions=no_mention,
        )
