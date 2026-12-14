"""Unit and integration tests for Phase 7: Discord native reply (mention_author=False)."""

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from cogs.boardgame_cog import BoardGameCog
from cogs.lifesim_cog import LifeSimCog
from cogs.rpg_cog import RpgCog
from core.chat.coordinator import MergedMessageProxy
from core.chat_pipeline import (
    _flush_all_pending_cards,
    build_reply_send_kwargs,
    build_safe_reply_reference,
    handle_general_chat,
    handle_japanese_learning_chat,
    send_split_messages,
    send_synchronized_response,
)
from core.config import BotSettings
from engines import boardgame_engine, game_wiki_engine, lifesim_engine, rpg_engine


class _TypingCM:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *_a):
        return False


def _make_settings(**overrides) -> BotSettings:
    defaults = dict(
        env_file=".env.test",
        bot_instance_name="TestBot",
        discord_bot_token="tok",
        gemini_api_key="key",
        target_channel_id=1001,
        tts_channel_id=1002,
        general_channel_id=1003,
        enable_japanese_mode=True,
        enable_flashcard_mode=False,
        enable_game_wiki=False,
        enable_voice_tts=False,
        enable_board_games=True,
    )
    defaults.update(overrides)
    return BotSettings(**defaults)


def _make_channel(cid: int, guild_id: int = 500) -> SimpleNamespace:
    return SimpleNamespace(
        id=cid,
        guild=SimpleNamespace(id=guild_id),
        send=AsyncMock(return_value=SimpleNamespace(id=cid * 100 + 1)),
        typing=lambda: _TypingCM(),
    )


def _make_message(mid: int, channel: SimpleNamespace, text: str = "hello", author_id: int = 42) -> SimpleNamespace:
    return SimpleNamespace(
        id=mid,
        channel=channel,
        guild=getattr(channel, "guild", None),
        author=SimpleNamespace(id=author_id, display_name="Tester", display_avatar=None),
        clean_content=text,
        content=text,
        attachments=[],
        stickers=[],
        reference=None,
    )


class TestNativeReplyHelpers(unittest.TestCase):
    def test_build_safe_reply_reference_valid_and_merged_proxy(self):
        ch = SimpleNamespace(id=1003, guild=SimpleNamespace(id=777))
        m1 = _make_message(111, ch, "first")
        m2 = _make_message(222, ch, "second")
        proxy = MergedMessageProxy([m1, m2])

        ref_single = build_safe_reply_reference(m1, ch)
        self.assertIsInstance(ref_single, discord.MessageReference)
        self.assertEqual(ref_single.message_id, 111)
        self.assertEqual(ref_single.channel_id, 1003)
        self.assertEqual(ref_single.guild_id, 777)
        self.assertFalse(ref_single.fail_if_not_exists)

        ref_proxy = build_safe_reply_reference(proxy, ch)
        self.assertIsNotNone(ref_proxy)
        self.assertEqual(ref_proxy.message_id, 222)
        self.assertEqual(ref_proxy.channel_id, 1003)
        self.assertFalse(ref_proxy.fail_if_not_exists)

        kw = build_reply_send_kwargs(proxy, ch)
        self.assertEqual(kw["mention_author"], False)
        self.assertEqual(kw["reference"].message_id, 222)

    def test_build_safe_reply_reference_rejects_cross_channel_and_invalid_ids(self):
        ch_a = SimpleNamespace(id=1001, guild=SimpleNamespace(id=777))
        ch_b = SimpleNamespace(id=1002, guild=SimpleNamespace(id=777))
        msg_a = _make_message(555, ch_a)

        self.assertIsNone(build_safe_reply_reference(msg_a, ch_b))
        self.assertEqual(build_reply_send_kwargs(msg_a, ch_b), {})

        self.assertIsNone(build_safe_reply_reference(None, ch_a))
        self.assertIsNone(build_safe_reply_reference(msg_a, None))

        mock_msg = MagicMock()
        self.assertIsNone(build_safe_reply_reference(mock_msg, ch_a))

        bool_msg = SimpleNamespace(id=True, channel=SimpleNamespace(id=1001), guild=None)
        self.assertIsNone(build_safe_reply_reference(bool_msg, ch_a))

        zero_msg = SimpleNamespace(id=0, channel=SimpleNamespace(id=1001), guild=None)
        self.assertIsNone(build_safe_reply_reference(zero_msg, ch_a))

        neg_dest = SimpleNamespace(id=-1)
        self.assertIsNone(build_safe_reply_reference(msg_a, neg_dest))

        no_guild_msg = SimpleNamespace(id=333, channel=SimpleNamespace(id=1001), guild=None)
        no_guild_dest = SimpleNamespace(id=1001, guild=None)
        ref = build_safe_reply_reference(no_guild_msg, no_guild_dest)
        self.assertIsNotNone(ref)
        self.assertIsNone(ref.guild_id)


