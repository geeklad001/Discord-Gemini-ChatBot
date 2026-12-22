"""Only the explicitly configured same-guild Japanese pair shares context."""
from dataclasses import dataclass

import discord


def is_pair_member(channel, settings):
    return bool(
        settings.enable_japanese_mode
        and not isinstance(channel, discord.Thread)
        and settings.target_channel_id
        and getattr(channel, "id", None) in (settings.target_channel_id, settings.tts_channel_id)
    )


def allows_voice(channel):
    return not isinstance(channel, discord.Thread) or not channel.is_private()


@dataclass(frozen=True)
class ChannelRoute:
    origin: object
    main: object
    tts: object | None

    @property
    def history_id(self):
        return self.main.id

    @property
    def paired(self):
        return self.tts is not None

    @classmethod
    def resolve(cls, bot, settings, channel):
        local = cls(channel, channel, None)
        if not is_pair_member(channel, settings) or not settings.tts_channel_id:
            return local
        main = bot.get_channel(settings.target_channel_id)
        tts = bot.get_channel(settings.tts_channel_id)
        if not main or not tts or main.id == tts.id:
            return local
        guild = getattr(getattr(channel, "guild", None), "id", None)
        if isinstance(guild, int) and any(
            getattr(getattr(ch, "guild", None), "id", None) != guild for ch in (main, tts)
        ):
            return local
        from core.chat.prompts import resolve_channel_policy
        for member in (main, tts):
            policy = resolve_channel_policy(member, settings)
            if not policy["is_target"] or policy["mode"] != "japanese":
                return local
        return cls(channel, main, tts)
