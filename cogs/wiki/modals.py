"""Discord UI Modals for Wiki entry proposals and admin review actions."""

import asyncio
from typing import TYPE_CHECKING, Optional

import discord

from cogs.wiki.embeds import (
    _active_pack_display,
    _get_game_wiki_engine,
    build_wiki_pending_submitted_embed,
)
from engines import safety_guardrail

if TYPE_CHECKING:
    from cogs.wiki.review_views import WikiPendingReviewView


class WikiEditProposalModal(discord.ui.Modal):
    """對既有知識庫條目提出勘誤／補充修改的 Discord 表單。"""

    def __init__(
        self,
        entry: dict,
        enable_safety_guardrail: bool = True,
        enable_japanese_mode: bool = False,
    ):
        entry_name = (entry.get("name_zh") or entry.get("id") or "條目").strip()
        super().__init__(title=f"📝 建議修改：{entry_name}"[:45])
        self.entry = entry
        self.enable_safety_guardrail = enable_safety_guardrail
        self.enable_japanese_mode = enable_japanese_mode

        self.body_input = discord.ui.TextInput(
            label="修改後的條目內容（直接改錯字或補充）",
            style=discord.TextStyle.paragraph,
            default=str(entry.get("body") or "")[:3900],
            max_length=4000,
            required=True,
        )
        self.reason_input = discord.ui.TextInput(
            label="修改理由／佐證來源（選填）",
            style=discord.TextStyle.short,
            placeholder="例：台服已改名、2技冷卻改為 8 秒、附實測心得...",
            max_length=300,
            required=False,
        )
        self.add_item(self.body_input)
        self.add_item(self.reason_input)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        new_body = str(self.body_input.value or "").strip()
        reason = str(self.reason_input.value or "").strip()
        if not new_body:
            await interaction.response.send_message("⚠️ 修改後的條目內容不可為空。", ephemeral=True)
            return
        if new_body == str(self.entry.get("body") or "").strip():
            await interaction.response.send_message("ℹ️ 內容與現行條目完全相同，未送出提案。", ephemeral=True)
            return

        if self.enable_safety_guardrail:
            guard = safety_guardrail.check_prompt_injection(
                f"{new_body}\n{reason}",
                enable_japanese_mode=self.enable_japanese_mode,
            )
            if not guard.allowed:
                await interaction.response.send_message(
                    guard.reply or "⚠️ 內容包含不允許的系統指令語法，無法送出提案。",
                    ephemeral=True,
                )
                return

        submitter_name = getattr(interaction.user, "display_name", str(interaction.user))
        submitter_id = getattr(interaction.user, "id", 0) or 0
        channel_id = getattr(interaction.channel, "id", 0) or 0
        jump_url = getattr(getattr(interaction, "message", None), "jump_url", "") or ""
        try:
            sub = await asyncio.to_thread(
                _get_game_wiki_engine().create_wiki_pending_submission,
                action_type="replace",
                target_entry_id=str(self.entry.get("id") or ""),
                proposed_body=new_body,
                reason_or_source=reason,
                submitter_id=submitter_id,
                submitter_name=submitter_name,
                channel_id=channel_id,
                message_jump_url=jump_url,
            )
        except ValueError as exc:
            await interaction.response.send_message(f"⚠️ {exc}", ephemeral=True)
            return

        await interaction.response.send_message(
            embed=build_wiki_pending_submitted_embed(sub),
            allowed_mentions=discord.AllowedMentions.none(),
        )


