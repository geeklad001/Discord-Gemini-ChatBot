"""Interactive UI View for navigating /help topics via dropdown and home button."""

from typing import Optional

import discord

from core.access_control import GuardedView
from core.config import BotSettings
from core.help_embeds import (
    build_help_overview_embed,
    build_help_topic_embed,
    get_available_help_topics,
)


class HelpView(GuardedView):
    """Interactive /help view with topic dropdown, home button, and concise/detailed toggle."""

    def __init__(
        self,
        settings: BotSettings,
        *,
        bot_name: Optional[str] = None,
        current_topic: str = "overview",
        detailed: bool = False,
        timeout: float = 180.0,
    ):
        super().__init__(timeout=timeout)
        self.settings = settings
        self.bot_name = bot_name
        self.current_topic = current_topic or "overview"
        self.detailed = bool(detailed)
        self.message: Optional[discord.Message] = None
        self._build_components()

    def _build_components(self) -> None:
        self.clear_items()

        topics = get_available_help_topics(self.settings)
        valid_keys = {t["key"] for t in topics}
        if self.current_topic not in valid_keys:
            self.current_topic = "overview"

        options = [
            discord.SelectOption(
                label=t["label"],
                value=t["key"],
                description=t["description"],
                default=(t["key"] == self.current_topic),
            )
            for t in topics
        ]
        topic_select = discord.ui.Select(
            placeholder="選擇要查看的功能分類...",
            min_values=1,
            max_values=1,
            row=0,
            options=options,
        )
        topic_select.callback = self._on_topic_select
        self.add_item(topic_select)

        home_btn = discord.ui.Button(
            label="🏠 返回總覽",
            style=discord.ButtonStyle.secondary,
            disabled=(self.current_topic == "overview"),
            row=1,
        )
        home_btn.callback = self._on_home_click
        self.add_item(home_btn)

        toggle_disabled = self.current_topic in ("overview", "admin")
        if self.detailed:
            toggle_btn = discord.ui.Button(
                label="⚡ 切回精簡常用",
                style=discord.ButtonStyle.secondary,
                disabled=toggle_disabled,
                row=1,
            )
        else:
            toggle_btn = discord.ui.Button(
                label="📖 展開詳細指令",
                style=discord.ButtonStyle.primary,
                disabled=toggle_disabled,
                row=1,
            )
        toggle_btn.callback = self._on_toggle_detail
        self.add_item(toggle_btn)

    def build_embed(self) -> discord.Embed:
        """Build the Embed corresponding to `self.current_topic` and `self.detailed`."""
        embed, _ = build_help_topic_embed(
            self.settings,
            self.current_topic,
            bot_name=self.bot_name,
            detailed=self.detailed,
        )
        if embed is None:
            return build_help_overview_embed(self.settings, bot_name=self.bot_name)
        return embed

    async def _on_topic_select(self, interaction: discord.Interaction) -> None:
        selected = (interaction.data or {}).get("values", ["overview"])[0]
        if self.current_topic == "overview" and selected != "overview":
            self.detailed = False
        self.current_topic = selected
        self._build_components()
        await interaction.response.edit_message(
            embed=self.build_embed(),
            view=self,
            allowed_mentions=discord.AllowedMentions.none(),
        )

    async def _on_home_click(self, interaction: discord.Interaction) -> None:
        self.current_topic = "overview"
        self.detailed = False
        self._build_components()
        await interaction.response.edit_message(
            embed=self.build_embed(),
            view=self,
            allowed_mentions=discord.AllowedMentions.none(),
        )

    async def _on_toggle_detail(self, interaction: discord.Interaction) -> None:
        if self.current_topic in ("overview", "admin"):
            await interaction.response.defer()
            return
        self.detailed = not self.detailed
        self._build_components()
        await interaction.response.edit_message(
            embed=self.build_embed(),
            view=self,
            allowed_mentions=discord.AllowedMentions.none(),
        )

    async def on_timeout(self) -> None:
        for child in self.children:
            if hasattr(child, "disabled"):
                child.disabled = True
        if self.message is not None:
            try:
                await self.message.edit(view=self)
            except Exception:
                pass
