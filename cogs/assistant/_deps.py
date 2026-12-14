"""Dynamic dependency resolvers so monkeypatches on cogs.assistant_cog.* reach Mixins."""

import sys

import core.chat_pipeline as _default_chat_pipeline
import engines.assistant_db as _default_assistant_db
import engines.game_wiki_engine as _default_game_wiki_engine


def _get_cog_module():
    return sys.modules.get("cogs.assistant_cog")


def get_assistant_db():
    cog_mod = _get_cog_module()
    if cog_mod is not None and hasattr(cog_mod, "assistant_db"):
        return cog_mod.assistant_db
    return _default_assistant_db


def get_game_wiki_engine():
    cog_mod = _get_cog_module()
    if cog_mod is not None and hasattr(cog_mod, "game_wiki_engine"):
        return cog_mod.game_wiki_engine
    return _default_game_wiki_engine


def get_chat_pipeline():
    cog_mod = _get_cog_module()
    if cog_mod is not None and hasattr(cog_mod, "chat_pipeline"):
        return cog_mod.chat_pipeline
    return _default_chat_pipeline
