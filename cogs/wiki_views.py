"""Interactive UI Views and Embed builders for the Game/Community Wiki (!wiki)."""

import asyncio
import inspect
import io
from pathlib import Path
from typing import Any, Callable, Optional

import discord

from core.access_control import GuardedView
from core.chat_pipeline import dispatch_wiki_images
from core.config import is_bot_owner, truncate_embed_text
from engines import game_wiki_engine, safety_guardrail


def _active_pack_display() -> tuple[str, str]:
    pack = game_wiki_engine.get_active_wiki_pack()
    icon = str(pack.get("icon") or "📚").strip() or "📚"
    title = str(pack.get("display_title") or pack.get("pack_name") or "社群知識庫").strip() or "社群知識庫"
    return icon, title


def _is_contextual_header_line(line: str) -> bool:
    s = line.strip()
    return s.startswith("【") and "]" in s and "】" in s


def _safe_codeblock_content(text: str) -> str:
    """避免提案內容或 Diff 內含反引號圍欄而提早截斷 Discord Markdown 程式碼區塊。"""
    return str(text or "").replace("```", "'''")


async def _disable_view_on_timeout(view: discord.ui.View) -> None:
    """停用逾時 `!wiki` 互動面板上的元件，避免舊訊息按鈕殘留。"""
    for child in view.children:
        if hasattr(child, "disabled"):
            child.disabled = True
    msg = getattr(view, "message", None)
    if msg is not None:
        try:
            await msg.edit(view=view)
        except Exception:
            pass


def _split_long_text_pages(text: str, page_size: int = 3200) -> list[str]:
    """將長篇知識卡全文依換行邊界切分為不超過 Discord Embed 上限的多頁內容。"""
    cleaned = (text or "").strip()
    if not cleaned:
        return [""]
    if len(cleaned) <= page_size:
        return [cleaned]

    pages: list[str] = []
    current_lines: list[str] = []
    current_len = 0
    for line in cleaned.splitlines():
        add_len = len(line) + (1 if current_lines else 0)
        if current_len + add_len > page_size and current_lines:
            pages.append("\n".join(current_lines))
            current_lines = []
            current_len = 0
        while len(line) > page_size:
            pages.append(line[:page_size])
            line = line[page_size:]
        if line or not current_lines:
            current_lines.append(line)
            current_len += len(line) + (1 if len(current_lines) > 1 else 0)
    if current_lines:
        pages.append("\n".join(current_lines))
    return pages or [cleaned[:page_size]]


