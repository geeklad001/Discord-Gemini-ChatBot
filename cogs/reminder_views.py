"""Interactive UI Views and formatting helpers for reminder notifications."""

import asyncio
from datetime import datetime, timedelta
from typing import Optional

import discord

from core.access_control import GuardedView, reject_if_blacklisted_interaction
from core.config import BotSettings, is_bot_owner
from engines import assistant_db

_RECURRENCE_LABELS: dict[str, str] = {
    "daily": "每日",
    "weekdays": "平日",
    "weekly": "每週",
    "monthly": "每月",
}

_INTERVAL_UNIT_LABELS: dict[str, str] = {
    "m": "分鐘",
    "h": "小時",
    "d": "天",
}


def format_recurrence_badge(rule: str) -> str:
    """Format a canonical recurrence rule into a human-readable badge string."""
    clean = (rule or "").strip().lower()
    if not clean:
        return ""
    if clean in _RECURRENCE_LABELS:
        return f"🔁 {_RECURRENCE_LABELS[clean]} ({clean})"
    if clean.startswith("every:") and len(clean) > 6:
        val = clean[6:]
        unit = val[-1]
        num = val[:-1]
        unit_label = _INTERVAL_UNIT_LABELS.get(unit, unit)
        return f"🔁 每 {num} {unit_label} ({clean})"
    return f"🔁 {clean}"


