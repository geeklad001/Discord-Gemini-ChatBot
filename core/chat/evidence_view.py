"""Ephemeral Wiki provenance, independent of the model and subsequent pack reloads."""

import discord

from core.access_control import GuardedView
from engines.game_wiki.evidence import Evidence


def evidence_embed(trace: Evidence):
    rows = []
    sources = trace.sources
    for source in sources:
        row = f"<{source}>" if source.lower().startswith(("https://", "http://")) else source
        if len(rows) >= 15 or len("\n".join([*rows, row]).encode("utf-16-le")) > 8000:
            rows.append(f"另有 {len(sources) - len(rows)} 筆線上來源。")
            break
        rows.append(row)
    return discord.Embed(
        title=f"📚 本回合參考來源 · {trace.status}",
        description="\n".join(rows) or "本回合沒有可列出的線上連結或文章編號。",
        color=0x488669,
    )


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
