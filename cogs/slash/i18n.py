"""Internationalization (EN default + Traditional/Simplified Chinese) helpers for Slash Commands."""

from typing import Optional

import discord
from discord import app_commands


def _T(en: str, zh: str) -> app_commands.locale_str:
    """Create a validated Discord locale_str (EN default, ZH localization) within 1..100 chars."""
    clean_en = (en or "").strip()
    clean_zh = (zh or "").strip()
    if not (1 <= len(clean_en) <= 100):
        raise ValueError(f"English slash string must be 1..100 chars (got {len(clean_en)}): {clean_en!r}")
    if not (1 <= len(clean_zh) <= 100):
        raise ValueError(f"Chinese slash string must be 1..100 chars (got {len(clean_zh)}): {clean_zh!r}")
    return app_commands.locale_str(clean_en, zh=clean_zh)


class BotCommandTranslator(app_commands.Translator):
    """Translates `_T(en, zh)` strings to Chinese for zh-TW / zh-CN clients, keeping EN default elsewhere."""

    async def translate(
        self,
        string: app_commands.locale_str,
        locale: discord.Locale,
        context: app_commands.TranslationContext,
    ) -> Optional[str]:
        if locale in (discord.Locale.taiwan_chinese, discord.Locale.chinese):
            zh = string.extras.get("zh")
            return str(zh) if zh is not None else None
        return None
