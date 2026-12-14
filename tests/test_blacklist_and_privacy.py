"""Comprehensive regression tests for shared-memory co-management, !blacklist & global blocking, and Guild privacy isolation."""

from __future__ import annotations

import importlib
import os
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord
from discord.ext import commands

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from cogs.assistant_cog import AssistantCog
from cogs.flashcard_cog import FlashcardCog
from cogs.rpg_cog import RpgCog
from cogs.setup_cog import SetupCog, SetupPanelView
from cogs.tts_cog import TtsCog
from cogs.wiki_cog import WikiCog
from cogs.wiki_views import WikiPendingReviewView
from core import chat_pipeline, context_summary
from core.access_control import GuardedView, is_user_blacklisted_effective
from core.config import BotSettings
from core.help_embeds import build_admin_help_embed, build_lore_help_embed, build_system_help_embed, resolve_help_topic_key
from core.owner_views import OwnerOnlyDetailView
from engines import assistant_db, assistant_tools, flashcard_engine, game_wiki_engine, rpg_engine, tts_engine


def _make_settings(**overrides) -> BotSettings:
    defaults = dict(
        env_file=".env.community",
        bot_instance_name="PrivacyTestBot",
        discord_bot_token="tok",
        gemini_api_key="key",
        target_channel_id=1001,
        tts_channel_id=1002,
        general_channel_id=1003,
        enable_japanese_mode=False,
        enable_flashcard_mode=True,
        enable_game_wiki=True,
        enable_board_games=False,
        enable_voice_tts=True,
        enable_safety_guardrail=True,
        disable_safety_settings=True,
        tts_api_url="http://127.0.0.1:9880",
        bot_owner_ids=(9000,),
    )
    defaults.update(overrides)
    return BotSettings(**defaults)


def _make_user(
    uid: int,
    name: str,
    *,
    administrator: bool = False,
    manage_guild: bool = False,
    manage_messages: bool = False,
) -> SimpleNamespace:
    return SimpleNamespace(
        id=uid,
        name=name,
        display_name=name,
        bot=False,
        guild_permissions=SimpleNamespace(
            administrator=administrator,
            manage_guild=manage_guild,
            manage_messages=manage_messages,
        ),
        voice=None,
    )


def _make_guild_ctx(
    user: SimpleNamespace,
    *,
    guild_id: int = 500,
    channel_id: int = 1001,
    members: list[SimpleNamespace] | None = None,
    mentions: list[SimpleNamespace] | None = None,
):
    member_map = {m.id: m for m in (members or [])}
    ch = SimpleNamespace(
        id=channel_id,
        name="general",
        mention=f"<#{channel_id}>",
        guild=None,
    )
    guild = MagicMock()
    guild.id = guild_id
    guild.name = f"Guild-{guild_id}"
    guild.me = SimpleNamespace(guild_permissions=SimpleNamespace(connect=True, speak=True))
    guild.voice_channels = []
    guild.channels = [ch]
    guild.get_member = MagicMock(side_effect=lambda uid: member_map.get(uid))
    guild.get_channel = MagicMock(side_effect=lambda cid: ch if cid == channel_id else None)
    guild.get_channel_or_thread = MagicMock(side_effect=lambda cid: ch if cid == channel_id else None)
    ch.guild = guild

    ctx = MagicMock()
    ctx.author = user
    ctx.guild = guild
    ctx.channel = ch
    ctx.message = SimpleNamespace(
        author=user,
        guild=guild,
        channel=ch,
        attachments=[],
        mentions=list(mentions or []),
    )
    ctx.typing = MagicMock(return_value=None)
    ctx.send = AsyncMock(return_value=MagicMock())
    ctx.reply = AsyncMock(return_value=MagicMock())
    return ctx


def _collect_public_text(call_obj) -> str:
    if call_obj is None:
        return ""
    parts: list[str] = []
    for arg in call_obj.args:
        if isinstance(arg, str):
            parts.append(arg)
    kwargs = call_obj.kwargs or {}
    if isinstance(kwargs.get("content"), str):
        parts.append(kwargs["content"])
    embeds: list[discord.Embed] = []
    if isinstance(kwargs.get("embed"), discord.Embed):
        embeds.append(kwargs["embed"])
    if isinstance(kwargs.get("embeds"), (list, tuple)):
        embeds.extend(e for e in kwargs["embeds"] if isinstance(e, discord.Embed))
    for emb in embeds:
        parts.append(emb.title or "")
        parts.append(emb.description or "")
        if emb.footer and emb.footer.text:
            parts.append(emb.footer.text)
        for f in emb.fields:
            parts.append(f.name or "")
            parts.append(f.value or "")
    return "\n".join(parts)