class WikiNewEntryModal(discord.ui.Modal):
    """投稿全新知識庫詞條的 Discord 表單。"""

    def __init__(
        self,
        enable_safety_guardrail: bool = True,
        enable_japanese_mode: bool = False,
    ):
        _, pack_title = _active_pack_display()
        super().__init__(title=f"➕ 投稿【{pack_title}】新詞條"[:45])
        self.enable_safety_guardrail = enable_safety_guardrail
        self.enable_japanese_mode = enable_japanese_mode

        self.title_input = discord.ui.TextInput(
            label="詞條名稱／標題",
            style=discord.TextStyle.short,
            placeholder="例：隱藏機制 / 團隊術語",
            max_length=120,
            required=True,
        )
        self.keywords_input = discord.ui.TextInput(
            label="搜尋關鍵字／別名（逗號分隔，選填）",
            style=discord.TextStyle.short,
            placeholder="例：術語, 別名, 英文縮寫",
            max_length=300,
            required=False,
        )
        self.body_input = discord.ui.TextInput(
            label="條目詳細內容",
            style=discord.TextStyle.paragraph,
            placeholder="請描述機制、觸發條件、打法或名詞釋義...",
            max_length=4000,
            required=True,
        )
        self.source_input = discord.ui.TextInput(
            label="資料來源／補充說明（選填）",
            style=discord.TextStyle.short,
            placeholder="例：個人實測、社群攻略整理",
            max_length=300,
            required=False,
        )
        self.add_item(self.title_input)
        self.add_item(self.keywords_input)
        self.add_item(self.body_input)
        self.add_item(self.source_input)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        title = str(self.title_input.value or "").strip()
        keywords = str(self.keywords_input.value or "").strip()
        body = str(self.body_input.value or "").strip()
        source = str(self.source_input.value or "").strip()
        if not title or not body:
            await interaction.response.send_message("⚠️ 詞條名稱與詳細內容皆不可為空。", ephemeral=True)
            return

        if self.enable_safety_guardrail:
            guard = safety_guardrail.check_prompt_injection(
                f"{title}\n{keywords}\n{body}\n{source}",
                enable_japanese_mode=self.enable_japanese_mode,
            )
            if not guard.allowed:
                await interaction.response.send_message(
                    guard.reply or "⚠️ 內容包含不允許的系統指令語法，無法送出提案。",
                    ephemeral=True,
                )
                return

        submitter_name = getattr(interaction.user, "display_name", str(interaction.user))
        submitter_id = getattr(interaction.user, "id", 0) or 0
        channel_id = getattr(interaction.channel, "id", 0) or 0
        jump_url = getattr(getattr(interaction, "message", None), "jump_url", "") or ""
        try:
            sub = await asyncio.to_thread(
                _get_game_wiki_engine().create_wiki_pending_submission,
                action_type="add",
                proposed_title=title,
                proposed_keywords=keywords,
                proposed_body=body,
                reason_or_source=source,
                submitter_id=submitter_id,
                submitter_name=submitter_name,
                channel_id=channel_id,
                message_jump_url=jump_url,
            )
        except ValueError as exc:
            await interaction.response.send_message(f"⚠️ {exc}", ephemeral=True)
            return

        await interaction.response.send_message(
            embed=build_wiki_pending_submitted_embed(sub),
            allowed_mentions=discord.AllowedMentions.none(),
        )