def _build_wiki_entry_embed(
    *,
    query: str,
    entries: list[dict],
    idx: int,
    focused_snippets: dict[str, tuple[str, bool]],
    dynamic_notes: list[str],
    expanded_full: bool = False,
    full_subpage: int = 0,
    is_suggestion_mode: bool = False,
    related_ids: Optional[set[str]] = None,
) -> discord.Embed:
    """建構單筆聚焦顯示的 `!wiki` 查詢結果 Embed（含摘要/全文切換與相符總覽）。"""
    entry = entries[idx]
    is_rel = bool(related_ids and entry["id"] in related_ids)
    full_body = (entry.get("body") or "").strip()
    excerpt_body, was_focused = focused_snippets.get(entry["id"], (full_body, False))

    if expanded_full and was_focused:
        pages = _split_long_text_pages(full_body, page_size=3200)
        sub_idx = max(0, min(full_subpage, len(pages) - 1))
        body_text = pages[sub_idx]
        if len(pages) > 1:
            body_text += f"\n\n*(📖 全文第 {sub_idx + 1}/{len(pages)} 頁)*"
    else:
        body_text = excerpt_body

    desc_parts: list[str] = []
    if is_suggestion_mode and idx == 0:
        desc_parts.append(
            f"💡 查無與「`{query[:30]}`」完全相符的條目，以下為最相近的建議條目（可用下方選單或翻頁切換）："
        )
    if idx == 0 and dynamic_notes:
        notes_joined = "\n\n".join(dynamic_notes)
        if len(notes_joined) > 900:
            notes_joined = notes_joined[:897] + "..."
        desc_parts.append(notes_joined)

    desc_parts.append(body_text)

    guide_url = str(entry.get("guide_url") or "").strip()
    if guide_url and guide_url not in body_text:
        desc_parts.append(f"📍 **站內圖文攻略導覽**：{guide_url}")

    res_lines: list[str] = []
    seen_urls: set[str] = {guide_url} if guide_url else set()
    for raw_link in entry.get("resource_links") or []:
        lbl, u = game_wiki_engine.parse_resource_link(raw_link)
        if not u or u in seen_urls or u in body_text:
            continue
        seen_urls.add(u)
        safe_label = lbl.replace("[", "［").replace("]", "］")
        res_lines.append(f"• [{safe_label}]({u})")
        if len(res_lines) >= 8:
            break
    if res_lines:
        desc_parts.append("🔗 **攻略影片與文章導覽**：\n" + "\n".join(res_lines))

    if is_suggestion_mode:
        prefix = "💡 相似推薦"
        color = 0xF39C12
    elif is_rel:
        prefix = "🔗 延伸關聯"
        color = 0x9B59B6
    else:
        _, pack_title = _active_pack_display()
        prefix = f"🔍 {pack_title}查詢"
        color = 0x3498DB

    entry_title = (entry.get("name_zh") or entry["id"]).strip()
    embed_title = f"{prefix}：{query[:30]}｜{entry_title}"
    if len(embed_title) > 250:
        embed_title = embed_title[:247] + "..."

    embed = discord.Embed(
        title=embed_title,
        description=truncate_embed_text("\n\n".join(p for p in desc_parts if p), max_len=3800),
        color=color,
    )

    if len(entries) > 1:
        total = len(entries)
        if total <= 8:
            indices_to_show = list(range(total))
        else:
            start = max(0, idx - 3)
            end = min(total, start + 7)
            start = max(0, end - 7)
            indices_to_show = list(range(start, end))

        list_lines: list[str] = []
        if indices_to_show[0] > 0:
            list_lines.append(f"…（前面尚有 {indices_to_show[0]} 筆）")
        for i in indices_to_show:
            item = entries[i]
            pointer = "👉 " if i == idx else ""
            rel_tag = "🔗 " if (related_ids and item["id"] in related_ids) else ""
            item_name = (item.get("name_zh") or item["id"]).strip()
            if len(item_name) > 52:
                item_name = item_name[:49] + "..."
            line = f"{pointer}**{i + 1}.** {rel_tag}{item_name} (`{item['id']}`)"
            if sum(len(x) + 1 for x in list_lines) + len(line) > 960:
                break
            list_lines.append(line)
        if indices_to_show[-1] < total - 1:
            rem = total - 1 - indices_to_show[-1]
            tail = f"…（後面尚有 {rem} 筆）"
            if sum(len(x) + 1 for x in list_lines) + len(tail) <= 1000:
                list_lines.append(tail)

        embed.add_field(
            name=f"📋 相符條目總覽（共 {total} 筆，可用下方按鈕/選單切換）",
            value="\n".join(list_lines)[:1020],
            inline=False,
        )

    src = entry.get("source") or entry.get("source_file") or "本地知識庫"
    upd = entry.get("updated_at") or "基礎庫"
    fresh_tag = "（隨改版變動）" if entry.get("freshness") == "volatile" else ""
    footer_text = f"第 {idx + 1} / {len(entries)} 筆 ｜ ID: {entry['id']} ｜ 📂 {src} ｜ 📅 {upd}{fresh_tag}"
    embed.set_footer(text=footer_text[:2000])
    return embed


def _resolve_browse_categories() -> list[tuple[str, str, int]]:
    """取得可瀏覽之知識庫分類與各分類有效條目數量。"""
    stats = game_wiki_engine.get_wiki_stats()
    by_cat = stats.get("by_category", {})
    cat_labels = game_wiki_engine.get_category_labels()
    result: list[tuple[str, str, int]] = []
    for cat_key, label in cat_labels.items():
        cnt = by_cat.get(cat_key, 0)
        if cnt > 0 or cat_key == "community_contrib":
            result.append((cat_key, label, cnt))
    return result


def build_wiki_overview_embed(stats: dict) -> discord.Embed:
    """Build the main `!wiki` statistics & usage overview Embed."""
    icon, pack_title = _active_pack_display()
    cat_labels = game_wiki_engine.get_category_labels()
    cat_lines = []
    for cat_key, label in cat_labels.items():
        cnt = stats["by_category"].get(cat_key, 0)
        if cnt > 0 or cat_key == "community_contrib":
            cat_lines.append(f"• **{label}**：共 **{cnt}** 筆")
    return discord.Embed(
        title=f"{icon} {pack_title}",
        description=truncate_embed_text(
            f"目前共收錄 **{stats['total']}** 筆資料：\n\n"
            + "\n".join(cat_lines)
            + "\n\n🔍 **查詢與目錄用法**：\n"
            "• `!wiki <關鍵字>`（精準查機制、術語、角色與攻略導覽，長表可切換全文）\n"
            "• `!wiki 目錄` / `!wiki 指南` / `!wiki 黑話`（或點下方選單直接瀏覽各分類目錄）\n\n"
            "📥 **群友補充／勘誤知識庫方式**：\n"
            "• **按鈕表單投稿**：點下方 **`➕ 投稿新詞條`**，或在查詢結果頁點 **`📝 建議修改 / 勘誤`** 直接編修既有內容\n"
            "• **單筆新增**：`!wiki add 關鍵字1, 關鍵字2 | 條目內容說明`\n"
            "• **批次貼文或傳檔**：輸入 `!wiki import [主題名稱]` 換行貼上長文，或直接**夾帶 `.txt` / `.md` 檔案上傳**！\n"
            "• **改版勘誤**：`!wiki replace <ID或關鍵字> | <新內容>`\n"
            "• **審核與管理**：`!wiki pending`（管理員開啟待審 Diff 面板）、`!wiki list`、`!wiki del <編號>`",
            max_len=3800,
        ),
        color=0x2ECC71,
    )


