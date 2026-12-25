"""Admin/owner review panel View for !wiki pending."""

import asyncio
import inspect
import io
from pathlib import Path
from typing import Any, Callable, Optional

import discord

from cogs.wiki.embeds import (
    _active_pack_display,
    _disable_view_on_timeout,
    _format_diff_preview_block,
    _get_game_wiki_engine,
)
from cogs.wiki.modals import WikiApproveEditModal, WikiRejectReasonModal
from core.access_control import GuardedView
from core.config import is_bot_owner, truncate_embed_text


class WikiPendingReviewView(GuardedView):
    """管理員／擁有者專用的 `!wiki pending` 互動審核面板（含 Git Diff 預覽與一鍵套用）。"""

    def __init__(
        self,
        *,
        submissions: list[dict],
        is_reviewer_fn: Callable[[discord.Interaction], Any],
        initial_sub_id: Optional[int] = None,
        status_filter: str = "pending",
        timeout: float = 300.0,
        bot: Any = None,
        settings: Any = None,
    ):
        super().__init__(timeout=timeout)
        self.submissions = list(submissions[:25])
        self.is_reviewer_fn = is_reviewer_fn
        self.status_filter = status_filter
        self.bot = bot
        self.settings = settings
        self.idx = 0
        if initial_sub_id is not None:
            for i, s in enumerate(self.submissions):
                if int(s.get("id", 0)) == int(initial_sub_id):
                    self.idx = i
                    break
        self.message: Optional[discord.Message] = None
        self._rebuild_items()

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if not await super().interaction_check(interaction):
            return False
        allowed_res = self.is_reviewer_fn(interaction)
        allowed = bool(await allowed_res) if inspect.isawaitable(allowed_res) else bool(allowed_res)
        if not allowed:
            if not interaction.response.is_done():
                _, pack_title = _active_pack_display()
                await interaction.response.send_message(
                    f"🔒 僅限伺服器管理員或 Bot 擁有者可操作【{pack_title}】審核面板。",
                    ephemeral=True,
                )
            return False
        return True

    async def reload_from_db(self) -> None:
        fresh = await asyncio.to_thread(
            _get_game_wiki_engine().list_wiki_pending_submissions,
            self.status_filter,
            25,
        )
        self.submissions = list(fresh[:25])
        if self.idx >= len(self.submissions):
            self.idx = max(0, len(self.submissions) - 1)
        self._rebuild_items()

    def build_embed(self) -> discord.Embed:
        _, pack_title = _active_pack_display()
        if not self.submissions:
            return discord.Embed(
                title=f"📋 {pack_title} Wiki 待審核提案面板",
                description=(
                    "📭 目前沒有待審核的知識庫提案！\n\n"
                    "💡 群友透過 `/wiki add`、`/wiki import`、`/wiki replace` 或圖卡上的 "
                    "**`📝 建議修改 / 勘誤`**、**`➕ 投稿新詞條`** 送出的提案會集中在這裡等待審核。"
                ),
                color=0x2ECC71,
            )

        sub = self.submissions[self.idx]
        act = sub.get("action_type", "add")
        act_label = _get_game_wiki_engine().WIKI_PENDING_ACTION_LABELS.get(act, act)
        submitter_name = sub.get("submitter_name") or "未知成員"
        submitter_id = sub.get("submitter_id") or 0

        meta_lines = [
            f"• **提案編號**：`#{sub['id']}` ｜ **類型**：{act_label} ｜ **投稿者**：{submitter_name} (`{submitter_id}`)",
            f"• **投稿時間**：{sub.get('created_at', '')}",
        ]
        if sub.get("target_entry_id"):
            target_name = sub.get("target_entry_name") or sub["target_entry_id"]
            meta_lines.append(
                f"• **目標條目**：`{sub['target_entry_id']}` 【{target_name}】"
            )
        else:
            meta_lines.append("• **寫入類型**：新增社群補充詞條")
        if sub.get("proposed_title"):
            meta_lines.append(f"• **提案標題**：【{sub['proposed_title']}】")
        if sub.get("proposed_keywords"):
            meta_lines.append(f"• **索引關鍵字**：`{sub['proposed_keywords'][:150]}`")
        if sub.get("reason_or_source"):
            meta_lines.append(f"• **理由／來源**：{sub['reason_or_source']}")
        if sub.get("message_jump_url"):
            meta_lines.append(f"• **原訊息**：[跳轉原討論串／訊息]({sub['message_jump_url']})")

        added = sub.get("added_lines", 0)
        removed = sub.get("removed_lines", 0)
        header = "\n".join(meta_lines)
        budget = max(400, 3600 - len(header) - 45)
        diff_block = _format_diff_preview_block(sub.get("diff_text", ""), max_chars=budget)

        embed = discord.Embed(
            title=f"📋 Wiki 待審提案 #{sub['id']}｜{sub.get('target_entry_name') or sub.get('proposed_title') or act_label}"[:250],
            description=truncate_embed_text(
                f"{header}\n\n📊 **Git Diff 預覽 (`+{added} / -{removed}`)**：\n{diff_block}",
                max_len=3800,
            ),
            color=0xF39C12,
        )
        embed.set_footer(text=f"第 {self.idx + 1} / {len(self.submissions)} 筆待審"[:2000])
        return embed

    def _rebuild_items(self) -> None:
        self.clear_items()
        has_subs = bool(self.submissions)
        if has_subs:
            options: list[discord.SelectOption] = []
            for i, s in enumerate(self.submissions[:25]):
                act = s.get("action_type", "add")
                act_short = {"add": "新增", "import": "匯入", "replace": "勘誤"}.get(act, act)
                subject = s.get("target_entry_name") or s.get("proposed_title") or f"提案 #{s['id']}"
                label = f"#{s['id']} [{act_short}] {subject}"
                if len(label) > 95:
                    label = label[:92] + "..."
                submitter = s.get("submitter_name") or "成員"
                added = s.get("added_lines", 0)
                removed = s.get("removed_lines", 0)
                desc = f"{submitter}｜+{added}/-{removed} 行"
                if s.get("target_entry_id"):
                    desc += f"｜{s['target_entry_id']}"
                if len(desc) > 95:
                    desc = desc[:92] + "..."
                options.append(
                    discord.SelectOption(
                        label=label,
                        description=desc,
                        value=str(i),
                        default=(i == self.idx),
                    )
                )
            select = discord.ui.Select(
                placeholder="選擇要審核的待審提案...",
                min_values=1,
                max_values=1,
                options=options,
                row=0,
            )
            select.callback = self._on_select_sub
            self.add_item(select)

        approve_btn = discord.ui.Button(
            label="✅ 核准生效",
            style=discord.ButtonStyle.success,
            disabled=not has_subs,
            row=1,
        )
        approve_btn.callback = self._on_approve
        self.add_item(approve_btn)

        edit_approve_btn = discord.ui.Button(
            label="✏️ 微調後核准",
            style=discord.ButtonStyle.primary,
            disabled=not has_subs,
            row=1,
        )
        edit_approve_btn.callback = self._on_edit_approve
        self.add_item(edit_approve_btn)

        reject_btn = discord.ui.Button(
            label="❌ 退回",
            style=discord.ButtonStyle.danger,
            disabled=not has_subs,
            row=1,
        )
        reject_btn.callback = self._on_reject
        self.add_item(reject_btn)

        diff_btn = discord.ui.Button(
            label="📄 下載 .diff",
            style=discord.ButtonStyle.secondary,
            disabled=not has_subs,
            row=1,
        )
        diff_btn.callback = self._on_download_diff
        self.add_item(diff_btn)

        refresh_btn = discord.ui.Button(
            label="🔄 重新整理",
            style=discord.ButtonStyle.secondary,
            row=1,
        )
        refresh_btn.callback = self._on_refresh
        self.add_item(refresh_btn)

        path_btn = discord.ui.Button(
            label="🔒 檔案路徑詳情",
            style=discord.ButtonStyle.secondary,
            row=2,
        )
        path_btn.callback = self._on_owner_path_details
        self.add_item(path_btn)

    async def _on_select_sub(self, interaction: discord.Interaction) -> None:
        self.idx = max(0, min(int(interaction.data["values"][0]), max(0, len(self.submissions) - 1)))
        self._rebuild_items()
        await interaction.response.edit_message(embed=self.build_embed(), view=self)

    async def _on_approve(self, interaction: discord.Interaction) -> None:
        if not self.submissions:
            await interaction.response.send_message("📭 目前沒有待審核的提案。", ephemeral=True)
            return
        sub = self.submissions[self.idx]
        reviewer_name = getattr(interaction.user, "display_name", str(interaction.user))
        reviewer_id = getattr(interaction.user, "id", 0) or 0
        deferred = False
        if not interaction.response.is_done():
            await interaction.response.defer(ephemeral=True)
            deferred = True
        try:
            res = await asyncio.to_thread(
                _get_game_wiki_engine().approve_wiki_pending_submission,
                int(sub["id"]),
                reviewer_id=reviewer_id,
                reviewer_name=reviewer_name,
            )
        except Exception as exc:
            err_msg = f"⚠️ 寫入知識庫失敗：{exc}"
            if deferred:
                await interaction.followup.send(err_msg, ephemeral=True)
            else:
                await interaction.response.send_message(err_msg, ephemeral=True)
            return
        if not res.get("success"):
            err_msg = f"⚠️ {res.get('error', '核准失敗。')}"
            if deferred:
                await interaction.followup.send(err_msg, ephemeral=True)
            else:
                await interaction.response.send_message(err_msg, ephemeral=True)
            return

        applied = res.get("applied_entries") or []
        ids_text = "、".join(f"`{e['id']}`" for e in applied[:6]) or "`(已寫入)`"
        await self.reload_from_db()
        if deferred:
            target_msg = self.message or getattr(interaction, "message", None)
            if target_msg is not None and hasattr(target_msg, "edit"):
                try:
                    await target_msg.edit(embed=self.build_embed(), view=self)
                except Exception:
                    pass
            elif hasattr(interaction, "edit_original_response"):
                try:
                    await interaction.edit_original_response(embed=self.build_embed(), view=self)
                except Exception:
                    pass
        else:
            await interaction.response.edit_message(embed=self.build_embed(), view=self)
        await interaction.followup.send(
            f"✅ 已核准提案 `#{sub['id']}` 並寫入熱重載生效：{ids_text}",
            ephemeral=True,
        )

    async def _on_edit_approve(self, interaction: discord.Interaction) -> None:
        if not self.submissions:
            await interaction.response.send_message("📭 目前沒有待審核的提案。", ephemeral=True)
            return
        sub = self.submissions[self.idx]
        await interaction.response.send_modal(WikiApproveEditModal(sub, self))

    async def _on_reject(self, interaction: discord.Interaction) -> None:
        if not self.submissions:
            await interaction.response.send_message("📭 目前沒有待審核的提案。", ephemeral=True)
            return
        sub = self.submissions[self.idx]
        await interaction.response.send_modal(WikiRejectReasonModal(sub, self))

    async def _on_download_diff(self, interaction: discord.Interaction) -> None:
        if not self.submissions:
            await interaction.response.send_message("📭 目前沒有可下載的提案。", ephemeral=True)
            return
        sub = self.submissions[self.idx]
        _, pack_title = _active_pack_display()
        md_report = _get_game_wiki_engine().format_wiki_pending_markdown(
            [sub],
            title=f"{pack_title} Wiki 待審提案 #{sub['id']}",
        )
        buf = io.BytesIO(md_report.encode("utf-8"))
        file_obj = discord.File(buf, filename=f"wiki_pending_{sub['id']}.diff")
        await interaction.response.send_message(
            content=f"📄 提案 `#{sub['id']}` 的完整 Diff 與原文報告：",
            file=file_obj,
            ephemeral=True,
        )

    async def _on_refresh(self, interaction: discord.Interaction) -> None:
        await self.reload_from_db()
        await interaction.response.edit_message(embed=self.build_embed(), view=self)

    async def _on_owner_path_details(self, interaction: discord.Interaction) -> None:
        bot_obj = self.bot or getattr(interaction, "client", None)
        if self.settings is not None:
            is_owner = await is_bot_owner(bot_obj, self.settings, interaction.user)
        else:
            owner_fn = getattr(bot_obj, "is_owner", None)
            is_owner = bool(await owner_fn(interaction.user)) if callable(owner_fn) else False
        if not is_owner:
            await interaction.response.send_message(
                "🔒 僅限機器人擁有者檢視檔案路徑資訊。",
                ephemeral=True,
            )
            return

        paths_info = _get_game_wiki_engine().resolve_wiki_paths()
        entries_dir = Path(paths_info["entries_dir"])
        dir_label = f"{entries_dir.parent.name}/{entries_dir.name}" if entries_dir.name == "wiki" else entries_dir.name
        comm_name = Path(paths_info["community_wiki_path"]).name
        lines = [f"• **社群補充寫入路徑**：`{dir_label}/{comm_name}`"]
        if self.submissions:
            sub = self.submissions[self.idx]
            if sub.get("target_entry_id"):
                src_file = sub.get("target_source_file") or "（未知來源檔）"
                lines.insert(0, f"• **目標條目來源路徑**：`{dir_label}/{src_file}`")
        lines.append("• **離線匯出指令**：`python scripts/export_wiki_pending.py`")
        await interaction.response.send_message("\n".join(lines), ephemeral=True)

    async def on_timeout(self) -> None:
        await _disable_view_on_timeout(self)
