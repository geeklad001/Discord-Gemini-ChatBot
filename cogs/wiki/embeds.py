"""Shared display/pagination helpers and Embed builders for the Game/Community Wiki (!wiki)."""

import sys
from typing import Optional

import discord

from core.config import truncate_embed_text
from engines import game_wiki_engine


def _get_game_wiki_engine():
    """Resolve game_wiki_engine dynamically so monkeypatches on cogs.wiki_views take effect."""
    facade = sys.modules.get("cogs.wiki_views")
    if facade is not None and hasattr(facade, "game_wiki_engine"):
        return facade.game_wiki_engine
    return game_wiki_engine


def _active_pack_display() -> tuple[str, str]:
    pack = _get_game_wiki_engine().get_active_wiki_pack()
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
    wiki_engine = _get_game_wiki_engine()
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
        lbl, u = wiki_engine.parse_resource_link(raw_link)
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
    wiki_engine = _get_game_wiki_engine()
    stats = wiki_engine.get_wiki_stats()
    by_cat = stats.get("by_category", {})
    cat_labels = wiki_engine.get_category_labels()
    result: list[tuple[str, str, int]] = []
    for cat_key, label in cat_labels.items():
        cnt = by_cat.get(cat_key, 0)
        if cnt > 0 or cat_key == "community_contrib":
            result.append((cat_key, label, cnt))
    return result


def build_wiki_overview_embed(stats: dict) -> discord.Embed:
    """Build the main `!wiki` statistics & usage overview Embed."""
    icon, pack_title = _active_pack_display()
    cat_labels = _get_game_wiki_engine().get_category_labels()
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
            "• `/wiki search query:<關鍵字>`（精準查機制、術語、角色與攻略導覽，長表可切換全文）\n"
            "• `/wiki browse`（或點下方選單直接瀏覽各分類目錄、指南、黑話）\n\n"
            "📥 **群友補充／勘誤知識庫方式**：\n"
            "• **按鈕表單投稿**：點下方 **`➕ 投稿新詞條`**，或在查詢結果頁點 **`📝 建議修改 / 勘誤`** 直接編修既有內容\n"
            "• **單筆新增**：`/wiki add keywords:<關鍵字1, 關鍵字2> content:<條目內容說明>`\n"
            "• **批次貼文或傳檔**：使用 `/wiki import` 貼上長文，或直接選取檔案附件上傳！\n"
            "• **改版勘誤**：`/wiki replace target:<ID或關鍵字> new_content:<新內容>`\n"
            "• **審核與管理**：`/wiki pending`（管理員開啟待審 Diff 面板）、`/wiki list`、`/wiki del entry_id:<編號>`",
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
    embed.set_footer(text="💡 如需刪除特定補充條目，請輸入 /wiki del entry_id:<編號>（例如 1 對應 contrib_1）")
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
    embed.set_footer(text=f"💡 若要撤銷此覆寫並還原舊條目，請使用 /wiki del（條目 ID：{new_entry['id']}）")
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
            "已寫入本地知識庫並完成熱重載，現在直接問機器人或用 `/wiki search` 都查得到囉：\n\n"
            + "\n".join(preview_lines)
            + f"\n\n📚 目前【{pack_title}】總收錄數：**{total_count}** 筆",
            max_len=3800,
        ),
        color=0x2ECC71,
    )
    embed.set_footer(text="💡 輸入 /wiki list 可檢視所有群友補充條目；輸入 /wiki del 可刪除誤植條目。")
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
            "• 輸入 `/wiki browse` 或使用下方分類選單瀏覽全部已收錄資料\n"
            "• 點下方 **`➕ 投稿新詞條`** 或使用 `/wiki add` 補充此條目",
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
    act_label = _get_game_wiki_engine().WIKI_PENDING_ACTION_LABELS.get(act, act)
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
    embed.set_footer(text=f"💡 管理員／擁有者可輸入 /wiki pending 審核，或執行 /wiki pending action:approve submission_id:{sub['id']} 一鍵生效。")
    return embed