def build_wiki_list_embed(contribs: list[dict]) -> discord.Embed:
    """Build the `!wiki list` community contributions Embed."""
    _, pack_title = _active_pack_display()
    lines = []
    for item in contribs[-25:]:
        kws_preview = "、".join(item.get("keywords", [])[:5])
        body_lines = [ln for ln in item.get("body", "").splitlines() if not _is_contextual_header_line(ln)]
        joined_body = " ".join(body_lines)
        preview = joined_body[:80] + ("..." if len(joined_body) > 80 else "")
        lines.append(f"• **`{item['id']}`** 【{item['name_zh']}】（關鍵字：`{kws_preview}`）\n  └ {preview}")
    embed = discord.Embed(
        title=f"📥 群友補充【{pack_title}】清單（共 {len(contribs)} 筆）",
        description=truncate_embed_text("\n".join(lines)),
        color=0x2ECC71,
    )
    embed.set_footer(text="💡 如需刪除特定補充條目，請輸入 !wiki del <編號>（例如 !wiki del contrib_1）")
    return embed


def build_wiki_replace_embed(replaced_entry: dict, new_entry: dict) -> discord.Embed:
    """Build the `!wiki replace` hotfix confirmation Embed."""
    _, pack_title = _active_pack_display()
    kws_str = "、".join(new_entry.get("keywords", [])[:7])
    embed = discord.Embed(
        title=f"🔄 已完成【{pack_title}】條目勘誤覆寫！",
        description=truncate_embed_text(
            f"• **已覆寫並隱藏舊條目**：`{replaced_entry['id']}` 【{replaced_entry['name_zh']}】\n"
            f"• **生效中新條目**：`{new_entry['id']}` 【{new_entry['name_zh']}】\n"
            f"• **繼承與索引詞**：`{kws_str}`\n"
            f"• **整理基準日期**：{new_entry.get('updated_at', '')}\n\n"
            "⚡ 後續查詢與回覆將優先採用新條目內容。"
        ),
        color=0xF39C12,
    )
    embed.set_footer(text=f"💡 若要撤銷此覆寫並還原舊條目，請輸入 !wiki del {new_entry['id']}")
    return embed


def build_wiki_import_result_embed(added: list[dict], total_count: int) -> discord.Embed:
    """Build the `!wiki add` / `!wiki import` confirmation Embed."""
    _, pack_title = _active_pack_display()
    preview_lines = []
    for item in added[:8]:
        kws_str = "、".join(item["keywords"][:7])
        preview_lines.append(f"• **`{item['id']}`** 【{item['name_zh']}】（索引詞：`{kws_str}`）")
    if len(added) > 8:
        preview_lines.append(f"…以及其他 {len(added) - 8} 筆條目")

    embed = discord.Embed(
        title=f"✅ 成功補充 {len(added)} 筆【{pack_title}】資料！",
        description=truncate_embed_text(
            "已寫入本地知識庫並完成熱重載，現在直接問機器人或用 `!wiki` 都查得到囉：\n\n"
            + "\n".join(preview_lines)
            + f"\n\n📚 目前【{pack_title}】總收錄數：**{total_count}** 筆",
            max_len=3800,
        ),
        color=0x2ECC71,
    )
    embed.set_footer(text="💡 輸入 !wiki list 可檢視所有群友補充條目；輸入 !wiki del <編號> 可刪除誤植條目。")
    return embed


def build_wiki_disambiguation_embed(query: str, dynamic_notes: list[str]) -> discord.Embed:
    """Build the disambiguation Embed when search yields dynamic notes without entries."""
    _, pack_title = _active_pack_display()
    return discord.Embed(
        title=f"🔀 {pack_title}查詢消歧義：{query[:50]}",
        description=truncate_embed_text("\n\n".join(dynamic_notes), max_len=3800),
        color=0xF39C12,
    )


def build_wiki_empty_search_embed(query: str) -> discord.Embed:
    """Build the empty search fallback Embed."""
    _, pack_title = _active_pack_display()
    return discord.Embed(
        title=f"🔍 {pack_title}查詢：{query[:50]}",
        description=truncate_embed_text(
            f"目前【{pack_title}】尚未收錄與「**{query}**」相符的條目。\n\n"
            "💡 **你可以這樣試試**：\n"
            "• 縮短關鍵字或改用英文／外文縮寫重新查詢\n"
            "• 輸入 `!wiki 目錄` 或使用下方分類選單瀏覽全部已收錄資料\n"
            "• 點下方 **`➕ 投稿新詞條`** 或使用 `!wiki add <關鍵字> | <內容>` 補充此條目",
            max_len=3800,
        ),
        color=0x95A5A6,
    )


def _format_diff_preview_block(diff_text: str, max_chars: int = 2400) -> str:
    cleaned = _safe_codeblock_content((diff_text or "").strip())
    if not cleaned:
        return "*(無文字差異)*"
    if len(cleaned) > max_chars:
        cleaned = cleaned[:max_chars] + "\n... (完整差異請至審核面板下載 .diff 或用 CLI 匯出)"
    return f"```diff\n{cleaned}\n```"


