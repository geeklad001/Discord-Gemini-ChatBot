"""Interactive UI Views and Embed builders for the Game/Community Wiki (!wiki).

Backward-compatible facade re-exporting all symbols from `cogs.wiki`.
"""

import asyncio
import inspect
import io
from pathlib import Path
from typing import Any, Callable, Optional

import discord

from core.access_control import GuardedView
from core.chat_pipeline import dispatch_wiki_images
from core.config import is_bot_owner, truncate_embed_text
from engines import game_wiki_engine, safety_guardrail

from cogs.wiki import (
    WikiApproveEditModal,
    WikiBrowseView,
    WikiEditProposalModal,
    WikiImagePickerView,
    WikiNewEntryModal,
    WikiOverviewView,
    WikiPendingReviewView,
    WikiRejectReasonModal,
    WikiSearchView,
    _active_pack_display,
    _build_wiki_entry_embed,
    _disable_view_on_timeout,
    _format_diff_preview_block,
    _get_game_wiki_engine,
    _is_contextual_header_line,
    _resolve_browse_categories,
    _safe_codeblock_content,
    _split_long_text_pages,
    build_wiki_disambiguation_embed,
    build_wiki_empty_search_embed,
    build_wiki_import_result_embed,
    build_wiki_list_embed,
    build_wiki_overview_embed,
    build_wiki_pending_submitted_embed,
    build_wiki_replace_embed,
)

__all__ = [
    "GuardedView",
    "WikiApproveEditModal",
    "WikiBrowseView",
    "WikiEditProposalModal",
    "WikiImagePickerView",
    "WikiNewEntryModal",
    "WikiOverviewView",
    "WikiPendingReviewView",
    "WikiRejectReasonModal",
    "WikiSearchView",
    "_active_pack_display",
    "_build_wiki_entry_embed",
    "_disable_view_on_timeout",
    "_format_diff_preview_block",
    "_get_game_wiki_engine",
    "_is_contextual_header_line",
    "_resolve_browse_categories",
    "_safe_codeblock_content",
    "_split_long_text_pages",
    "build_wiki_disambiguation_embed",
    "build_wiki_empty_search_embed",
    "build_wiki_import_result_embed",
    "build_wiki_list_embed",
    "build_wiki_overview_embed",
    "build_wiki_pending_submitted_embed",
    "build_wiki_replace_embed",
    "dispatch_wiki_images",
    "game_wiki_engine",
    "is_bot_owner",
    "safety_guardrail",
    "truncate_embed_text",
]