class _IsolatedDbMixin:
    def _setup_isolated_db(self, db_name: str = "test_bl_privacy.db", enable_jp: str = "false"):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.orig_db_dir = assistant_db.DB_DIR
        self.orig_data_dir = assistant_db.DATA_DIR
        self.orig_imports_dir = assistant_db.IMPORTS_DIR
        self.orig_media_dir = assistant_db.MEDIA_DIR

        tmp_path = Path(self.tmpdir.name)
        assistant_db.DB_DIR = tmp_path
        assistant_db.DATA_DIR = tmp_path
        assistant_db.IMPORTS_DIR = tmp_path / "imports"
        assistant_db.MEDIA_DIR = tmp_path / "media"
        flashcard_engine.IMPORTS_DIR = assistant_db.IMPORTS_DIR
        flashcard_engine.MEDIA_DIR = assistant_db.MEDIA_DIR

        assistant_db._initialized_dbs.clear()
        with assistant_db._blacklist_lock:
            assistant_db._blacklist_cache.clear()
        tts_engine._initialized_tts_dbs.clear()
        flashcard_engine._initialized_dbs.clear()
        rpg_engine._initialized_rpg_dbs.clear()
        chat_pipeline.channel_reset_timestamps.clear()
        context_summary._inflight_channels.clear()
        context_summary._last_refresh_at.clear()

        self.env_patch = patch.dict(
            os.environ,
            {
                "DB_NAME": db_name,
                "ENABLE_JAPANESE_MODE": enable_jp,
                "ENABLE_SAFETY_GUARDRAIL": "true",
            },
        )
        self.env_patch.start()
        assistant_db.init_db()

    def _teardown_isolated_db(self):
        self.env_patch.stop()
        assistant_db._initialized_dbs.clear()
        with assistant_db._blacklist_lock:
            assistant_db._blacklist_cache.clear()
        tts_engine._initialized_tts_dbs.clear()
        flashcard_engine._initialized_dbs.clear()
        rpg_engine._initialized_rpg_dbs.clear()
        chat_pipeline.channel_reset_timestamps.clear()
        context_summary._inflight_channels.clear()
        context_summary._last_refresh_at.clear()

        assistant_db.DB_DIR = self.orig_db_dir
        assistant_db.DATA_DIR = self.orig_data_dir
        assistant_db.IMPORTS_DIR = self.orig_imports_dir
        assistant_db.MEDIA_DIR = self.orig_media_dir
        flashcard_engine.IMPORTS_DIR = self.orig_imports_dir
        flashcard_engine.MEDIA_DIR = self.orig_media_dir
        self.tmpdir.cleanup()


class TestSharedMemoryAndPersonalIsolation(unittest.IsolatedAsyncioTestCase, _IsolatedDbMixin):
    def setUp(self):
        self._setup_isolated_db("test_shared_mem.db")

    def tearDown(self):
        self._teardown_isolated_db()

    async def test_shared_co_management_and_personal_isolation_across_db_tools_and_cog(self):
        user_a = _make_user(101, "UserA")
        user_b = _make_user(202, "UserB")
        mod_user = _make_user(303, "ModUser", manage_messages=True)

        # 1. DB layer: User A creates shared & personal memories
        shared_res = assistant_db.save_memory("每週五晚間九點團練", user_name="UserA", user_id=101, scope="shared")
        personal_res = assistant_db.save_memory("我不吃香菜", user_name="UserA", user_id=101, scope="personal")
        sid = shared_res["id"]
        pid = personal_res["id"]

        # User B (regular member) can edit & delete User A's shared memory
        upd_shared = assistant_db.save_memory(
            "改為每週六晚間八點團練",
            user_name="UserB",
            user_id=202,
            replace_id=sid,
            is_admin_or_owner=False,
        )
        self.assertTrue(upd_shared["ok"])
        self.assertEqual(assistant_db.get_memory_by_id(sid)["content"], "改為每週六晚間八點團練")

        # User B CANNOT edit or delete User A's personal memory
        upd_personal_b = assistant_db.save_memory(
            "竄改個人喜好",
            user_name="UserB",
            user_id=202,
            replace_id=pid,
            is_admin_or_owner=False,
        )
        self.assertFalse(upd_personal_b["ok"])
        self.assertEqual(upd_personal_b["status"], "forbidden")

        del_personal_b, _, _ = assistant_db.delete_memory_with_permission(
            pid, requester_id=202, requester_name="UserB", is_admin_or_owner=False
        )
        self.assertFalse(del_personal_b)

        # Mod can edit & delete User A's personal memory
        upd_personal_mod = assistant_db.save_memory(
            "管理員整理個人備註",
            user_name="ModUser",
            user_id=303,
            replace_id=pid,
            is_admin_or_owner=True,
        )
        self.assertTrue(upd_personal_mod["ok"])

        # 2. Tool layer (record_memory / forget_memory)
        msg_b = SimpleNamespace(author=user_b)
        tok = assistant_tools.current_discord_msg.set(msg_b)
        try:
            with patch.dict(os.environ, {"ENABLE_JAPANESE_MODE": "false", "ENABLE_SAFETY_GUARDRAIL": "true"}):
                tool_edit_shared = assistant_tools.record_memory("改為每週日晚間八點", replace_id=sid)
                self.assertIn("已覆寫共用記憶", tool_edit_shared)

                tool_edit_personal = assistant_tools.record_memory("偷改", replace_id=pid)
                self.assertIn("權限不足", tool_edit_personal)

                tool_del_personal = assistant_tools.forget_memory(pid)
                self.assertIn("無法刪除", tool_del_personal)

                tool_del_shared = assistant_tools.forget_memory(sid)
                self.assertIn("已刪除共用記憶", tool_del_shared)
                self.assertIsNone(assistant_db.get_memory_by_id(sid))
        finally:
            assistant_tools.current_discord_msg.reset(tok)

        # 3. Cog layer (!memory edit / !forget)
        shared_2 = assistant_db.save_memory("公用筆記 A", user_name="UserA", user_id=101, scope="shared")["id"]
        settings = _make_settings(enable_japanese_mode=False)
        bot = commands.Bot(command_prefix="!", intents=discord.Intents.none(), help_command=None)
        bot.is_owner = AsyncMock(return_value=False)
        cog = AssistantCog(bot, settings, MagicMock())
        with patch.object(cog.reminder_check_loop, "start"):
            await bot.add_cog(cog)
        try:
            ctx_b = _make_guild_ctx(user_b)
            await cog.memory_command.callback(cog, ctx_b, action="edit", arg=f"{shared_2} 公用筆記 B")
            self.assertIn("已更新**共用記憶**", ctx_b.send.call_args.args[0])

            ctx_b.send.reset_mock()
            await cog.memory_command.callback(cog, ctx_b, action="edit", arg=f"{pid} 偷改個人")
            self.assertIn("權限不足", ctx_b.send.call_args.args[0])

            ctx_b.send.reset_mock()
            await cog.forget_shortcut.callback(cog, ctx_b, memory_id=str(pid))
            self.assertIn("權限不足", ctx_b.send.call_args.args[0])

            ctx_b.send.reset_mock()
            await cog.forget_shortcut.callback(cog, ctx_b, memory_id=str(shared_2))
            self.assertIn("已從共用長期記憶庫刪除", ctx_b.send.call_args.args[0])

            ctx_mod = _make_guild_ctx(mod_user)
            await cog.forget_shortcut.callback(cog, ctx_mod, memory_id=str(pid))
            self.assertIn("已從個人長期記憶庫刪除", ctx_mod.send.call_args.args[0])
        finally:
            await cog.cog_unload()
            await bot.close()