def build_wiki_pending_submitted_embed(sub: dict) -> discord.Embed:
    """Build confirmation Embed when a wiki addition/edit is queued for review."""
    act = sub.get("action_type", "add")
    act_label = game_wiki_engine.WIKI_PENDING_ACTION_LABELS.get(act, act)
    lines = [
        f"• **提案編號**：`#{sub['id']}` ｜ **類型**：{act_label}",
        "• **審核狀態**：🟡 待審核（未寫入正式資料庫）",
    ]
    if sub.get("target_entry_id"):
        target_name = sub.get("target_entry_name") or sub["target_entry_id"]
        lines.append(f"• **目標條目**：`{sub['target_entry_id']}` 【{target_name}】")
    elif sub.get("proposed_title"):
        lines.append(f"• **詞條標題**：【{sub['proposed_title']}】")
    if sub.get("proposed_keywords"):
        lines.append(f"• **索引關鍵字**：`{sub['proposed_keywords'][:150]}`")
    if sub.get("reason_or_source"):
        lines.append(f"• **理由／來源**：{sub['reason_or_source']}")

    added = sub.get("added_lines", 0)
    removed = sub.get("removed_lines", 0)
    header = "\n".join(lines)
    budget = max(400, 3700 - len(header) - 40)
    diff_block = _format_diff_preview_block(sub.get("diff_text", ""), max_chars=budget)
    desc = truncate_embed_text(
        f"{header}\n\n📊 **變更預覽 (`+{added} / -{removed}`)**：\n{diff_block}",
        max_len=3800,
    )
    embed = discord.Embed(
        title=f"📥 已送出知識庫待審提案 #{sub['id']}",
        description=desc,
        color=0xF39C12,
    )
    embed.set_footer(text=f"💡 管理員／擁有者可輸入 !wiki pending 審核，或執行 !wiki pending approve {sub['id']} 一鍵生效。")
    return embed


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
                game_wiki_engine.create_wiki_pending_submission,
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
                game_wiki_engine.create_wiki_pending_submission,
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


class WikiImagePickerView(GuardedView):
    """Epemeral dropdown picker for citing one of multiple curated wiki images on an entry."""

    def __init__(self, images: list[dict], *, timeout: float = 120.0) -> None:
        super().__init__(timeout=timeout)
        self.images = list(images[:25])
        options: list[discord.SelectOption] = []
        for i, img in enumerate(self.images):
            title = str(img.get("title") or "攻略圖").strip()
            label = f"{i + 1}. {title}"[:95]
            author = str(img.get("source_author") or "?").strip()
            detail = str(img.get("note") or img.get("source_channel_name") or img.get("source_label") or "").strip()
            desc = (f"來源：{author}｜{detail}" if detail else f"來源：{author}")[:95]
            options.append(
                discord.SelectOption(
                    label=label,
                    description=desc,
                    value=str(i),
                )
            )
        if options:
            select = discord.ui.Select(
                placeholder="選擇要引用到頻道的攻略圖...",
                min_values=1,
                max_values=1,
                options=options,
            )
            select.callback = self._on_select_image
            self.add_item(select)

    async def _on_select_image(self, interaction: discord.Interaction) -> None:
        idx = int(interaction.data["values"][0])
        if idx < 0 or idx >= len(self.images):
            await interaction.response.send_message("⚠️ 找不到選取的攻略圖。", ephemeral=True)
            return
        chosen = self.images[idx]
        await interaction.response.defer(ephemeral=True)
        await dispatch_wiki_images(interaction.channel, [chosen])
        await interaction.followup.send(
            f"✅ 已於頻道引用攻略圖「{chosen['title']}」並標註出處。",
            ephemeral=True,
        )


