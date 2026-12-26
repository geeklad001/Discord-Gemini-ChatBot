"""Ephemeral Wiki provenance, independent of the model and subsequent pack reloads."""

import re
from urllib.parse import quote

import discord

from core.access_control import GuardedView
from engines.game_wiki.evidence import Evidence
from engines.game_wiki.sources import OnlineSource

_KINDS = {
    "official_notice": "📢 官方公告",
    "community_guide": "📝 社群攻略",
    "encyclopedia": "📖 百科",
    "video": "🎬 影片",
    "guide": "🗺️ 攻略",
    "other": "🔗 參考資料",
}
_STATES = {
    "available": "已確認可讀",
    "restricted": "🔒 限制存取",
    "temporary": "暫時無法確認",
    "removed": "原文已移除",
    "unchecked": "連結尚未驗證",
}


def _plain(text: str, limit: int) -> str:
    """Keep metadata out of Discord link syntax, including the closing bracket."""
    if re.search(r"https?://|\.(?:md|txt|csv|jsonl?|ya?ml)\b", text, re.I):
        return ""
    text = re.sub(r"[\u200b-\u200f\u202a-\u202e\u2066-\u2069]", "", text)
    text = " ".join(text.split()).translate(str.maketrans("[]<>@", "［］＜＞＠"))
    if len(text) > limit:
        text = text[:limit - 1] + "…"
    return discord.utils.escape_markdown(text, ignore_links=False)


def _resource_row(source: OnlineSource, *, shared_status: bool, cited: bool = False) -> str:
    kind = _KINDS.get(source.kind, _KINDS["other"])
    title = _plain(source.title, 72)
    status = _STATES.get(source.availability, _STATES["unchecked"])
    # Parentheses in an article path must not close the Markdown link early.
    url = quote(source.url, safe=":/?&=%#+,;!$'~-._")
    if not url.lower().startswith(("http://", "https://")) or len(url) > 2048:
        url = ""
    if source.availability == "removed" or not url:
        if not url and source.availability != "removed":
            status = "連結待確認"
        title = title or "文章"
        if source.article_id.isascii() and source.article_id.isdigit():
            title += f" #{source.article_id[:10]}"
    else:
        title = f"[{title or '查看原文'}]({url})"

    checked = _plain(source.last_checked_at[:10], 10)
    if checked and source.availability != "unchecked":
        status += f"（{checked} 檢查）"
    if shared_status and url:
        status = ""
    cited_tag = "⭐ 本則回覆引用" if cited else ""
    meta = [cited_tag, _plain(source.platform, 40), _plain(source.published_at, 16), status]
    lines = [f"{kind} · **{title}**", " · ".join(filter(None, meta))]
    summary = _plain(source.summary, 120)
    if summary:
        lines.append(summary)
    return "\n".join(lines)


def evidence_pages(trace: Evidence) -> list[discord.Embed]:
    """Snapshot the citation list once. Keep each reference intact on one page."""
    sources = trace.resources
    shared_status = len(sources) > 1 and all(s.url and s.availability == "unchecked" for s in sources)
    chunks = [[]]
    for source in sources:
        row = _resource_row(source, shared_status=shared_status, cited=trace.is_cited(source))
        if len(chunks[-1]) == 5 or len("\n\n".join([*chunks[-1], row]).encode("utf-16-le")) > 8192:
            chunks.append([])
        chunks[-1].append(row)

    footer = f"共 {len(sources)} 筆"
    if shared_status:
        footer += " · 連結尚未驗證"
    if any(ref.volatile for ref in trace.active_entries.values()):
        footer += " · 部分內容可能隨遊戲版本變動"
    pages = []
    for index, rows in enumerate(chunks, 1):
        page = discord.Embed(
            title=f"📚 本回合參考來源 · {trace.status}",
            description="\n\n".join(rows) or "本回合沒有可列出的線上連結或文章編號。",
            color=0x488669,
        )
        page.set_footer(text=f"第 {index} / {len(chunks)} 頁 · {footer}" if len(chunks) > 1 else footer)
        pages.append(page)
    return pages


def evidence_embed(trace: Evidence) -> discord.Embed:
    return evidence_pages(trace)[0]


class EvidenceView(GuardedView):
    def __init__(self):
        super().__init__(timeout=1800)
        self.message = None

    async def on_timeout(self):
        if self.message:
            try:
                await self.message.edit(view=None)
            except discord.HTTPException:
                pass


class EvidencePagesView(GuardedView):
    """Only the person who opened this private copy can change its page."""

    def __init__(self, pages: list[discord.Embed], viewer_id: int):
        super().__init__(timeout=600)
        self.pages = pages
        self.viewer_id = viewer_id
        self.index = 0

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if not await super().interaction_check(interaction):
            return False
        if interaction.user.id != self.viewer_id:
            await interaction.response.send_message("請從原訊息點「查看依據」開啟自己的清單。", ephemeral=True)
            return False
        return True

    async def _move(self, interaction: discord.Interaction, delta: int):
        self.index = max(0, min(self.index + delta, len(self.pages) - 1))
        self.previous.disabled = self.index == 0
        self.next_page.disabled = self.index == len(self.pages) - 1
        await interaction.response.edit_message(
            embed=self.pages[self.index], view=self, allowed_mentions=discord.AllowedMentions.none()
        )

    @discord.ui.button(label="上一頁", emoji="◀️", disabled=True)
    async def previous(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._move(interaction, -1)

    @discord.ui.button(label="下一頁", emoji="▶️")
    async def next_page(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._move(interaction, 1)


def attach_evidence(trace: Evidence, view=None):
    if not (trace.active_entries or trace.missed or trace.dynamic):
        return view
    pages = evidence_pages(trace)
    button = discord.ui.Button(label="查看依據", emoji="📚", style=discord.ButtonStyle.secondary, custom_id="dgb:wiki:evidence")

    async def show(interaction):
        controls = {"view": EvidencePagesView(pages, interaction.user.id)} if len(pages) > 1 else {}
        await interaction.response.send_message(
            embed=pages[0], ephemeral=True, allowed_mentions=discord.AllowedMentions.none(), **controls
        )

    button.callback = show
    if view is None:
        view = EvidenceView()
    view.add_item(button)
    return view


class ExpiredDetailsView(GuardedView):
    """Fallback for buttons on old messages after restart, never reuse a different turn."""

    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="查看依據", custom_id="dgb:wiki:evidence")
    async def evidence_expired(self, interaction, button):
        await interaction.response.send_message("這次查詢的來源紀錄已過期，請重新提問。", ephemeral=True)

    @discord.ui.button(label="查看進度", custom_id="dgb:video:progress")
    async def progress_expired(self, interaction, button):
        await interaction.response.send_message("這項影片任務已結束或逾期，請重新提交影片。", ephemeral=True)
