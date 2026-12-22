"""Modular Discord Slash Command (app_commands) package for GeminiBot."""

from cogs.slash.adapter import _InteractionContextAdapter, _NoOpTyping
from cogs.slash.admin_and_tourney import SlashAdminTourneyMixin
from cogs.slash.flashcard_and_rpg import SlashFlashcardRpgMixin
from cogs.slash.general_and_wiki import SlashGeneralWikiMixin
from cogs.slash.i18n import _T, BotCommandTranslator
from cogs.slash.prefix_redirect import (
    CHANNEL_SCOPED_PREFIX_COMMANDS,
    PREFIX_TO_SLASH_HINT,
    build_prefix_redirect_message,
)
from cogs.slash.tts_and_voice import SlashTtsVoiceMixin

__all__ = [
    "BotCommandTranslator",
    "_InteractionContextAdapter",
    "_NoOpTyping",
    "_T",
    "CHANNEL_SCOPED_PREFIX_COMMANDS",
    "PREFIX_TO_SLASH_HINT",
    "SlashAdminTourneyMixin",
    "SlashFlashcardRpgMixin",
    "SlashGeneralWikiMixin",
    "SlashTtsVoiceMixin",
    "build_prefix_redirect_message",
]