class ReminderActionView(GuardedView):
    """Interactive action buttons attached to fired reminder notifications."""

    def __init__(
        self,
        reminder_id: int,
        owner_user_id: int,
        enable_japanese_mode: bool = True,
        recurrence_rule: str = "",
        settings: Optional[BotSettings] = None,
        bot: Optional[discord.Client] = None,
        *,
        timeout: Optional[float] = 86400.0,
    ):
        super().__init__(timeout=timeout)
        self.reminder_id = int(reminder_id)
        self.owner_user_id = int(owner_user_id or 0)
        self.enable_japanese_mode = bool(enable_japanese_mode)
        self.recurrence_rule = (recurrence_rule or "").strip()
        self.settings = settings
        self.bot = bot
        self.message: Optional[discord.Message] = None
        self._complete_btn: Optional[discord.ui.Button] = None
        self._snooze_15_btn: Optional[discord.ui.Button] = None
        self._snooze_60_btn: Optional[discord.ui.Button] = None
        self._stop_btn: Optional[discord.ui.Button] = None
        self._build_components()

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return not await reject_if_blacklisted_interaction(
            interaction,
            bot=self.bot,
            settings=self.settings,
        )

    async def _is_owner_or_admin(self, interaction: discord.Interaction) -> bool:
        user = getattr(interaction, "user", None)
        if user is None:
            return False
        resolved_bot = self.bot or getattr(interaction, "client", None)
        if self.settings is not None:
            if await is_bot_owner(resolved_bot, self.settings, user):
                return True
        else:
            owner_fn = getattr(resolved_bot, "is_owner", None)
            if callable(owner_fn):
                try:
                    if await owner_fn(user):
                        return True
                except Exception:
                    pass
        perms = getattr(user, "guild_permissions", None)
        return bool(
            perms
            and (
                getattr(perms, "administrator", False)
                or getattr(perms, "manage_guild", False)
            )
        )

    def _build_components(self) -> None:
        self.clear_items()

        self._complete_btn = discord.ui.Button(
            label="✅ 完成",
            style=discord.ButtonStyle.success,
            row=0,
        )
        self._complete_btn.callback = self._on_complete
        self.add_item(self._complete_btn)

        self._snooze_15_btn = discord.ui.Button(
            label="⏰ 延後 15 分鐘",
            style=discord.ButtonStyle.secondary,
            row=0,
        )
        self._snooze_15_btn.callback = self._on_snooze_15
        self.add_item(self._snooze_15_btn)

        self._snooze_60_btn = discord.ui.Button(
            label="⏰ 延後 1 小時",
            style=discord.ButtonStyle.secondary,
            row=0,
        )
        self._snooze_60_btn.callback = self._on_snooze_60
        self.add_item(self._snooze_60_btn)

        if self.recurrence_rule:
            self._stop_btn = discord.ui.Button(
                label="🛑 停止重複",
                style=discord.ButtonStyle.danger,
                row=0,
            )
            self._stop_btn.callback = self._on_stop_recurring
            self.add_item(self._stop_btn)
        else:
            self._stop_btn = None

    @staticmethod
    def _build_updated_embed(
        interaction: discord.Interaction,
        footer_note: str,
    ) -> Optional[discord.Embed]:
        msg = getattr(interaction, "message", None)
        embeds = getattr(msg, "embeds", None) if msg is not None else None
        if not embeds:
            return None
        embed = embeds[0].copy()
        existing_footer = ""
        if embed.footer and embed.footer.text:
            existing_footer = embed.footer.text.strip()
        if existing_footer:
            combined = f"{existing_footer} • {footer_note}"
        else:
            combined = footer_note
        embed.set_footer(text=combined[:2000])
        return embed

    async def _on_complete(self, interaction: discord.Interaction) -> None:
        user = getattr(interaction, "user", None)
        actor_name = getattr(user, "display_name", None) or getattr(user, "name", "成員")

        if self.recurrence_rule:
            for btn in (self._complete_btn, self._snooze_15_btn, self._snooze_60_btn):
                if btn is not None:
                    btn.disabled = True
            footer_note = f"✅ {actor_name} 已確認本次提醒完成"
            ephemeral_msg = "✅ 已確認本次提醒完成（週期排程仍會繼續，若要終止請按「🛑 停止重複」）。"
        else:
            for child in self.children:
                if hasattr(child, "disabled"):
                    child.disabled = True
            footer_note = f"✅ {actor_name} 已完成"
            ephemeral_msg = "✅ 已標記提醒為完成！"

        updated_embed = self._build_updated_embed(interaction, footer_note)
        edit_kwargs: dict = {"view": self}
        if updated_embed is not None:
            edit_kwargs["embed"] = updated_embed
        await interaction.response.edit_message(**edit_kwargs)
        try:
            await interaction.followup.send(ephemeral_msg, ephemeral=True)
        except discord.HTTPException:
            pass

    async def _handle_snooze(self, interaction: discord.Interaction, minutes: int) -> None:
        user = getattr(interaction, "user", None)
        uid = getattr(user, "id", 0) or 0
        uname = getattr(user, "display_name", None) or getattr(user, "name", "成員")
        ch_id = getattr(interaction, "channel_id", None)
        if ch_id is None:
            ch_id = getattr(getattr(interaction, "channel", None), "id", None)

        new_id = await asyncio.to_thread(
            assistant_db.snooze_reminder,
            self.reminder_id,
            minutes,
            user_id=uid,
            channel_id=ch_id,
            user_name=uname,
        )
        if new_id is None:
            await interaction.response.send_message(
                "❌ 找不到原始提醒紀錄，無法延後提醒。",
                ephemeral=True,
            )
            return

        target_dt = datetime.now(assistant_db.TZ_TAIPEI) + timedelta(minutes=minutes)
        time_str = target_dt.strftime("%H:%M")
        await interaction.response.send_message(
            f"⏰ 已為你延後 {minutes} 分鐘，將於 **{time_str}** 再次提醒（新提醒編號 **#{new_id}**）。",
            ephemeral=True,
        )

    async def _on_snooze_15(self, interaction: discord.Interaction) -> None:
        await self._handle_snooze(interaction, 15)

    async def _on_snooze_60(self, interaction: discord.Interaction) -> None:
        await self._handle_snooze(interaction, 60)

    async def _on_stop_recurring(self, interaction: discord.Interaction) -> None:
        user = getattr(interaction, "user", None)
        uid = getattr(user, "id", 0) or 0
        is_admin = await self._is_owner_or_admin(interaction)

        if not self.enable_japanese_mode and uid != self.owner_user_id and not is_admin:
            await interaction.response.send_message(
                "🔒 社群模式下僅限原建立者、伺服器管理員或機器人擁有者可以停止週期提醒。",
                ephemeral=True,
            )
            return

        ok, info = await asyncio.to_thread(
            assistant_db.stop_recurring_reminder,
            self.reminder_id,
            uid,
            enable_japanese_mode=self.enable_japanese_mode,
            is_admin=is_admin,
        )
        if not ok:
            await interaction.response.send_message(
                f"⚠️ {info}",
                ephemeral=True,
            )
            return

        if self._stop_btn is not None:
            self._stop_btn.disabled = True
            self._stop_btn.label = "🛑 已停止重複"

        actor_name = getattr(user, "display_name", None) or getattr(user, "name", "成員")
        updated_embed = self._build_updated_embed(interaction, f"🛑 {actor_name} 已停止重複")
        edit_kwargs: dict = {"view": self}
        if updated_embed is not None:
            edit_kwargs["embed"] = updated_embed
        await interaction.response.edit_message(**edit_kwargs)
        try:
            await interaction.followup.send(
                f"🛑 已停止週期提醒 **#{self.reminder_id}**（{info}）。",
                ephemeral=True,
            )
        except discord.HTTPException:
            pass

    async def on_timeout(self) -> None:
        for child in self.children:
            if hasattr(child, "disabled"):
                child.disabled = True
        if self.message is not None:
            try:
                await self.message.edit(view=self)
            except Exception:
                pass