class TestBlacklistAndGlobalBlocking(unittest.IsolatedAsyncioTestCase, _IsolatedDbMixin):
    def setUp(self):
        self._setup_isolated_db("test_bl_a.db")

    def tearDown(self):
        self._teardown_isolated_db()

    def test_blacklist_db_crud_and_db_switch_cache_isolation(self):
        # Global vs per-guild in DB A
        entry_g1 = assistant_db.add_bot_blacklist(
            111, guild_id=100, user_name="Bad1", reason="刷屏", added_by_id=9000, added_by_name="Owner"
        )
        self.assertEqual(entry_g1["guild_id"], 100)
        self.assertTrue(assistant_db.is_user_blacklisted(111, guild_id=100))
        self.assertFalse(assistant_db.is_user_blacklisted(111, guild_id=200))

        assistant_db.add_bot_blacklist(
            222, guild_id=0, user_name="GlobalBad", reason="全服惡意", added_by_id=9000, added_by_name="Owner"
        )
        self.assertTrue(assistant_db.is_user_blacklisted(222, guild_id=100))
        self.assertTrue(assistant_db.is_user_blacklisted(222, guild_id=200))
        self.assertIsNotNone(assistant_db.get_bot_blacklist_entry(222, guild_id=100))

        guild100_only = assistant_db.list_bot_blacklist(guild_id=100, include_global=False)
        self.assertEqual([e["user_id"] for e in guild100_only], [111])
        guild100_with_global = assistant_db.list_bot_blacklist(guild_id=100, include_global=True)
        self.assertEqual({e["user_id"] for e in guild100_with_global}, {111, 222})

        # Switching DB_NAME must isolate blacklist cache completely
        with patch.dict(os.environ, {"DB_NAME": "test_bl_b.db"}):
            assistant_db.init_db()
            self.assertFalse(assistant_db.is_user_blacklisted(111, guild_id=100))
            self.assertFalse(assistant_db.is_user_blacklisted(222, guild_id=100))
            self.assertEqual(assistant_db.list_bot_blacklist(), [])

        # Back in DB A, cache & DB still match and remove works
        self.assertTrue(assistant_db.is_user_blacklisted(111, guild_id=100))
        self.assertTrue(assistant_db.remove_bot_blacklist(111, guild_id=100))
        self.assertFalse(assistant_db.is_user_blacklisted(111, guild_id=100))
        self.assertFalse(assistant_db.remove_bot_blacklist(111, guild_id=100))

    async def test_owner_immunity_and_blacklist_command_guardrails(self):
        settings = _make_settings(bot_owner_ids=(9000,))
        bot = MagicMock()
        bot.is_owner = AsyncMock(return_value=False)
        bot.user = SimpleNamespace(id=8888, display_name="TestBot")
        bot.get_user = MagicMock(return_value=None)
        cog = AssistantCog(bot, settings, MagicMock())

        owner_user = _make_user(9000, "Owner")
        admin_1 = _make_user(301, "Admin1", administrator=True)
        admin_2 = _make_user(302, "Admin2", manage_guild=True)
        normal_a = _make_user(1010101, "NormalA")
        normal_b = _make_user(2020202, "NormalB")
        members = [owner_user, admin_1, admin_2, normal_a, normal_b]

        try:
            # Bot Owner is ALWAYS immune even if forcibly added to DB blacklist
            assistant_db.add_bot_blacklist(9000, guild_id=0, reason="誤封")
            self.assertFalse(await is_user_blacklisted_effective(bot, settings, owner_user, guild_id=500))
            assistant_db.remove_bot_blacklist(9000, guild_id=0)

            # Regular user cannot run !blacklist
            ctx_user = _make_guild_ctx(normal_a, members=members)
            await cog.blacklist_command.callback(cog, ctx_user, action="list")
            self.assertIn("🔒", ctx_user.send.call_args.args[0])

            # Guardrail: cannot blacklist self, bot self, bot owner, or another guild admin
            ctx_admin = _make_guild_ctx(admin_1, members=members)
            await cog.blacklist_command.callback(cog, ctx_admin, action="add", arg="301")
            self.assertIn("不能將自己", ctx_admin.send.call_args.args[0])

            ctx_admin.send.reset_mock()
            await cog.blacklist_command.callback(cog, ctx_admin, action="add", arg="8888")
            self.assertIn("機器人自己", ctx_admin.send.call_args.args[0])

            ctx_admin.send.reset_mock()
            await cog.blacklist_command.callback(cog, ctx_admin, action="add", arg="9000")
            self.assertIn("機器人擁有者", ctx_admin.send.call_args.args[0])

            ctx_admin.send.reset_mock()
            await cog.blacklist_command.callback(cog, ctx_admin, action="add", arg="302")
            self.assertIn("其他管理員", ctx_admin.send.call_args.args[0])

            # Non-owner admin cannot set global blacklist
            ctx_admin.send.reset_mock()
            await cog.blacklist_command.callback(cog, ctx_admin, action="add", arg="global 1010101 鬧事")
            self.assertIn("僅限機器人擁有者", ctx_admin.send.call_args.args[0])

            # Admin can blacklist normal user per-guild
            ctx_admin.send.reset_mock()
            await cog.blacklist_command.callback(cog, ctx_admin, action="add", arg="<@1010101> 刷屏")
            self.assertIn("本伺服器黑名單", ctx_admin.send.call_args.args[0])
            self.assertTrue(assistant_db.is_user_blacklisted(1010101, guild_id=500))

            # Owner can add global blacklist; !blacklist list in guild hides global entries from public embed
            ctx_owner = _make_guild_ctx(owner_user, members=members)
            await cog.blacklist_command.callback(cog, ctx_owner, action="add", arg="global 2020202 跨服騷擾")
            self.assertIn("全服黑名單", ctx_owner.send.call_args.args[0])

            ctx_admin.send.reset_mock()
            await cog.blacklist_command.callback(cog, ctx_admin, action="list")
            admin_list_emb = ctx_admin.send.call_args.kwargs["embed"]
            admin_list_text = f"{admin_list_emb.title} {admin_list_emb.description}"
            self.assertIn("1010101", admin_list_text)
            self.assertNotIn("2020202", admin_list_text)
            self.assertNotIn("跨服騷擾", admin_list_text)
            self.assertNotIn("view", ctx_admin.send.call_args.kwargs)

            ctx_owner.send.reset_mock()
            await cog.blacklist_command.callback(cog, ctx_owner, action="list")
            owner_public_emb = ctx_owner.send.call_args.kwargs["embed"]
            owner_public_text = f"{owner_public_emb.title} {owner_public_emb.description}"
            self.assertIn("1010101", owner_public_text)
            self.assertNotIn("2020202", owner_public_text)
            self.assertNotIn("跨服騷擾", owner_public_text)
            detail_view = ctx_owner.send.call_args.kwargs["view"]
            self.assertIsInstance(detail_view, OwnerOnlyDetailView)

            btn = next(c for c in detail_view.children if isinstance(c, discord.ui.Button))
            non_owner_inter = MagicMock()
            non_owner_inter.user = admin_1
            non_owner_inter.response = MagicMock()
            non_owner_inter.response.send_message = AsyncMock()
            await btn.callback(non_owner_inter)
            self.assertTrue(non_owner_inter.response.send_message.call_args.kwargs["ephemeral"])

            owner_inter = MagicMock()
            owner_inter.user = owner_user
            owner_inter.response = MagicMock()
            owner_inter.response.send_message = AsyncMock()
            await btn.callback(owner_inter)
            self.assertTrue(owner_inter.response.send_message.call_args.kwargs["ephemeral"])
            self.assertIn("2020202", owner_inter.response.send_message.call_args.kwargs["embed"].description)

            # Removing global entry via non-global remove tells admin/owner appropriately
            ctx_admin.send.reset_mock()
            await cog.blacklist_command.callback(cog, ctx_admin, action="remove", arg="2020202")
            self.assertIn("全服封鎖", ctx_admin.send.call_args.args[0])

            ctx_owner.send.reset_mock()
            await cog.blacklist_command.callback(cog, ctx_owner, action="remove", arg="global 2020202")
            self.assertIn("全服黑名單", ctx_owner.send.call_args.args[0])
            self.assertFalse(assistant_db.is_user_blacklisted(2020202, guild_id=500))
        finally:
            pass

    async def test_bot_global_check_on_message_and_guarded_view(self):
        settings = _make_settings(
            enable_flashcard_mode=False,
            enable_game_wiki=False,
            enable_board_games=False,
            enable_voice_tts=False,
            disable_prefix_commands=False,
            bot_owner_ids=(9000,),
        )
        blocked_user = _make_user(777, "BlockedUser")
        normal_user = _make_user(888, "NormalUser")
        owner_user = _make_user(9000, "Owner")

        assistant_db.add_bot_blacklist(777, guild_id=500, reason="封鎖測試")
        assistant_db.add_bot_blacklist(9000, guild_id=0, reason="擁有者應免疫")

        # Test GuardedView.interaction_check directly
        view = GuardedView(timeout=30.0)
        blocked_inter = MagicMock()
        blocked_inter.client = SimpleNamespace(settings=settings, is_owner=AsyncMock(return_value=False))
        blocked_inter.guild_id = 500
        blocked_inter.user = blocked_user
        blocked_inter.response = MagicMock()
        blocked_inter.response.is_done = MagicMock(return_value=False)
        blocked_inter.response.send_message = AsyncMock()
        self.assertFalse(await view.interaction_check(blocked_inter))
        blocked_inter.response.send_message.assert_awaited_once()
        self.assertTrue(blocked_inter.response.send_message.call_args.kwargs["ephemeral"])

        owner_inter = MagicMock()
        owner_inter.client = SimpleNamespace(settings=settings, is_owner=AsyncMock(return_value=False))
        owner_inter.guild_id = 500
        owner_inter.user = owner_user
        owner_inter.response = MagicMock()
        owner_inter.response.is_done = MagicMock(return_value=False)
        owner_inter.response.send_message = AsyncMock()
        self.assertTrue(await view.interaction_check(owner_inter))
        owner_inter.response.send_message.assert_not_awaited()

        # Test bot.py global check & on_message in full isolation
        sys.modules.pop("bot", None)
        try:
            with patch("core.config.init_runtime_env", return_value=".env.example"), \
                 patch("core.config.load_settings", return_value=settings), \
                 patch("google.genai.Client", return_value=MagicMock()):
                bot_mod = importlib.import_module("bot")

            # @bot.check (_global_blacklist_check)
            ctx_blocked = SimpleNamespace(author=blocked_user, guild=SimpleNamespace(id=500))
            ctx_normal = SimpleNamespace(author=normal_user, guild=SimpleNamespace(id=500))
            ctx_owner = SimpleNamespace(author=owner_user, guild=SimpleNamespace(id=500))
            self.assertFalse(await bot_mod._global_blacklist_check(ctx_blocked))
            self.assertTrue(await bot_mod._global_blacklist_check(ctx_normal))
            self.assertTrue(await bot_mod._global_blacklist_check(ctx_owner))

            # on_message silently ignores blacklisted user for commands, proxy TTS, and AI chat
            fake_tts_cog = MagicMock()
            fake_tts_cog.handle_proxy_message = AsyncMock()
            with patch.object(bot_mod.bot, "process_commands", new=AsyncMock()) as mock_proc, \
                 patch.object(bot_mod.bot, "get_cog", return_value=fake_tts_cog), \
                 patch.object(bot_mod, "handle_general_chat", new=AsyncMock()) as mock_chat:
                bot_mod.settings.enable_voice_tts = True
                channel = SimpleNamespace(id=1001, send=AsyncMock())

                # Blacklisted command
                msg_cmd = SimpleNamespace(
                    author=blocked_user,
                    guild=SimpleNamespace(id=500),
                    channel=channel,
                    content="!help",
                    clean_content="!help",
                    attachments=[],
                    stickers=[],
                )
                await bot_mod.on_message(msg_cmd)
                mock_proc.assert_not_awaited()

                # Blacklisted chat / TTS proxy
                msg_chat = SimpleNamespace(
                    author=blocked_user,
                    guild=SimpleNamespace(id=500),
                    channel=channel,
                    content="哈囉有人嗎",
                    clean_content="哈囉有人嗎",
                    attachments=[],
                    stickers=[],
                )
                await bot_mod.on_message(msg_chat)
                fake_tts_cog.handle_proxy_message.assert_not_awaited()
                mock_chat.assert_not_awaited()

                # Normal user command & chat proceed normally
                msg_ok_cmd = SimpleNamespace(
                    author=normal_user,
                    guild=SimpleNamespace(id=500),
                    channel=channel,
                    content="!help",
                    clean_content="!help",
                    attachments=[],
                    stickers=[],
                )
                await bot_mod.on_message(msg_ok_cmd)
                mock_proc.assert_awaited_once_with(msg_ok_cmd)

                msg_ok_chat = SimpleNamespace(
                    author=normal_user,
                    guild=SimpleNamespace(id=500),
                    channel=channel,
                    content="今天天氣不錯",
                    clean_content="今天天氣不錯",
                    attachments=[],
                    stickers=[],
                )
                await bot_mod.on_message(msg_ok_chat)
                fake_tts_cog.handle_proxy_message.assert_awaited_once_with(msg_ok_chat)
                mock_chat.assert_awaited_once()
        finally:
            bot_mod_ref = sys.modules.pop("bot", None)
            if bot_mod_ref is not None and hasattr(bot_mod_ref, "bot"):
                try:
                    await bot_mod_ref.bot.close()
                except Exception:
                    pass