class WikiSearchView(GuardedView):
    """支援條目下拉切換、上一筆/下一筆翻頁、長表重點/全文切換的互動式 `!wiki` 檢視器。"""

    def __init__(
        self,
        *,
        query: str,
        entries: list[dict],
        focused_snippets: dict[str, tuple[str, bool]],
        dynamic_notes: Optional[list[str]] = None,
        related_ids: Optional[set[str]] = None,
        is_suggestion_mode: bool = False,
        initial_idx: int = 0,
        timeout: float = 180.0,
        enable_safety_guardrail: bool = True,
        enable_japanese_mode: bool = False,
    ):
        super().__init__(timeout=timeout)
        self.query = query
        self.entries = entries[:25]
        self.focused_snippets = focused_snippets
        self.dynamic_notes = dynamic_notes or []
        self.related_ids = related_ids or set()
        self.is_suggestion_mode = is_suggestion_mode
        self.idx = max(0, min(initial_idx, max(0, len(self.entries) - 1)))
        self.expanded_full = False
        self.full_subpage = 0
        self.enable_safety_guardrail = enable_safety_guardrail
        self.enable_japanese_mode = enable_japanese_mode
        self.message: Optional[discord.Message] = None
        self._rebuild_items()

    def build_embed(self) -> discord.Embed:
        return _build_wiki_entry_embed(
            query=self.query,
            entries=self.entries,
            idx=self.idx,
            focused_snippets=self.focused_snippets,
            dynamic_notes=self.dynamic_notes,
            expanded_full=self.expanded_full,
            full_subpage=self.full_subpage,
            is_suggestion_mode=self.is_suggestion_mode,
            related_ids=self.related_ids,
        )

    def _current_was_focused(self) -> tuple[bool, int]:
        entry = self.entries[self.idx]
        full_body = (entry.get("body") or "").strip()
        _, was_focused = self.focused_snippets.get(entry["id"], (full_body, False))
        pages = _split_long_text_pages(full_body, page_size=3200) if was_focused else [full_body]
        return was_focused, len(pages)

    def _rebuild_items(self) -> None:
        self.clear_items()
        if not self.entries:
            return

        if len(self.entries) > 1:
            options: list[discord.SelectOption] = []
            for i, e in enumerate(self.entries[:25]):
                rel_prefix = "🔗 " if e["id"] in self.related_ids else ""
                name = (e.get("name_zh") or e["id"]).strip()
                label = f"{rel_prefix}{i + 1}. {name}"
                if len(label) > 95:
                    label = label[:92] + "..."
                cat_label = e.get("category_label") or e.get("category") or ""
                desc = f"{cat_label}｜ID: {e['id']}"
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
                placeholder="快速切換相符條目...",
                min_values=1,
                max_values=1,
                options=options,
                row=0,
            )
            select.callback = self._on_select_entry
            self.add_item(select)

            prev_btn = discord.ui.Button(
                label="◀️ 上一筆",
                style=discord.ButtonStyle.secondary,
                disabled=(self.idx <= 0),
                row=1,
            )
            prev_btn.callback = self._on_prev
            self.add_item(prev_btn)

            counter_btn = discord.ui.Button(
                label=f"第 {self.idx + 1} / {len(self.entries)} 筆",
                style=discord.ButtonStyle.secondary,
                disabled=True,
                row=1,
            )
            self.add_item(counter_btn)

            next_btn = discord.ui.Button(
                label="下一筆 ▶️",
                style=discord.ButtonStyle.secondary,
                disabled=(self.idx >= len(self.entries) - 1),
                row=1,
            )
            next_btn.callback = self._on_next
            self.add_item(next_btn)

        was_focused, total_full_pages = self._current_was_focused()
        if was_focused:
            toggle_btn = discord.ui.Button(
                label="🔎 只看重點" if self.expanded_full else "📖 展開全文",
                style=discord.ButtonStyle.primary,
                row=1,
            )
            toggle_btn.callback = self._on_toggle_full
            self.add_item(toggle_btn)

            if self.expanded_full and total_full_pages > 1:
                sub_prev = discord.ui.Button(
                    label="⬅️ 全文上頁",
                    style=discord.ButtonStyle.secondary,
                    disabled=(self.full_subpage <= 0),
                    row=2,
                )
                sub_prev.callback = self._on_full_prev
                self.add_item(sub_prev)

                sub_next = discord.ui.Button(
                    label="全文下頁 ➡️",
                    style=discord.ButtonStyle.secondary,
                    disabled=(self.full_subpage >= total_full_pages - 1),
                    row=2,
                )
                sub_next.callback = self._on_full_next
                self.add_item(sub_next)

        edit_btn = discord.ui.Button(
            label="📝 建議修改 / 勘誤",
            style=discord.ButtonStyle.secondary,
            row=3,
        )
        edit_btn.callback = self._on_propose_edit
        self.add_item(edit_btn)

        current_entry = self.entries[self.idx]
        entry_images = game_wiki_engine.get_wiki_images_for_entry(current_entry["id"])
        if entry_images:
            cite_btn = discord.ui.Button(
                label=f"🖼️ 引用攻略圖 ({len(entry_images)})",
                style=discord.ButtonStyle.primary,
                row=3,
            )
            cite_btn.callback = self._on_cite_images
            self.add_item(cite_btn)

    async def _refresh(self, interaction: discord.Interaction) -> None:
        self._rebuild_items()
        await interaction.response.edit_message(embed=self.build_embed(), view=self)

    async def _on_select_entry(self, interaction: discord.Interaction) -> None:
        self.idx = int(interaction.data["values"][0])
        self.expanded_full = False
        self.full_subpage = 0
        await self._refresh(interaction)

    async def _on_prev(self, interaction: discord.Interaction) -> None:
        if self.idx > 0:
            self.idx -= 1
            self.expanded_full = False
            self.full_subpage = 0
        await self._refresh(interaction)

    async def _on_next(self, interaction: discord.Interaction) -> None:
        if self.idx < len(self.entries) - 1:
            self.idx += 1
            self.expanded_full = False
            self.full_subpage = 0
        await self._refresh(interaction)

    async def _on_toggle_full(self, interaction: discord.Interaction) -> None:
        self.expanded_full = not self.expanded_full
        self.full_subpage = 0
        await self._refresh(interaction)

    async def _on_full_prev(self, interaction: discord.Interaction) -> None:
        if self.full_subpage > 0:
            self.full_subpage -= 1
        await self._refresh(interaction)

    async def _on_full_next(self, interaction: discord.Interaction) -> None:
        _, total_full_pages = self._current_was_focused()
        if self.full_subpage < total_full_pages - 1:
            self.full_subpage += 1
        await self._refresh(interaction)

    async def _on_propose_edit(self, interaction: discord.Interaction) -> None:
        if not self.entries:
            await interaction.response.send_message("⚠️ 目前沒有可修改的條目。", ephemeral=True)
            return
        entry = self.entries[self.idx]
        modal = WikiEditProposalModal(
            entry,
            enable_safety_guardrail=self.enable_safety_guardrail,
            enable_japanese_mode=self.enable_japanese_mode,
        )
        await interaction.response.send_modal(modal)

    async def _on_cite_images(self, interaction: discord.Interaction) -> None:
        if not self.entries:
            await interaction.response.send_message("⚠️ 目前沒有可引用的條目。", ephemeral=True)
            return
        entry = self.entries[self.idx]
        entry_images = game_wiki_engine.get_wiki_images_for_entry(entry["id"])
        if not entry_images:
            await interaction.response.send_message("⚠️ 此條目目前沒有可引用的攻略圖。", ephemeral=True)
            return
        if len(entry_images) == 1:
            await interaction.response.defer(ephemeral=True)
            await dispatch_wiki_images(interaction.channel, [entry_images[0]])
            await interaction.followup.send(
                "✅ 已於頻道引用該攻略圖並標註出處。",
                ephemeral=True,
            )
            return
        picker = WikiImagePickerView(entry_images)
        await interaction.response.send_message(
            "請選擇要引用到頻道的攻略圖（將自動附上來源出處）：",
            view=picker,
            ephemeral=True,
        )

    async def on_timeout(self) -> None:
        await _disable_view_on_timeout(self)


