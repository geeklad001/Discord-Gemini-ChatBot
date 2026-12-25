"""Interactive search, browse, overview, and image picker Views for !wiki."""

import asyncio
from typing import Optional

import discord

from cogs.wiki.embeds import (
    _active_pack_display,
    _build_wiki_entry_embed,
    _disable_view_on_timeout,
    _get_game_wiki_engine,
    _is_contextual_header_line,
    _resolve_browse_categories,
    _split_long_text_pages,
)
from cogs.wiki.modals import WikiEditProposalModal, WikiNewEntryModal
from core.access_control import GuardedView
from core.chat_pipeline import dispatch_wiki_images
from core.config import truncate_embed_text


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
        prefetched_images: Optional[dict[str, list[dict]]] = None,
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
        self._prefetched_images: dict[str, list[dict]] = dict(prefetched_images or {})
        self.message: Optional[discord.Message] = None
        initial_entry_images = (
            self._prefetched_images.get(self.entries[self.idx]["id"])
            if self.entries
            else None
        )
        self._rebuild_items(entry_images=initial_entry_images)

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

    def _rebuild_items(self, *, entry_images: Optional[list[dict]] = None) -> None:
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
        if entry_images is None:
            if current_entry["id"] in self._prefetched_images:
                entry_images = self._prefetched_images[current_entry["id"]]
            else:
                entry_images = _get_game_wiki_engine().get_wiki_images_for_entry(current_entry["id"])
                self._prefetched_images[current_entry["id"]] = entry_images
        if entry_images:
            cite_btn = discord.ui.Button(
                label=f"🖼️ 引用攻略圖 ({len(entry_images)})",
                style=discord.ButtonStyle.primary,
                row=3,
            )
            cite_btn.callback = self._on_cite_images
            self.add_item(cite_btn)

    async def _refresh(self, interaction: discord.Interaction) -> None:
        entry_images: list[dict] = []
        if self.entries:
            entry_id = self.entries[self.idx]["id"]
            entry_images = await asyncio.to_thread(
                _get_game_wiki_engine().get_wiki_images_for_entry,
                entry_id,
            )
            self._prefetched_images[entry_id] = entry_images
        self._rebuild_items(entry_images=entry_images)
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
        entry_images = await asyncio.to_thread(
            _get_game_wiki_engine().get_wiki_images_for_entry,
            entry["id"],
        )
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
        entries = await asyncio.to_thread(_get_game_wiki_engine().list_wiki_entries_by_category, category_key)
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
        self._entries = await asyncio.to_thread(
            _get_game_wiki_engine().list_wiki_entries_by_category,
            self.category_key,
        )

    def _current_entries(self) -> list[dict]:
        if self._entries is None:
            self._entries = _get_game_wiki_engine().list_wiki_entries_by_category(self.category_key)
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
        cat_labels = _get_game_wiki_engine().get_category_labels()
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

    def _rebuild_items(self, *, entry_images: Optional[list[dict]] = None) -> None:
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
        wiki_engine = _get_game_wiki_engine()
        cat_labels = await asyncio.to_thread(wiki_engine.get_category_labels)
        cat_label = cat_labels.get(self.category_key, self.category_key)
        focused_snippets = await asyncio.to_thread(
            lambda: {
                e["id"]: wiki_engine.extract_focused_entry_body(e, e.get("name_zh") or e["id"], max_chars=1200)
                for e in page_entries
            }
        )
        selected_entry = page_entries[offset]
        prefetched_images = await asyncio.to_thread(
            wiki_engine.get_wiki_images_for_entry,
            selected_entry["id"],
        )
        search_view = WikiSearchView(
            query=cat_label,
            entries=page_entries,
            focused_snippets=focused_snippets,
            initial_idx=offset,
            timeout=self.timeout,
            enable_safety_guardrail=self.enable_safety_guardrail,
            enable_japanese_mode=self.enable_japanese_mode,
            prefetched_images={selected_entry["id"]: prefetched_images},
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
