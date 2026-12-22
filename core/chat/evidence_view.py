"""Ephemeral Wiki provenance, independent of the model and subsequent pack reloads."""
import re

import discord

from core.access_control import GuardedView
from engines.game_wiki.evidence import Evidence


def _label(raw, limit):
    # Do not turn untrusted metadata into a link or mention.
    text = re.sub(r"https?://\S+", "（外部資料）", " ".join(raw.split()), flags=re.I)
    return discord.utils.escape_markdown(text.replace("@", "＠").replace("<", "＜"))[:limit]


def evidence_embed(trace: Evidence):
    markers = {"hotfix": "社群更新", "related": "延伸", "lookup": "工具查詢"}
    rows = [trace.status, "以下是本回合提供給模型的參考資料。收錄狀態無法保證回答逐句正確。"]
    if trace.missed:
        rows.append("部分查詢未找到對應條目。")
    if trace.dynamic:
        rows.append("包含知識包的動態補充。")
    refs = list(trace.entries.values())
    for ref in refs[:15]:
        kind = markers.get(ref.kind, "檢索")
        name = _label(ref.title, 60)
        src = _label(ref.source, 66)
        date = _label(ref.updated, 24) or "未標日期"
        warning = " · ⚠️ 隨版本變動" if ref.volatile else ""
        rows.append(f"**{name}** · {kind} · {_label(ref.entry_id, 42)}\n{src} · {date}{warning}")
    if len(refs) > 15:
        rows.append(f"另有 {len(refs)-15} 筆參考條目。")
    return discord.Embed(title="📚 回答參考依據", description="\n\n".join(rows)[:4096], color=0x488669)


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


def attach_evidence(trace: Evidence, view=None):
    if not (trace.entries or trace.missed or trace.dynamic):
        return view
    embed = evidence_embed(trace)
    button = discord.ui.Button(label="查看依據", emoji="📚", style=discord.ButtonStyle.secondary, custom_id="dgb:wiki:evidence")

    async def show(interaction):
        await interaction.response.send_message(
            embed=embed, ephemeral=True, allowed_mentions=discord.AllowedMentions.none()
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