class TestGuildPrivacyIsolation(unittest.IsolatedAsyncioTestCase, _IsolatedDbMixin):
    def setUp(self):
        self._setup_isolated_db("test_privacy.db")
        tts_engine.init_tts_tables()
        flashcard_engine.init_flashcard_tables()
        rpg_engine.init_rpg_tables()
        game_wiki_engine.init_wiki_staging_tables()

    def tearDown(self):
        self._teardown_isolated_db()

    @staticmethod
    def _forbidden_tokens(allow_user_txt_hint: bool = False) -> tuple[str, ...]:
        tokens = [
            ".env",
            "gemini-",
            "PRIMARY_MODEL",
            "FALLBACK_MODELS",
            "VRAM",
            "NVIDIA",
            "F5-TTS",
            "SLIDING_WINDOW_LIMIT",
            "THREAD_WINDOW_LIMIT",
            "ENABLE_ROLLING_SUMMARY",
            "data/imports",
            "export_wiki_pending.py",
            "manage_messages",
            "manage_guild",
            "administrator",
            "Traceback",
            "C:\\Users\\",
            "/home/",
            "general_prompt",
            "system_prompt",
        ]
        if not allow_user_txt_hint:
            tokens.append(".txt")
        return tuple(tokens)

    def _assert_no_leak(self, text: str, *, allow_user_txt_hint: bool = False, label: str = ""):
        for tok in self._forbidden_tokens(allow_user_txt_hint=allow_user_txt_hint):
            self.assertNotIn(tok, text, msg=f"[{label}] Public output leaked {tok!r}: {text}")

    async def _assert_owner_button_roundtrip(
        self,
        view: discord.ui.View,
        owner_user: SimpleNamespace,
        non_owner_user: SimpleNamespace,
    ) -> dict:
        self.assertIsInstance(view, OwnerOnlyDetailView)
        btn = next(c for c in view.children if isinstance(c, discord.ui.Button))

        non_owner_inter = MagicMock()
        non_owner_inter.user = non_owner_user
        non_owner_inter.response = MagicMock()
        non_owner_inter.response.send_message = AsyncMock()
        await btn.callback(non_owner_inter)
        self.assertTrue(non_owner_inter.response.send_message.call_args.kwargs["ephemeral"])
        self.assertIn("僅限機器人擁有者", non_owner_inter.response.send_message.call_args.args[0])

        owner_inter = MagicMock()
        owner_inter.user = owner_user
        owner_inter.response = MagicMock()
        owner_inter.response.send_message = AsyncMock()
        owner_inter.original_response = AsyncMock(return_value=MagicMock())
        await btn.callback(owner_inter)
        kwargs = owner_inter.response.send_message.call_args.kwargs
        self.assertTrue(kwargs["ephemeral"])
        return kwargs

    async def test_all_sensitive_commands_isolate_implementation_details_in_guild(self):
        settings = _make_settings(bot_owner_ids=(9000,))
        owner_user = _make_user(9000, "Owner")
        admin_user = _make_user(303, "Admin", administrator=True, manage_guild=True, manage_messages=True)
        normal_user = _make_user(101, "NormalUser")

        async def _fake_model_pager():
            yield SimpleNamespace(name="models/gemini-flash-lite-latest", supported_actions=["generateContent"])
            yield SimpleNamespace(name="models/gemini-4-hydrogen", supported_actions=["generateContent"])

        fake_client = SimpleNamespace(
            aio=SimpleNamespace(
                models=SimpleNamespace(
                    list=MagicMock(side_effect=lambda: _fake_model_pager()),
                    generate_content=AsyncMock(return_value=SimpleNamespace(text="OK")),
                )
            )
        )
        bot = commands.Bot(command_prefix="!", intents=discord.Intents.none(), help_command=None)
        bot.is_owner = AsyncMock(return_value=False)
        bot.get_channel = MagicMock(return_value=None)

        assistant_cog = AssistantCog(bot, settings, MagicMock(), gemini_client=fake_client)
        setup_cog = SetupCog(bot, settings, MagicMock(), gemini_client=fake_client)
        tts_cog = TtsCog(bot, settings, MagicMock())
        wiki_cog = WikiCog(bot, fake_client, settings, MagicMock())
        flashcard_cog = FlashcardCog(bot, fake_client, settings, MagicMock())
        rpg_cog = RpgCog(bot, settings, MagicMock(), gemini_client=fake_client)

        tts_cog.synthesizer.fetch_f5_voices = AsyncMock(return_value=[])
        tts_cog.synthesizer.check_f5_health = AsyncMock(
            return_value={
                "status": "online",
                "model_loaded": True,
                "device": "cuda",
                "gpu_name": "NVIDIA RTX 4090",
                "vram_allocated_gb": 2.5,
                "total_vram_gb": 24.0,
                "idle_unload_seconds": 0,
                "preload_on_startup": True,
                "offline_first": True,
                "public_voice_count": 2,
                "total_voice_count": 7,
            }
        )
        tts_cog.synthesizer.preload_f5_model = AsyncMock(
            return_value={
                "vram_allocated_gb": 2.5,
                "total_vram_gb": 24.0,
                "load_seconds": 1.2,
                "loaded_from_local_cache": True,
                "already_loaded": False,
            }
        )
        tts_cog.synthesizer.update_f5_config = AsyncMock(return_value={"ok": True})
        tts_cog.synthesizer.unload_f5_model = AsyncMock(return_value={"was_loaded": True, "vram_allocated_gb": 0.0})
        tts_cog.synthesizer.reload_f5_voices = AsyncMock(return_value={"public_voice_count": 2, "total_voice_count": 7})

        assistant_db.upsert_channel_summary(
            1001, "- 聊過遊戲", 15, datetime(2026, 6, 1, 13, 0, tzinfo=timezone.utc).isoformat(), 12
        )

        try:
            # 1. !reload
            ctx_owner = _make_guild_ctx(owner_user)
            with patch("cogs.assistant_cog.game_wiki_engine.load_wiki_entries", return_value=[{"id": "w1"}]):
                await assistant_cog.reload_command.callback(assistant_cog, ctx_owner)
            self._assert_no_leak(_collect_public_text(ctx_owner.send.call_args), label="!reload")
            ephem_reload = await self._assert_owner_button_roundtrip(
                ctx_owner.send.call_args.kwargs["view"], owner_user, normal_user
            )
            self.assertIn(".txt", ephem_reload["embed"].fields[0].value)

            # 2. !models
            ctx_owner.send.reset_mock()
            await assistant_cog.models_command.callback(assistant_cog, ctx_owner)
            self._assert_no_leak(_collect_public_text(ctx_owner.send.call_args), label="!models")
            ephem_models = await self._assert_owner_button_roundtrip(
                ctx_owner.send.call_args.kwargs["view"], owner_user, normal_user
            )
            self.assertIn("PRIMARY_MODEL", ephem_models["embed"].fields[0].value)

            # 3. !setup & !setup check
            ctx_owner.send.reset_mock()
            await setup_cog.setup_command.callback(setup_cog, ctx_owner, action=None)
            self._assert_no_leak(_collect_public_text(ctx_owner.send.call_args), label="!setup")
            ephem_setup = await self._assert_owner_button_roundtrip(
                ctx_owner.send.call_args.kwargs["view"], owner_user, normal_user
            )
            self.assertIsInstance(ephem_setup["view"], SetupPanelView)

            ctx_owner.send.reset_mock()
            with patch("cogs.setup_cog.shutil.which", return_value="ffmpeg"):
                await setup_cog.setup_command.callback(setup_cog, ctx_owner, action="check")
            self._assert_no_leak(_collect_public_text(ctx_owner.send.call_args), label="!setup check")
            ephem_check = await self._assert_owner_button_roundtrip(
                ctx_owner.send.call_args.kwargs["view"], owner_user, normal_user
            )
            self.assertEqual(ephem_check["view"].active_tab, "health")

            # 4. !context
            ctx_owner.send.reset_mock()
            await assistant_cog.context_command.callback(assistant_cog, ctx_owner)
            self._assert_no_leak(_collect_public_text(ctx_owner.send.call_args), label="!context")
            ephem_ctx = await self._assert_owner_button_roundtrip(
                ctx_owner.send.call_args.kwargs["view"], owner_user, normal_user
            )
            self.assertIn("SLIDING_WINDOW_LIMIT", ephem_ctx["embed"].fields[0].value)

            # 5. !tts status / preload / keepalive / unload / reloadvoices
            ctx_owner.send.reset_mock()
            await tts_cog.tts_command.callback(tts_cog, ctx_owner, action="status")
            self._assert_no_leak(_collect_public_text(ctx_owner.send.call_args), label="!tts status")
            ephem_tts_status = await self._assert_owner_button_roundtrip(
                ctx_owner.send.call_args.kwargs["view"], owner_user, normal_user
            )
            self.assertIn("NVIDIA RTX 4090", ephem_tts_status["embed"].description)

            for sub_act, sub_arg in (
                ("preload", None),
                ("keepalive", None),
                ("keepalive", "on"),
                ("unload", None),
                ("reloadvoices", None),
            ):
                ctx_owner.send.reset_mock()
                await tts_cog.tts_command.callback(tts_cog, ctx_owner, action=sub_act, arg=sub_arg)
                self._assert_no_leak(_collect_public_text(ctx_owner.send.call_args), label=f"!tts {sub_act}")
                ephem_sub = await self._assert_owner_button_roundtrip(
                    ctx_owner.send.call_args.kwargs["view"], owner_user, normal_user
                )
                self.assertIn("F5-TTS", f"{ephem_sub['embed'].title} {ephem_sub['embed'].description}")

            # 6. !wiki pending (public embed has no file paths; owner path button reveals ephemerally)
            fake_sub = {
                "id": 42,
                "action_type": "replace",
                "submitter_name": "WikiUser",
                "submitter_id": 101,
                "created_at": "2026-06-01 12:00",
                "target_entry_id": "entry_1",
                "target_entry_name": "測試條目",
                "target_source_file": "wiki_pack.json",
                "proposed_title": "測試條目",
                "proposed_keywords": "測試",
                "reason_or_source": "勘誤",
                "diff_text": "--- old\n+++ new\n- a\n+ b",
                "added_lines": 1,
                "removed_lines": 1,
            }
            ctx_admin = _make_guild_ctx(admin_user)
            with patch("cogs.wiki_cog.game_wiki_engine.list_wiki_pending_submissions", return_value=[fake_sub]):
                await wiki_cog.wiki_command.callback(wiki_cog, ctx_admin, query="pending")
            self._assert_no_leak(_collect_public_text(ctx_admin.send.call_args), label="!wiki pending")
            pending_view = ctx_admin.send.call_args.kwargs["view"]
            self.assertIsInstance(pending_view, WikiPendingReviewView)

            path_btn = next(
                c for c in pending_view.children if isinstance(c, discord.ui.Button) and "檔案路徑" in (c.label or "")
            )
            fake_paths = {
                "entries_dir": str(Path(self.tmpdir.name) / "wiki"),
                "community_wiki_path": str(Path(self.tmpdir.name) / "wiki" / "community_entries.json"),
            }
            with patch("cogs.wiki_views.game_wiki_engine.resolve_wiki_paths", return_value=fake_paths):
                non_owner_inter = MagicMock()
                non_owner_inter.user = admin_user
                non_owner_inter.guild_id = 500
                non_owner_inter.client = SimpleNamespace(settings=settings, is_owner=AsyncMock(return_value=False))
                non_owner_inter.response = MagicMock()
                non_owner_inter.response.is_done = MagicMock(return_value=False)
                non_owner_inter.response.send_message = AsyncMock()
                await path_btn.callback(non_owner_inter)
                self.assertTrue(non_owner_inter.response.send_message.call_args.kwargs["ephemeral"])
                self.assertIn("僅限機器人擁有者", non_owner_inter.response.send_message.call_args.args[0])

                owner_inter = MagicMock()
                owner_inter.user = owner_user
                owner_inter.guild_id = 500
                owner_inter.client = SimpleNamespace(settings=settings, is_owner=AsyncMock(return_value=False))
                owner_inter.response = MagicMock()
                owner_inter.response.is_done = MagicMock(return_value=False)
                owner_inter.response.send_message = AsyncMock()
                await path_btn.callback(owner_inter)
                self.assertTrue(owner_inter.response.send_message.call_args.kwargs["ephemeral"])
                self.assertIn("export_wiki_pending.py", owner_inter.response.send_message.call_args.args[0])

            # 7. !card import guide (public hides data/imports; owner button reveals ephemerally)
            flashcard_engine.IMPORTS_DIR.mkdir(parents=True, exist_ok=True)
            (flashcard_engine.IMPORTS_DIR / "sample_vocab.txt").write_text("桜 - さくら - 櫻花", encoding="utf-8")
            ctx_owner.send.reset_mock()
            await flashcard_cog.card_command.callback(flashcard_cog, ctx_owner, subcmd="import")
            self._assert_no_leak(
                _collect_public_text(ctx_owner.send.call_args),
                allow_user_txt_hint=True,
                label="!card import",
            )
            ephem_card = await self._assert_owner_button_roundtrip(
                ctx_owner.send.call_args.kwargs["view"], owner_user, normal_user
            )
            self.assertIn("data/imports", ephem_card["embed"].description)

            # 8. !lore import guide (public hides data/imports & internal paths)
            ctx_owner.send.reset_mock()
            await rpg_cog.lore_command.callback(rpg_cog, ctx_owner, action="import")
            self._assert_no_leak(
                _collect_public_text(ctx_owner.send.call_args),
                allow_user_txt_hint=True,
                label="!lore import",
            )

            # 9. Help embeds & aliases reflect blacklist + shared memory co-management without leaking internals
            for alias in ("blacklist", "bl", "黑名單", "封鎖"):
                topic_key, notice = resolve_help_topic_key(settings, alias)
                self.assertEqual(topic_key, "admin")
                self.assertIsNone(notice)

            lore_text = " ".join(f"{f.name} {f.value}" for f in build_lore_help_embed().fields)
            self.assertIn("共用記憶", lore_text)
            self.assertIn("個人記憶僅限本人或管理員", lore_text)

            admin_text = " ".join(f"{f.name} {f.value}" for f in build_admin_help_embed(settings).fields)
            sys_text = " ".join(f"{f.name} {f.value}" for f in build_system_help_embed(settings).fields)
            for txt in (admin_text, sys_text):
                self.assertIn("/blacklist", txt)
                self.assertNotIn("Git Diff", txt)
                self.assertNotIn("Flash-Lite", txt)
                self.assertNotIn("data/imports", txt)
        finally:
            await bot.close()

    async def test_todo_and_remind_list_remain_public_for_non_owners(self):
        settings = _make_settings(bot_owner_ids=(9000,))
        normal_user = _make_user(101, "NormalUser")
        bot = commands.Bot(command_prefix="!", intents=discord.Intents.none(), help_command=None)
        bot.is_owner = AsyncMock(return_value=False)
        assistant_cog = AssistantCog(bot, settings, MagicMock())

        assistant_db.add_todo("買鮮奶", user_name="NormalUser")
        assistant_db.add_reminder(
            1001,
            normal_user.id,
            "NormalUser",
            "2099-01-01T12:00:00+08:00",
            "開會提醒",
        )

        def _make_ctx(author):
            guild = SimpleNamespace(id=500, name="Guild")
            ch = SimpleNamespace(id=1001, guild=guild)
            ctx = MagicMock()
            ctx.author = author
            ctx.channel = ch
            ctx.guild = guild
            ctx.send = AsyncMock(return_value=MagicMock())
            return ctx

        try:
            # 1. !todo
            ctx_todo = _make_ctx(normal_user)
            await assistant_cog.todo_command.callback(assistant_cog, ctx_todo)
            kw_todo = ctx_todo.send.call_args.kwargs
            self.assertIn("embed", kw_todo)
            self.assertNotIn("view", kw_todo)
            self.assertIn("買鮮奶", kw_todo["embed"].description)

            # 2. !todo all
            ctx_todo_all = _make_ctx(normal_user)
            await assistant_cog.todo_command.callback(assistant_cog, ctx_todo_all, action="all")
            kw_all = ctx_todo_all.send.call_args.kwargs
            self.assertIn("embed", kw_all)
            self.assertNotIn("view", kw_all)
            self.assertIn("買鮮奶", kw_all["embed"].description)

            # 3. !remind list
            ctx_rem = _make_ctx(normal_user)
            await assistant_cog.remind_command.callback(assistant_cog, ctx_rem, time_spec="list")
            kw_rem = ctx_rem.send.call_args.kwargs
            self.assertIn("embed", kw_rem)
            self.assertNotIn("view", kw_rem)
            self.assertIn("開會提醒", kw_rem["embed"].description)
        finally:
            await bot.close()


if __name__ == "__main__":
    unittest.main()
