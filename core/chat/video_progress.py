"""Short-lived, read-only progress and authorized cancellation for local video jobs."""

import asyncio
import time
from dataclasses import dataclass, field

import discord

from core.access_control import GuardedView
from core.config import BotSettings, is_bot_owner


@dataclass
class VideoProgress:
    phase: str = "排隊中"
    started: float = field(default_factory=time.monotonic)
    finished: float | None = None
    completed: int = 0
    total: int = 0
    frames: int = 0
    prompt_tokens: int = 0
    limited: bool = False
    error: str = ""

    def describe(self, *, details: bool = False) -> str:
        elapsed = int((self.finished or time.monotonic()) - self.started)
        total = str(self.total) if self.total else "待定"
        result = (
            f"🎬 **{self.phase}** · 已耗時 {elapsed} 秒\n"
            f"已完成 {self.completed}/{total} 批 · 已送出 {self.frames} 個影格"
        )
        if self.limited:
            result += "\n負載資訊不足，僅做一次精簡取樣。"
        if details:
            result += f"\n已回報輸入 {self.prompt_tokens} tokens"
            if self.error:
                result += f"\n狀態紀錄：{self.error}"
        return result


class VideoProgressView(GuardedView):
    def __init__(self, progress: VideoProgress, task: asyncio.Task, author_id: int, settings: BotSettings):
        super().__init__(timeout=300)
        self.progress = progress
        self.task = task
        self.author_id = author_id
        self.settings = settings
        self.message: discord.Message | None = None

    @discord.ui.button(label="查看進度", style=discord.ButtonStyle.secondary, custom_id="dgb:video:progress")
    async def status(self, interaction: discord.Interaction, _button: discord.ui.Button):
        owner = await is_bot_owner(interaction.client, self.settings, interaction.user)
        panel = VideoProgressPanel(self, interaction.user.id, owner)
        await interaction.response.send_message(self.progress.describe(), view=panel, ephemeral=True)

    async def finish(self):
        self.progress.finished = time.monotonic()

    async def on_timeout(self):
        if self.message:
            try:
                await self.message.edit(view=None)
            except discord.HTTPException:
                pass
        self.stop()


class VideoProgressPanel(GuardedView):
    """Personal controls for one job. Verify live permissions even for older panels."""

    def __init__(self, job: VideoProgressView, viewer_id: int, owner: bool):
        super().__init__(timeout=300)
        self.job = job
        self.viewer_id = viewer_id
        if not owner:
            self.remove_item(self.details)
            if viewer_id != job.author_id:
                self.remove_item(self.cancel)
        self.cancel.disabled = self._ended()

    def _ended(self) -> bool:
        return self.job.progress.finished is not None or self.job.task.done() or bool(self.job.task.cancelling())

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if not await super().interaction_check(interaction):
            return False
        if interaction.user.id != self.viewer_id:
            await interaction.response.send_message("請從原訊息開啟自己的進度面板。", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="重新整理", style=discord.ButtonStyle.secondary)
    async def refresh(self, interaction: discord.Interaction, _button: discord.ui.Button):
        self.cancel.disabled = self._ended()
        await interaction.response.edit_message(content=self.job.progress.describe(), view=self)

    @discord.ui.button(label="詳細診斷", style=discord.ButtonStyle.secondary)
    async def details(self, interaction: discord.Interaction, _button: discord.ui.Button):
        owner = await is_bot_owner(interaction.client, self.job.settings, interaction.user)
        text = self.job.progress.describe(details=True) if owner else "僅限機器人擁有者查看診斷。"
        await interaction.response.send_message(text, ephemeral=True)

    @discord.ui.button(label="取消分析", style=discord.ButtonStyle.danger)
    async def cancel(self, interaction: discord.Interaction, _button: discord.ui.Button):
        if interaction.user.id != self.job.author_id and not await is_bot_owner(
            interaction.client, self.job.settings, interaction.user
        ):
            await interaction.response.send_message("只有影片提問者或機器人擁有者可以取消分析。", ephemeral=True)
            return
        if not self._ended() and self.job.task.cancel():
            self.job.progress.phase = "正在取消"
        self.cancel.disabled = True
        await interaction.response.edit_message(content=self.job.progress.describe(), view=self)