class WikiBrowseView(GuardedView):
    """知識庫分類目錄瀏覽器（支援分類切換、分頁與點選直開條目卡片）。"""

    def __init__(
        self,
        *,
        category_key: str = "",
        page: int = 0,
        per_page: int = 10,
        timeout: float = 180.0,
        categories: Optional[list[tuple[str, str, int]]] = None,
        entries: Optional[list[dict]] = None,
        enable_safety_guardrail: bool = True,
        enable_japanese_mode: bool = False,
    ):
        super().__init__(timeout=timeout)
        self.per_page = per_page
        self.categories = categories if categories is not None else _resolve_browse_categories()
        valid_keys = {k for k, _, _ in self.categories}
        if category_key not in valid_keys and self.categories:
            category_key = self.categories[0][0]
        self.category_key = category_key
        self._entries: Optional[list[dict]] = entries
        self.page = max(0, page)
        self.enable_safety_guardrail = enable_safety_guardrail
        self.enable_japanese_mode = enable_japanese_mode
        self.message: Optional[discord.Message] = None
        self._rebuild_items()

    @classmethod
    async def create(
        cls,
        *,
        category_key: str = "",
        page: int = 0,
        per_page: int = 10,
        timeout: float = 180.0,
        enable_safety_guardrail: bool = True,
        enable_japanese_mode: bool = False,
    ) -> "WikiBrowseView":
        categories = await asyncio.to_thread(_resolve_browse_categories)
        valid_keys = {k for k, _, _ in categories}
        if category_key not in valid_keys and categories:
            category_key = categories[0][0]
        entries = await asyncio.to_thread(game_wiki_engine.list_wiki_entries_by_category, category_key)
        return cls(
            category_key=category_key,
            page=page,
            per_page=per_page,
            timeout=timeout,
            categories=categories,
            entries=entries,
            enable_safety_guardrail=enable_safety_guardrail,
            enable_japanese_mode=enable_japanese_mode,
        )

    async def _reload_entries(self) -> None:
        self._entries = await asyncio.to_thread(game_wiki_engine.list_wiki_entries_by_category, self.category_key)

    def _current_entries(self) -> list[dict]:
        if self._entries is None:
            self._entries = game_wiki_engine.list_wiki_entries_by_category(self.category_key)
        return self._entries

    def _current_page_entries(self, entries: list[dict]) -> tuple[list[dict], int, int]:
        total_pages = max(1, (len(entries) + self.per_page - 1) // self.per_page)
        safe_page = max(0, min(self.page, total_pages - 1))
        self.page = safe_page
        start = safe_page * self.per_page
        return entries[start : start + self.per_page], safe_page, total_pages

    def build_embed(self) -> discord.Embed:
        entries = self._current_entries()
        page_entries, safe_page, total_pages = self._current_page_entries(entries)
        cat_labels = game_wiki_engine.get_category_labels()
        cat_label = cat_labels.get(self.category_key, self.category_key)
        _, pack_title = _active_pack_display()

        if not entries:
            desc = f"📭「**{cat_label}**」分類目前尚無有效條目。"
        else:
            lines: list[str] = []
            start_num = safe_page * self.per_page + 1
            for offset, e in enumerate(page_entries):
                num = start_num + offset
                name = (e.get("name_zh") or e["id"]).strip()
                if len(name) > 55:
                    name = name[:52] + "..."
                body_lines = [
                    ln.strip()
                    for ln in (e.get("body") or "").splitlines()
                    if ln.strip() and not _is_contextual_header_line(ln)
                ]
                preview = " ".join(body_lines)
                if len(preview) > 55:
                    preview = preview[:52] + "..."
                lines.append(f"**{num}.** 【{name}】 (`{e['id']}`)\n  └ {preview}")
            desc = truncate_embed_text("\n".join(lines), max_len=3800)

        embed = discord.Embed(
            title=f"📚 {pack_title}目錄 — {cat_label}",
            description=desc,
            color=0x2ECC71,
        )
        embed.set_footer(
            text=f"第 {safe_page + 1} / {total_pages} 頁（本分類共 {len(entries)} 筆）｜可於下方選單直接開啟條目"
        )
        return embed

    def _rebuild_items(self) -> None:
        self.clear_items()
        if self.categories:
            cat_options = [
                discord.SelectOption(
                    label=f"{label} ({cnt} 筆)"[:95],
                    value=cat_key,
                    default=(cat_key == self.category_key),
                )
                for cat_key, label, cnt in self.categories[:25]
            ]
            cat_select = discord.ui.Select(
                placeholder="📂 切換知識庫分類...",
                min_values=1,
                max_values=1,
                options=cat_options,
                row=0,
            )
            cat_select.callback = self._on_select_category
            self.add_item(cat_select)

        entries = self._current_entries()
        page_entries, safe_page, total_pages = self._current_page_entries(entries)

        if page_entries:
            start_num = safe_page * self.per_page + 1
            entry_options: list[discord.SelectOption] = []
            for offset, e in enumerate(page_entries):
                num = start_num + offset
                name = (e.get("name_zh") or e["id"]).strip()
                label = f"{num}. {name}"
                if len(label) > 95:
                    label = label[:92] + "..."
                kws_preview = "、".join(e.get("keywords", [])[:4])
                desc = f"ID: {e['id']}" + (f"｜{kws_preview}" if kws_preview else "")
                if len(desc) > 95:
                    desc = desc[:92] + "..."
                entry_options.append(
                    discord.SelectOption(
                        label=label,
                        description=desc,
                        value=str(offset),
                    )
                )
            entry_select = discord.ui.Select(
                placeholder="🔎 選擇此頁條目直接查看完整內容...",
                min_values=1,
                max_values=1,
                options=entry_options,
                row=1,
            )
            entry_select.callback = self._on_open_entry
            self.add_item(entry_select)

        prev_btn = discord.ui.Button(
            label="◀️ 上一頁",
            style=discord.ButtonStyle.secondary,
            disabled=(safe_page <= 0),
            row=2,
        )
        prev_btn.callback = self._on_prev
        self.add_item(prev_btn)

        page_btn = discord.ui.Button(
            label=f"第 {safe_page + 1} / {total_pages} 頁",
            style=discord.ButtonStyle.secondary,
            disabled=True,
            row=2,
        )
        self.add_item(page_btn)

        next_btn = discord.ui.Button(
            label="下一頁 ▶️",
            style=discord.ButtonStyle.secondary,
            disabled=(safe_page >= total_pages - 1),
            row=2,
        )
        next_btn.callback = self._on_next
        self.add_item(next_btn)

    async def _refresh(self, interaction: discord.Interaction) -> None:
        self._rebuild_items()
        await interaction.response.edit_message(embed=self.build_embed(), view=self)

    async def _on_select_category(self, interaction: discord.Interaction) -> None:
        self.category_key = interaction.data["values"][0]
        self.page = 0
        await self._reload_entries()
        await self._refresh(interaction)

    async def _on_open_entry(self, interaction: discord.Interaction) -> None:
        offset = int(interaction.data["values"][0])
        await self._reload_entries()
        entries = self._current_entries()
        page_entries, _, _ = self._current_page_entries(entries)
        if not page_entries:
            await self._refresh(interaction)
            return
        offset = max(0, min(offset, len(page_entries) - 1))
        cat_labels = await asyncio.to_thread(game_wiki_engine.get_category_labels)
        cat_label = cat_labels.get(self.category_key, self.category_key)
        focused_snippets = await asyncio.to_thread(
            lambda: {
                e["id"]: game_wiki_engine.extract_focused_entry_body(e, e.get("name_zh") or e["id"], max_chars=1200)
                for e in page_entries
            }
        )
        search_view = WikiSearchView(
            query=cat_label,
            entries=page_entries,
            focused_snippets=focused_snippets,
            initial_idx=offset,
            timeout=self.timeout,
            enable_safety_guardrail=self.enable_safety_guardrail,
            enable_japanese_mode=self.enable_japanese_mode,
        )
        target_msg = self.message
        search_view.message = target_msg
        await interaction.response.edit_message(embed=search_view.build_embed(), view=search_view)
        self.message = None
        self.stop()

    async def _on_prev(self, interaction: discord.Interaction) -> None:
        if self.page > 0:
            self.page -= 1
        await self._reload_entries()
        await self._refresh(interaction)

    async def _on_next(self, interaction: discord.Interaction) -> None:
        await self._reload_entries()
        entries = self._current_entries()
        total_pages = max(1, (len(entries) + self.per_page - 1) // self.per_page)
        if self.page < total_pages - 1:
            self.page += 1
        await self._refresh(interaction)

    async def on_timeout(self) -> None:
        await _disable_view_on_timeout(self)


class WikiOverviewView(GuardedView):
    """附掛於 `!wiki` 總覽或查無結果畫面上的分類目錄快捷選單與投稿按鈕。"""

    def __init__(
        self,
        timeout: float = 180.0,
        categories: Optional[list[tuple[str, str, int]]] = None,
        enable_safety_guardrail: bool = True,
        enable_japanese_mode: bool = False,
    ):
        super().__init__(timeout=timeout)
        self.enable_safety_guardrail = enable_safety_guardrail
        self.enable_japanese_mode = enable_japanese_mode
        self.message: Optional[discord.Message] = None
        resolved_categories = categories if categories is not None else _resolve_browse_categories()
        if resolved_categories:
            options = [
                discord.SelectOption(
                    label=f"{label} ({cnt} 筆)"[:95],
                    value=cat_key,
                )
                for cat_key, label, cnt in resolved_categories[:25]
            ]
            select = discord.ui.Select(
                placeholder="📂 選擇分類瀏覽知識庫目錄...",
                min_values=1,
                max_values=1,
                options=options,
                row=0,
            )
            select.callback = self._on_select_category
            self.add_item(select)

        new_btn = discord.ui.Button(
            label="➕ 投稿新詞條",
            style=discord.ButtonStyle.success,
            row=1,
        )
        new_btn.callback = self._on_propose_new
        self.add_item(new_btn)

    @classmethod
    async def create(
        cls,
        timeout: float = 180.0,
        enable_safety_guardrail: bool = True,
        enable_japanese_mode: bool = False,
    ) -> "WikiOverviewView":
        categories = await asyncio.to_thread(_resolve_browse_categories)
        return cls(
            timeout=timeout,
            categories=categories,
            enable_safety_guardrail=enable_safety_guardrail,
            enable_japanese_mode=enable_japanese_mode,
        )

    async def _on_select_category(self, interaction: discord.Interaction) -> None:
        cat_key = interaction.data["values"][0]
        browse_view = await WikiBrowseView.create(
            category_key=cat_key,
            page=0,
            timeout=self.timeout,
            enable_safety_guardrail=self.enable_safety_guardrail,
            enable_japanese_mode=self.enable_japanese_mode,
        )
        target_msg = self.message
        browse_view.message = target_msg
        await interaction.response.edit_message(embed=browse_view.build_embed(), view=browse_view)
        self.message = None
        self.stop()

    async def _on_propose_new(self, interaction: discord.Interaction) -> None:
        modal = WikiNewEntryModal(
            enable_safety_guardrail=self.enable_safety_guardrail,
            enable_japanese_mode=self.enable_japanese_mode,
        )
        await interaction.response.send_modal(modal)

    async def on_timeout(self) -> None:
        await _disable_view_on_timeout(self)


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
            game_wiki_engine.approve_wiki_pending_submission,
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
            game_wiki_engine.update_wiki_pending_status,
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
            game_wiki_engine.list_wiki_pending_submissions,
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
                    "💡 群友透過 `!wiki add`、`!wiki import`、`!wiki replace` 或圖卡上的 "
                    "**`📝 建議修改 / 勘誤`**、**`➕ 投稿新詞條`** 送出的提案會集中在這裡等待審核。"
                ),
                color=0x2ECC71,
            )

        sub = self.submissions[self.idx]
        act = sub.get("action_type", "add")
        act_label = game_wiki_engine.WIKI_PENDING_ACTION_LABELS.get(act, act)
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
        res = await asyncio.to_thread(
            game_wiki_engine.approve_wiki_pending_submission,
            int(sub["id"]),
            reviewer_id=reviewer_id,
            reviewer_name=reviewer_name,
        )
        if not res.get("success"):
            await interaction.response.send_message(f"⚠️ {res.get('error', '核准失敗。')}", ephemeral=True)
            return

        applied = res.get("applied_entries") or []
        ids_text = "、".join(f"`{e['id']}`" for e in applied[:6]) or "`(已寫入)`"
        await self.reload_from_db()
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
        md_report = game_wiki_engine.format_wiki_pending_markdown(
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

        paths_info = game_wiki_engine.resolve_wiki_paths()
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