class TestNativeReplyAsyncDispatch(unittest.IsolatedAsyncioTestCase):
    async def test_send_split_messages_reply_only_on_first_chunk_and_none_when_omitted(self):
        ch = _make_channel(1003)
        msg = _make_message(888, ch)

        long_text = ("A" * 1000) + "\n" + ("B" * 1000)
        sent = await send_split_messages(ch, long_text, reply_to=msg)
        self.assertEqual(sent, 2)
        self.assertEqual(ch.send.await_count, 2)
        kw0 = ch.send.await_args_list[0].kwargs
        kw1 = ch.send.await_args_list[1].kwargs
        self.assertEqual(kw0["reference"].message_id, 888)
        self.assertIs(kw0["reference"].fail_if_not_exists, False)
        self.assertIs(kw0["mention_author"], False)
        self.assertNotIn("reference", kw1)
        self.assertNotIn("mention_author", kw1)

        ch.send.reset_mock()
        sent_no_reply = await send_split_messages(ch, long_text)
        self.assertEqual(sent_no_reply, 2)
        for call in ch.send.await_args_list:
            self.assertEqual(call.kwargs, {})

    async def test_handle_general_chat_native_reply_and_error_fallback(self):
        settings = _make_settings(enable_japanese_mode=False)
        gen_ch = _make_channel(1003)
        msg = _make_message(701, gen_ch, "早安")

        bot = MagicMock()
        bot.user = SimpleNamespace(id=999)
        bot.get_channel = lambda cid: gen_ch if cid == 1003 else None
        bot.get_cog = lambda _name: None

        with (
            patch("core.chat_pipeline.get_effective_reset_timestamp", return_value=None),
            patch("core.chat_pipeline.build_chat_history_contents", new=AsyncMock(return_value=["dummy"])),
            patch(
                "core.chat_pipeline.prepare_and_generate_chat_response",
                new=AsyncMock(return_value=("早安呀！", "m1")),
            ),
        ):
            await handle_general_chat(bot, MagicMock(), settings, msg)

        gen_ch.send.assert_awaited_once()
        kw = gen_ch.send.await_args.kwargs
        self.assertEqual(kw["reference"].message_id, 701)
        self.assertIs(kw["reference"].fail_if_not_exists, False)
        self.assertIs(kw["mention_author"], False)

        gen_ch.send.reset_mock()
        with (
            patch("core.chat_pipeline.get_effective_reset_timestamp", return_value=None),
            patch("core.chat_pipeline.build_chat_history_contents", new=AsyncMock(return_value=["dummy"])),
            patch(
                "core.chat_pipeline.prepare_and_generate_chat_response",
                new=AsyncMock(side_effect=RuntimeError("boom")),
            ),
        ):
            await handle_general_chat(bot, MagicMock(), settings, msg)

        gen_ch.send.assert_awaited_once()
        err_kw = gen_ch.send.await_args.kwargs
        self.assertEqual(err_kw["reference"].message_id, 701)
        self.assertIs(err_kw["mention_author"], False)

    async def test_flush_all_pending_cards_replies_at_most_once(self):
        ch = _make_channel(1003)
        msg = _make_message(901, ch)

        bg_cog = MagicMock()
        bg_cog.send_game_card = AsyncMock(return_value=SimpleNamespace(id=1))
        life_cog = MagicMock()
        life_cog.send_life_card = AsyncMock(return_value=SimpleNamespace(id=2))
        rpg_cog = MagicMock()
        rpg_cog.send_check_prompt_view = AsyncMock(return_value=SimpleNamespace(id=3))

        def _get_cog(name):
            return {"BoardGameCog": bg_cog, "LifeSimCog": life_cog, "RpgCog": rpg_cog}.get(name)

        bot = MagicMock()
        bot.get_cog = _get_cog

        fake_game = {"id": 10, "status": "waiting", "mode": "pvp", "turn": 1}
        fake_run = {"id": 20, "user_id": 42, "status": "active"}
        checks = [{"check_name": "察覺", "dc": 12, "dice_expr": "1d20"}]

        with (
            patch.object(boardgame_engine, "get_game_by_id", return_value=fake_game),
            patch.object(lifesim_engine, "get_life_run_by_id", return_value=fake_run),
            patch.object(lifesim_engine, "should_use_llm_for_stage", return_value=False),
        ):
            sent = await _flush_all_pending_cards(
                bot,
                ch,
                pending_cards=[{"game_id": 10, "note": "n1"}, {"game_id": 11, "note": "n2"}],
                pending_life=[{"run_id": 20, "note": "life"}],
                reply_text="這局開始囉",
                pending_rpg_checks=checks,
                reply_to=msg,
            )

        self.assertTrue(sent)
        bg_cog.send_game_card.assert_awaited()
        self.assertEqual(bg_cog.send_game_card.await_args_list[0].kwargs.get("reply_to"), msg)
        self.assertNotIn("reply_to", life_cog.send_life_card.await_args.kwargs)
        self.assertNotIn("reply_to", rpg_cog.send_check_prompt_view.await_args.kwargs)

    async def test_flush_long_text_splits_with_reply_and_does_not_reply_again_on_card(self):
        ch = _make_channel(1003)
        msg = _make_message(902, ch)
        settings = _make_settings(enable_japanese_mode=False)

        bot = MagicMock()
        bot.user = SimpleNamespace(id=999)
        rpg_cog = RpgCog(bot, settings, MagicMock())
        bot.get_cog = lambda name: rpg_cog if name == "RpgCog" else None

        long_reply = ("X" * 1000) + "\n" + ("Y" * 1000)
        checks = [{"check_name": "潛行", "dc": 15, "dice_expr": "1d20"}]
        sent = await _flush_all_pending_cards(
            bot,
            ch,
            pending_cards=[],
            pending_life=[],
            reply_text=long_reply,
            pending_rpg_checks=checks,
            reply_to=msg,
        )
        self.assertTrue(sent)
        # Chunk 1, Chunk 2, then Check Embed -> ONLY Chunk 1 has reference!
        self.assertEqual(ch.send.await_count, 3)
        self.assertEqual(ch.send.await_args_list[0].kwargs["reference"].message_id, 902)
        self.assertIs(ch.send.await_args_list[0].kwargs["mention_author"], False)
        self.assertNotIn("reference", ch.send.await_args_list[1].kwargs)
        self.assertNotIn("reference", ch.send.await_args_list[2].kwargs)

    async def test_cog_send_methods_attach_native_reply_when_requested(self):
        ch = _make_channel(1003)
        msg = _make_message(903, ch)
        settings = _make_settings(enable_japanese_mode=False)
        bot = MagicMock()
        bot.user = SimpleNamespace(id=999, display_name="Bot")

        bg_cog = BoardGameCog(bot, None, settings, MagicMock())
        waiting_game = {
            "id": 1,
            "game_type": "othello",
            "mode": "pvp",
            "status": "waiting",
            "turn": 1,
            "p1_id": 42,
            "p1_name": "Tester",
            "p2_id": None,
            "p2_name": None,
            "board": [[0] * 8 for _ in range(8)],
        }
        await bg_cog.send_game_card(ch, waiting_game, content_text="開局", reply_to=msg)
        self.assertEqual(ch.send.await_args.kwargs["reference"].message_id, 903)
        self.assertIs(ch.send.await_args.kwargs["mention_author"], False)

        ch.send.reset_mock()
        life_cog = LifeSimCog(bot, None, settings, MagicMock())
        run = {
            "id": 5,
            "user_id": 42,
            "user_name": "Tester",
            "char_name": "佐藤健",
            "gender": "男",
            "birth_year": 2005,
            "family_class": "小康家庭",
            "occupation": "學生",
            "status": "active",
            "story_mode": "fast",
            "era": "present",
            "urban_rural": "urban",
            "country_name": "日本",
            "country_code": "JP",
            "city": "東京",
            "birth_prob_pct": 1.5,
            "luck_pr": 65,
            "age": 18,
            "stage": "youth",
            "health": 80,
            "happiness": 70,
            "knowledge": 65,
            "wealth": 50,
            "social": 60,
            "traits": [],
            "relationships": {},
            "history": [],
            "pending_event": {"stage": "青年", "title": "考大學", "story": "選擇科系", "choices": []},
        }
        with patch.object(lifesim_engine, "get_user_country_dex", return_value=[]):
            await life_cog.send_life_card(ch, run, content_text="人生開始", reply_to=msg)
        self.assertEqual(ch.send.await_args.kwargs["reference"].message_id, 903)
        self.assertIs(ch.send.await_args.kwargs["mention_author"], False)

        # Also test BoardGameCog active game (with board PNG) + RpgCog send_check_prompt_view
        ch.send.reset_mock()
        rpg_cog = RpgCog(bot, settings, MagicMock())
        checks = [{"check_name": "說服", "dc": 12, "dice_expr": "1d20"}]
        await rpg_cog.send_check_prompt_view(ch, checks, content_text="守衛看著你。", reply_to=msg)
        self.assertEqual(ch.send.await_args.kwargs["reference"].message_id, 903)
        self.assertIs(ch.send.await_args.kwargs["mention_author"], False)

    async def test_japanese_learning_chat_target_and_tts_origin_reply_rules(self):
        settings = _make_settings()
        main_ch = _make_channel(1001, guild_id=500)
        tts_ch = _make_channel(1002, guild_id=500)

        bot = MagicMock()
        bot.user = SimpleNamespace(id=999)
        bot.get_channel = lambda cid: {1001: main_ch, 1002: tts_ch}.get(cid)
        bot.get_cog = lambda _name: None

        # 1. Message originates in target_channel_id (1001)
        user_msg_main = _make_message(501, main_ch, "こんにちは")
        with (
            patch("core.chat_pipeline.get_effective_reset_timestamp", return_value=None),
            patch("core.chat_pipeline.build_chat_history_contents", new=AsyncMock(return_value=["dummy"])),
            patch(
                "core.chat_pipeline.prepare_and_generate_chat_response",
                new=AsyncMock(return_value=("[JP]こんにちは！\n[ZH]你好！", "m1")),
            ),
        ):
            await handle_japanese_learning_chat(bot, MagicMock(), settings, user_msg_main)

        main_ch.send.assert_awaited_once()
        main_kw = main_ch.send.await_args.kwargs
        self.assertEqual(main_kw["reference"].message_id, 501)
        self.assertIs(main_kw["reference"].fail_if_not_exists, False)
        self.assertIs(main_kw["mention_author"], False)

        self.assertEqual(tts_ch.send.await_count, 2)
        for call in tts_ch.send.await_args_list:
            self.assertNotIn("reference", call.kwargs)
            self.assertNotIn("mention_author", call.kwargs)

        # 2. Message originates in tts_channel_id (1002) -> main_ch replies to mirror_msg, tts_ch NEVER gets reference
        main_ch.send.reset_mock()
        tts_ch.send.reset_mock()
        mirror_sent = SimpleNamespace(id=6001, channel=main_ch, guild=main_ch.guild)
        main_ch.send = AsyncMock(side_effect=[mirror_sent, SimpleNamespace(id=6002)])
        user_msg_tts = _make_message(502, tts_ch, "おはよう")

        with (
            patch("core.chat_pipeline.get_effective_reset_timestamp", return_value=None),
            patch("core.chat_pipeline.build_chat_history_contents", new=AsyncMock(return_value=["dummy"])),
            patch(
                "core.chat_pipeline.prepare_and_generate_chat_response",
                new=AsyncMock(return_value=("[JP]おはようございます！\n[ZH]早安！", "m1")),
            ),
        ):
            await handle_japanese_learning_chat(bot, MagicMock(), settings, user_msg_tts)

        self.assertEqual(main_ch.send.await_count, 2)
        self.assertNotIn("reference", main_ch.send.await_args_list[0].kwargs)  # mirror embed
        reply_kw = main_ch.send.await_args_list[1].kwargs
        self.assertEqual(reply_kw["reference"].message_id, 6001)  # replies to mirror_msg
        self.assertIs(reply_kw["mention_author"], False)

        tts_ch.send.assert_awaited_once_with(content="おはようございます！")

        # 3. Error fallback in tts_channel NEVER passes reference or mention_author
        main_ch.send = AsyncMock(return_value=mirror_sent)
        tts_ch.send.reset_mock()
        with (
            patch("core.chat_pipeline.get_effective_reset_timestamp", return_value=None),
            patch("core.chat_pipeline.build_chat_history_contents", new=AsyncMock(return_value=["dummy"])),
            patch(
                "core.chat_pipeline.prepare_and_generate_chat_response",
                new=AsyncMock(side_effect=RuntimeError("boom")),
            ),
        ):
            await handle_japanese_learning_chat(bot, MagicMock(), settings, user_msg_tts)
        tts_ch.send.assert_awaited_once()
        self.assertEqual(tts_ch.send.await_args.kwargs, {})

    async def test_send_synchronized_response_long_jp_replies_only_once(self):
        settings = _make_settings()
        main_ch = _make_channel(1001, guild_id=500)
        tts_ch = _make_channel(1002, guild_id=500)
        bot = MagicMock()
        bot.get_channel = lambda cid: {1001: main_ch, 1002: tts_ch}.get(cid)
        bot.get_cog = lambda _name: None

        user_msg = _make_message(777, main_ch, "long jp")
        long_jp = ("あ" * 1000) + "\n" + ("い" * 1000)
        await send_synchronized_response(
            bot,
            settings,
            main_ch,
            f"[JP]{long_jp}\n[ZH]中文翻譯",
            reply_to=user_msg,
        )

        # main_ch: chunk 1 (with reply), chunk 2 (no reply), zh embed (no reply)
        self.assertEqual(main_ch.send.await_count, 3)
        self.assertEqual(main_ch.send.await_args_list[0].kwargs["reference"].message_id, 777)
        self.assertIs(main_ch.send.await_args_list[0].kwargs["mention_author"], False)
        self.assertNotIn("reference", main_ch.send.await_args_list[1].kwargs)
        self.assertNotIn("reference", main_ch.send.await_args_list[2].kwargs)

        # tts_ch: chunk 1 & chunk 2, NEVER reference or mention_author
        self.assertEqual(tts_ch.send.await_count, 2)
        for call in tts_ch.send.await_args_list:
            self.assertNotIn("reference", call.kwargs)
            self.assertNotIn("mention_author", call.kwargs)


if __name__ == "__main__":
    unittest.main()