class WikiApproveEditModal(discord.ui.Modal):
    """管理員於審核前微調標題、關鍵字或內文並立即核准生效的表單。"""

    def __init__(self, submission: dict, parent_view: "WikiPendingReviewView"):
        super().__init__(title=f"✏️ 微調並核准提案 #{submission['id']}"[:45])
        self.submission = submission
        self.parent_view = parent_view
        self.is_replace = submission.get("action_type") == "replace"

        self.title_input: Optional[discord.ui.TextInput] = None
        self.keywords_input: Optional[discord.ui.TextInput] = None
        if not self.is_replace:
            self.title_input = discord.ui.TextInput(
                label="詞條名稱／標題（留空則依內容自動解析）",
                style=discord.TextStyle.short,
                default=str(submission.get("proposed_title") or "")[:120],
                max_length=120,
                required=False,
            )
            self.keywords_input = discord.ui.TextInput(
                label="索引關鍵字（逗號分隔，選填）",
                style=discord.TextStyle.short,
                default=str(submission.get("proposed_keywords") or "")[:300],
                max_length=300,
                required=False,
            )
            self.add_item(self.title_input)
            self.add_item(self.keywords_input)

        self.body_input = discord.ui.TextInput(
            label="核准寫入之條目內容",
            style=discord.TextStyle.paragraph,
            default=str(submission.get("proposed_body") or "")[:3900],
            max_length=4000,
            required=True,
        )
        self.note_input = discord.ui.TextInput(
            label="審核備註（選填）",
            style=discord.TextStyle.short,
            max_length=300,
            required=False,
        )
        self.add_item(self.body_input)
        self.add_item(self.note_input)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        final_body = str(self.body_input.value or "").strip()
        final_title = str(self.title_input.value or "").strip() if self.title_input else None
        final_keywords = str(self.keywords_input.value or "").strip() if self.keywords_input else None
        note = str(self.note_input.value or "").strip()
        reviewer_name = getattr(interaction.user, "display_name", str(interaction.user))
        reviewer_id = getattr(interaction.user, "id", 0) or 0

        res = await asyncio.to_thread(
            _get_game_wiki_engine().approve_wiki_pending_submission,
            int(self.submission["id"]),
            reviewer_id=reviewer_id,
            reviewer_name=reviewer_name,
            review_note=note,
            override_body=final_body,
            override_title=final_title,
            override_keywords=final_keywords,
        )
        if not res.get("success"):
            await interaction.response.send_message(f"⚠️ {res.get('error', '核准失敗。')}", ephemeral=True)
            return

        applied = res.get("applied_entries") or []
        ids_text = "、".join(f"`{e['id']}`" for e in applied[:6]) or "`(已寫入)`"
        await self.parent_view.reload_from_db()
        if self.parent_view.message is not None:
            try:
                await self.parent_view.message.edit(embed=self.parent_view.build_embed(), view=self.parent_view)
            except Exception:
                pass
        await interaction.response.send_message(
            f"✅ 已微調並核准提案 `#{self.submission['id']}`，寫入並熱重載生效：{ids_text}",
            ephemeral=True,
        )


class WikiRejectReasonModal(discord.ui.Modal):
    """管理員退回待審提案並填寫退回原因的確認表單。"""

    def __init__(self, submission: dict, parent_view: "WikiPendingReviewView"):
        super().__init__(title=f"❌ 退回提案 #{submission['id']}"[:45])
        self.submission = submission
        self.parent_view = parent_view
        self.reason_input = discord.ui.TextInput(
            label="退回原因／審核備註（選填）",
            style=discord.TextStyle.short,
            placeholder="例：重複條目、資訊與現行版本不符、待補來源...",
            max_length=300,
            required=False,
        )
        self.add_item(self.reason_input)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        note = str(self.reason_input.value or "").strip()
        reviewer_name = getattr(interaction.user, "display_name", str(interaction.user))
        reviewer_id = getattr(interaction.user, "id", 0) or 0
        updated = await asyncio.to_thread(
            _get_game_wiki_engine().update_wiki_pending_status,
            int(self.submission["id"]),
            "rejected",
            reviewer_id=reviewer_id,
            reviewer_name=reviewer_name,
            review_note=note,
        )
        if updated is None:
            await interaction.response.send_message("⚠️ 找不到此提案，可能已被其他人處理。", ephemeral=True)
            return

        await self.parent_view.reload_from_db()
        if self.parent_view.message is not None:
            try:
                await self.parent_view.message.edit(embed=self.parent_view.build_embed(), view=self.parent_view)
            except Exception:
                pass
        note_suffix = f"（備註：{note}）" if note else ""
        await interaction.response.send_message(
            f"❌ 已退回提案 `#{self.submission['id']}`{note_suffix}",
            ephemeral=True,
        )
