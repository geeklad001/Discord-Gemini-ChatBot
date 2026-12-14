"""Global bot blacklist access-control helpers and guarded Discord UI View."""

import asyncio
from typing import Any, Optional

import discord
from discord import app_commands

from core.config import is_bot_owner
from engines import assistant_db


async def is_user_blacklisted_effective(
    bot: Any,
    settings: Any,
    user: Any,
    guild_id: Optional[int] = None,
) -> bool:
    """Return True when ``user`` is blacklisted and NOT exempt as a Bot Owner."""
    if user is None:
        return False

    resolved_settings = settings if settings is not None else getattr(bot, "settings", None)
    if resolved_settings is not None:
        if await is_bot_owner(bot, resolved_settings, user):
            return False
    else:
        owner_fn = getattr(bot, "is_owner", None)
        if callable(owner_fn):
            try:
                if await owner_fn(user):
                    return False
            except Exception:
                pass

    raw_user_id = getattr(user, "id", None)
    if raw_user_id is None:
        return False
    try:
        uid = int(raw_user_id)
    except (TypeError, ValueError):
        return False
    if uid <= 0:
        return False

    return await asyncio.to_thread(
        assistant_db.is_user_blacklisted,
        uid,
        guild_id=guild_id,
    )


async def reject_if_blacklisted_interaction(
    interaction: discord.Interaction,
    *,
    bot: Any = None,
    settings: Any = None,
) -> bool:
    """Reject a Discord component/slash interaction if the caller is blacklisted."""
    resolved_bot = bot or getattr(interaction, "client", None)
    resolved_settings = settings or getattr(resolved_bot, "settings", None)
    guild_id = getattr(interaction, "guild_id", 0) or 0
    user = getattr(interaction, "user", None)

    if not await is_user_blacklisted_effective(
        resolved_bot,
        resolved_settings,
        user,
        guild_id=guild_id,
    ):
        return False

    response = getattr(interaction, "response", None)
    if response is not None and not response.is_done():
        try:
            await response.send_message(
                "🚫 你目前無法使用此機器人的功能。",
                ephemeral=True,
            )
        except discord.HTTPException:
            pass
    return True


class GuardedView(discord.ui.View):
    """Base View that blocks blacklisted users before any component callback runs."""

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return not await reject_if_blacklisted_interaction(interaction)


class GuardedCommandTree(app_commands.CommandTree):
    """Application CommandTree that enforces global/guild blacklist before any slash command."""

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        resolved_bot = getattr(self, "client", None)
        resolved_settings = getattr(resolved_bot, "settings", None)
        return not await reject_if_blacklisted_interaction(
            interaction,
            bot=resolved_bot,
            settings=resolved_settings,
        )
