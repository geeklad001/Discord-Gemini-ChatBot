"""Regression tests for Wave 2 chat, routing, TTS, OpenAI-compat, and stability fixes."""

from __future__ import annotations

import ast
import base64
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
from google.genai import types

from core import context_summary, llm_client, openai_adapter, zh_converter
from core.chat import discord_format, dispatch, history
from core.chat.turn_log import TurnLog, current_turn
from core.config import BotSettings
from engines import assistant_db, boardgame_engine

ROOT = Path(__file__).resolve().parents[1]


def _make_settings(**overrides) -> BotSettings:
    base = dict(
        env_file=".env.community",
        bot_instance_name="Phase2TestBot",
        discord_bot_token="test-token",
        gemini_api_key="",
        openai_base_url="http://127.0.0.1:8080/v1",
        target_channel_id=1001,
        tts_channel_id=1002,
        enable_japanese_mode=False,
        enable_flashcard_mode=False,
        enable_game_wiki=False,
        enable_board_games=True,
        enable_voice_tts=True,
        enable_safety_guardrail=True,
        enforce_traditional_chinese=True,
        enable_local_video=True,
        enable_rolling_summary=True,
        disable_prefix_commands=False,
        general_prompt_file="general_prompt_community.txt",
        system_prompt_file="system_prompt.txt",
    )
    base.update(overrides)
    return BotSettings(**base)


class _AsyncHistoryChannel:
    def __init__(self, cid: int, messages: list, *, guild=None):
        self.id = cid
        self.parent_id = None
        self.guild = guild or SimpleNamespace(id=500)
        self._messages = list(messages)
        self.sent: list[dict] = []

    def history(self, **kwargs):
        async def _gen():
            for m in self._messages:
                yield m
        return _gen()

    def typing(self):
        class _CM:
            async def __aenter__(self_cm):
                return self_cm
            async def __aexit__(self_cm, *args):
                return False
        return _CM()

    async def send(self, content=None, **kwargs):
        self.sent.append({"content": content, **kwargs})
        return SimpleNamespace(
            id=9000 + len(self.sent),
            jump_url=f"https://discord.com/channels/500/{self.id}/{9000 + len(self.sent)}",
            channel=self,
            guild=self.guild,
        )


class TestBotOnMessageOrdering(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmp.name, "test_bot_order.db")
        self.prev_env = os.environ.get("DB_NAME")
        os.environ["DB_NAME"] = self.db_path
        assistant_db.init_db()

    def tearDown(self):
        if self.prev_env is None:
            os.environ.pop("DB_NAME", None)
        else:
            os.environ["DB_NAME"] = self.prev_env
        self.tmp.cleanup()

    def _load_bot_module(self, fake_settings: BotSettings):
        sys.modules.pop("bot", None)
        with (
            patch("core.config.init_runtime_env", return_value=".env.example"),
            patch("core.config.load_settings", return_value=fake_settings),
            patch("google.genai.Client", return_value=MagicMock()),
        ):
            return importlib.import_module("bot")

    def test_ast_no_return_inside_proxy_if(self):
        bot_tree = ast.parse((ROOT / "bot.py").read_text(encoding="utf-8"))
        on_msg_fn = next(
            n for n in bot_tree.body if isinstance(n, ast.AsyncFunctionDef) and n.name == "on_message"
        )
        proxy_if = next(
            n for n in on_msg_fn.body
            if isinstance(n, ast.If)
            and any(isinstance(sub, ast.Attribute) and sub.attr == "handle_proxy_message" for sub in ast.walk(n))
        )
        self.assertFalse(any(isinstance(node, ast.Return) for node in ast.walk(proxy_if)))

    async def test_on_message_skips_proxy_for_disabled_quiz_tourney_unsafe_and_proxies_vc_chat(self):
        fake_settings = _make_settings(enable_voice_tts=True, enable_safety_guardrail=True)
        bot_mod = self._load_bot_module(fake_settings)
        try:
            fake_tts_cog = MagicMock()
            fake_tts_cog.handle_proxy_message = AsyncMock()
            fake_flashcard_cog = SimpleNamespace(
                active_quiz_channels={2002},
                handle_shadowing_audio_message=AsyncMock(return_value=False),
            )
            fake_tourney_cog = MagicMock(spec=bot_mod.TournamentCog)
            fake_tourney_cog.handle_submission_message = AsyncMock(return_value=False)

            def _get_cog(name):
                return {
                    "TtsCog": fake_tts_cog,
                    "FlashcardCog": fake_flashcard_cog,
                    "TournamentCog": fake_tourney_cog,
                }.get(name)

            author = SimpleNamespace(id=123, bot=False, display_name="Tester", roles=[])
            target_ch = _AsyncHistoryChannel(1001, [])
            vc_ch = _AsyncHistoryChannel(3003, [])
            quiz_ch = _AsyncHistoryChannel(2002, [])
            disabled_ch = _AsyncHistoryChannel(4004, [])

            def _mk_msg(ch, text):
                return SimpleNamespace(
                    author=author,
                    guild=ch.guild,
                    channel=ch,
                    content=text,
                    clean_content=text,
                    attachments=[],
                    stickers=[],
                    mentions=[],
                    reference=None,
                )

            def _policy(ch, settings):
                if ch.id == 4004:
                    return {"is_target": False, "mode": "disabled", "auto_reply": False}
                if ch.id == 3003:
                    return {"is_target": False, "mode": "general", "auto_reply": False}
                return {"is_target": True, "mode": "general", "auto_reply": True}

            mock_chat = AsyncMock()
            mock_safety = MagicMock(
                side_effect=lambda text, **kw: SimpleNamespace(
                    allowed=("UNSAFE" not in text),
                    category="test" if "UNSAFE" in text else "",
                    should_send_reply=True,
                    reply="blocked",
                )
            )
            async def _submit_and_run(cid, msg, **kw):
                await kw["dispatch_fn"](msg)

            with (
                patch.object(bot_mod.bot, "get_cog", side_effect=_get_cog),
                patch.object(bot_mod, "is_user_blacklisted_effective", AsyncMock(return_value=False)),
                patch.object(bot_mod, "resolve_channel_policy", side_effect=_policy),
                patch.object(bot_mod.safety_guardrail, "check_message_safety", mock_safety),
                patch.object(bot_mod, "handle_general_chat", mock_chat),
                patch.object(bot_mod.default_turn_coordinator, "submit_and_run", side_effect=_submit_and_run),
            ):
                # 1. Disabled channel -> skipped
                await bot_mod.on_message(_mk_msg(disabled_ch, "hello"))
                fake_tts_cog.handle_proxy_message.assert_not_awaited()
                mock_chat.assert_not_awaited()

                # 2. Active quiz channel -> skipped
                await bot_mod.on_message(_mk_msg(quiz_ch, "answer"))
                fake_tts_cog.handle_proxy_message.assert_not_awaited()
                mock_chat.assert_not_awaited()

                # 3. Tournament submission -> skipped
                fake_tourney_cog.handle_submission_message.return_value = True
                await bot_mod.on_message(_mk_msg(target_ch, "submission"))
                fake_tts_cog.handle_proxy_message.assert_not_awaited()
                mock_chat.assert_not_awaited()
                fake_tourney_cog.handle_submission_message.return_value = False

                # 4. Unsafe text -> skipped for proxy TTS AND chat
                await bot_mod.on_message(_mk_msg(target_ch, "UNSAFE text"))
                fake_tts_cog.handle_proxy_message.assert_not_awaited()
                mock_chat.assert_not_awaited()
                self.assertTrue(any(m["content"] == "blocked" for m in target_ch.sent))

                # 5. Unsafe text in VC text chat -> blocks proxy TTS without spamming refusal
                await bot_mod.on_message(_mk_msg(vc_ch, "UNSAFE vc"))
                fake_tts_cog.handle_proxy_message.assert_not_awaited()
                self.assertEqual(vc_ch.sent, [])

                # 6. Safe text in VC text chat (not target, mode != disabled) -> proxied, no chat
                vc_msg = _mk_msg(vc_ch, "大家好")
                await bot_mod.on_message(vc_msg)
                fake_tts_cog.handle_proxy_message.assert_awaited_once_with(vc_msg)
                mock_chat.assert_not_awaited()

                # 7. Safe normal chat -> safety check runs ONCE (not twice!)
                fake_tts_cog.handle_proxy_message.reset_mock()
                mock_safety.reset_mock()
                ok_msg = _mk_msg(target_ch, "今天天氣不錯")
                await bot_mod.on_message(ok_msg)
                fake_tts_cog.handle_proxy_message.assert_awaited_once_with(ok_msg)
                mock_chat.assert_awaited_once()
                self.assertEqual(mock_safety.call_count, 1)
        finally:
            ref = sys.modules.pop("bot", None)
            if ref is not None and hasattr(ref, "bot"):
                await ref.bot.close()


class TestDispatchTtsAndJpCardFlush(unittest.IsolatedAsyncioTestCase):
    async def test_local_video_enqueues_tts_only_for_final_reply(self):
        settings = _make_settings(enable_voice_tts=True, enable_local_video=True)
        guild = SimpleNamespace(id=500)
        ch = _AsyncHistoryChannel(1001, [], guild=guild)
        msg = SimpleNamespace(
            id=1,
            author=SimpleNamespace(id=10, display_name="User"),
            channel=ch,
            guild=guild,
            clean_content="看這支影片",
            content="看這支影片",
            attachments=[],
            stickers=[],
        )
        tts_cog = commands.Cog()
        tts_cog.enqueue_ai_speech = AsyncMock()
        bot = SimpleNamespace(get_cog=lambda name: tts_cog if name == "TtsCog" else None)

        async def _fake_handle_video(_msg, _settings, send_fn, **kw):
            await send_fn("背景分析中...", view=SimpleNamespace(message=None))
            await send_fn("這是一段貓咪跳躍的短片。")
            return True

        with (
            patch.object(dispatch, "handle_local_video", side_effect=_fake_handle_video),
            patch.object(dispatch, "send_split_messages", AsyncMock()),
        ):
            await dispatch.handle_general_chat(bot, None, settings, msg)

        tts_cog.enqueue_ai_speech.assert_awaited_once_with(
            guild,
            "這是一段貓咪跳躍的短片。",
            is_japanese=False,
            channel=ch,
        )

    async def test_jp_card_flush_from_tts_origin_routes_to_main_and_handles_jp_only(self):
        settings = _make_settings(enable_japanese_mode=True, target_channel_id=1001, tts_channel_id=1002)
        guild = SimpleNamespace(id=500)
        main_ch = _AsyncHistoryChannel(1001, [], guild=guild)
        tts_ch = _AsyncHistoryChannel(1002, [], guild=guild)
        tts_cog = commands.Cog()
        tts_cog.enqueue_ai_speech = AsyncMock()
        bot = SimpleNamespace(
            get_channel=lambda cid: {1001: main_ch, 1002: tts_ch}.get(cid),
            get_cog=lambda name: tts_cog if name == "TtsCog" else None,
        )
        msg = SimpleNamespace(
            id=55,
            author=SimpleNamespace(id=10, display_name="Alice", display_avatar=None),
            channel=tts_ch,
            guild=guild,
            clean_content="こんにちは",
            content="こんにちは",
            attachments=[],
            stickers=[],
        )

        # Pure [JP] without [ZH] + pending card
        flush_calls = []

        async def _fake_flush(_bot, ch, *args, **kw):
            flush_calls.append((ch, kw.get("reply_text")))
            args[0].clear() if args and isinstance(args[0], list) else None
            return True

        async def _fake_prep(**kw):
            boardgame_engine.pending_board_card_updates.get().append({"game_id": 1, "note": "n"})
            return "[JP] いいですね！", "test-model"

        jp_policy = {
            "is_target": True,
            "mode": "japanese",
            "auto_reply": True,
            "enable_flashcard": False,
            "enable_voice_input": False,
        }
        with (
            patch.object(dispatch, "_resolve_facade", side_effect=lambda name, fb: {
                "get_effective_reset_timestamp": lambda cid: None,
                "build_chat_history_contents": AsyncMock(return_value=[types.Content(role="user", parts=[types.Part.from_text(text="hi")])]),
                "prepare_and_generate_chat_response": _fake_prep,
                "_flush_all_pending_cards": _fake_flush,
                "_get_tts_cog": lambda b, s: tts_cog,
            }.get(name, fb)),
            patch("core.chat.prompts.resolve_channel_policy", return_value=jp_policy),
            patch.object(dispatch, "resolve_channel_policy", return_value=jp_policy),
            patch.object(context_summary, "get_valid_channel_summary", return_value=None),
        ):
            await dispatch.handle_japanese_learning_chat(bot, None, settings, msg)

        # Card flushed to main_ch (NOT tts_ch!)
        self.assertEqual(flush_calls[0][0].id, 1001)
        # Pure JP forwarded to tts_ch and TTS
        self.assertTrue(any(m["content"] == "いいですね！" for m in tts_ch.sent))
        tts_cog.enqueue_ai_speech.assert_awaited_once_with(
            guild, "いいですね！", is_japanese=True, channel=main_ch
        )

        # Chinese-only tool summary (no [JP], no [ZH]) must NOT be forwarded to tts_ch or TTS
        tts_ch.sent.clear()
        tts_cog.enqueue_ai_speech.reset_mock()
        self.assertEqual(dispatch._extract_safe_jp_without_zh_tag("已幫你新增「ありがとう」單字卡！"), "")
        self.assertEqual(dispatch._extract_safe_jp_without_zh_tag("[JP] 了解しました。"), "了解しました。")
        self.assertEqual(dispatch._extract_safe_jp_without_zh_tag("こんにちは！"), "こんにちは！")


class TestOpenAICompatOnlyAndMedia(unittest.TestCase):
    def test_has_llm_backend(self):
        self.assertTrue(llm_client.has_llm_backend(None, _make_settings(openai_base_url="http://127.0.0.1:8080/v1")))
        self.assertTrue(llm_client.has_llm_backend(object(), _make_settings(openai_base_url="")))
        self.assertFalse(llm_client.has_llm_backend(None, _make_settings(openai_base_url="")))

    def test_openai_adapter_audio_and_video_handling(self):
        audio_bytes = b"RIFFfakewav"
        video_bytes = b"ftypmp4"
        contents = [
            types.Content(
                role="user",
                parts=[
                    types.Part.from_text(text="請幫我聽這段"),
                    types.Part.from_bytes(data=audio_bytes, mime_type="audio/ogg"),
                    types.Part.from_bytes(data=video_bytes, mime_type="video/mp4"),
                ],
            )
        ]

        # Supported audio, unsupported video
        msgs_audio_on = openai_adapter.convert_gemini_contents_to_openai_messages(
            contents, supports_audio=True, supports_video=False
        )
        blocks = msgs_audio_on[0]["content"]
        audio_block = next(b for b in blocks if b.get("type") == "input_audio")
        self.assertEqual(audio_block["input_audio"]["format"], "ogg")
        self.assertEqual(audio_block["input_audio"]["data"], base64.b64encode(audio_bytes).decode("ascii"))
        text_block = next(b for b in blocks if b.get("type") == "text")
        self.assertIn("[使用者附加了影片檔（video/mp4），目前模型不支援直接解析]", text_block["text"])

        # Unsupported audio & video
        msgs_off = openai_adapter.convert_gemini_contents_to_openai_messages(
            contents, supports_audio=False, supports_video=False
        )
        text_only = msgs_off[0]["content"]
        self.assertIsInstance(text_only, str)
        self.assertIn("[使用者附加了音訊檔（audio/ogg），目前模型不支援直接解析]", text_only)
        self.assertIn("[使用者附加了影片檔（video/mp4），目前模型不支援直接解析]", text_only)


class TestHistoryLlmZhFormatBoardgameFixes(unittest.IsolatedAsyncioTestCase):
    async def test_history_board_embeds_and_jp_fallback_same_author(self):
        bot_user = SimpleNamespace(id=999, bot=True)
        bot = SimpleNamespace(user=bot_user, get_channel=lambda cid: None)
        life_embed = discord.Embed(title="🌍 80億分之1", description="x")
        life_embed.set_footer(text="人生 #42 | 經典")
        lobby_embed = discord.Embed(title="🎮 Discord 遊戲大廳", description="choose")
        prev_mirror = discord.Embed(description="こんにちは")
        prev_mirror.set_author(name="Alice (來自日文頻道)")

        now = datetime.now(timezone.utc)
        main_ch = _AsyncHistoryChannel(
            1001,
            [
                SimpleNamespace(id=3, author=bot_user, content="", clean_content="", embeds=[prev_mirror], attachments=[], stickers=[], created_at=now),
                SimpleNamespace(id=2, author=bot_user, content="", clean_content="", embeds=[lobby_embed], attachments=[], stickers=[], created_at=now),
                SimpleNamespace(id=1, author=bot_user, content="", clean_content="", embeds=[life_embed], attachments=[], stickers=[], created_at=now),
            ],
        )
        tts_ch = _AsyncHistoryChannel(1002, [])
        bot.get_channel = lambda cid: {1001: main_ch, 1002: tts_ch}.get(cid)
        curr_msg = SimpleNamespace(
            id=10,
            author=SimpleNamespace(id=10, display_name="Alice", bot=False),
            channel=tts_ch,
            content="元気？",
            clean_content="元気？",
            attachments=[],
            stickers=[],
            reference=None,
            created_at=now,
        )
        settings = _make_settings(enable_japanese_mode=True, target_channel_id=1001, tts_channel_id=1002)
        turns = await history.build_chat_history_contents(
            bot=bot,
            settings=settings,
            channel=tts_ch,
            current_message=curr_msg,
            is_japanese_dual_mode=True,
            anchor_message_id=None,
        )
        joined = "\n".join(getattr(p, "text", "") for t in turns for p in t.parts)
        self.assertIn("Discord 遊戲大廳", joined)
        self.assertIn("80億分之1", joined)
        # Current message from same author MUST be appended even though previous turn was also [Alice]:
        self.assertIn("[Alice]: 元気？", joined)

    def test_llm_error_regex_tightening(self):
        self.assertFalse(llm_client._is_not_found_error(RuntimeError("user 140429000 failed")))
        self.assertFalse(llm_client._is_rate_limit_error(RuntimeError("user 140429000 failed")))
        self.assertFalse(llm_client._is_permanent_model_error(RuntimeError("user 140429000 failed")))
        self.assertTrue(llm_client._is_not_found_error(RuntimeError("404 NOT_FOUND: model missing")))
        self.assertTrue(llm_client._is_not_found_error(RuntimeError("HTTP 404 while calling model")))
        self.assertTrue(llm_client._is_rate_limit_error(RuntimeError("429 RESOURCE_EXHAUSTED")))
        self.assertTrue(llm_client._is_rate_limit_error(RuntimeError("Error code: 429")))

    def test_zh_converter_dual_mode_no_tags_converts_zh_keeps_kana(self):
        jp_only = "[JP]\n今日は簡単だったね。"
        self.assertEqual(zh_converter.to_traditional_tw(jp_only, is_japanese_dual_mode=True), jp_only)

        untagged = "明日は図書館に行きます。（今天天气真好，简单又开心。）"
        converted = zh_converter.to_traditional_tw(untagged, is_japanese_dual_mode=True)
        self.assertIn("明日は図書館に行きます。", converted)
        self.assertIn("今天天氣真好，簡單又開心。", converted)

    def test_split_discord_messages_skips_whitespace_chunks(self):
        chunks = list(discord_format.split_discord_messages(" " * 3000 + "\n\t\n" + " " * 2500))
        self.assertEqual(chunks, [])

    async def test_boardgame_cog_evicts_finished_game_caches(self):
        from cogs.boardgame_cog import BoardGameCog

        cog = BoardGameCog(MagicMock(), None, _make_settings(), MagicMock())
        active_view = MagicMock()
        active_view.stop = MagicMock()
        cog._active_views[7] = active_view
        cog._game_locks[7] = __import__("asyncio").Lock()

        cog._release_game_cache(7)
        self.assertNotIn(7, cog._active_views)
        self.assertNotIn(7, cog._game_locks)
        active_view.stop.assert_called_once()

    async def test_note_sent_message_called_on_card_senders(self):
        from cogs.boardgame_cog import BoardGameCog
        from cogs.lifesim_cog import LifeSimCog
        from cogs.rpg_cog import RpgCog

        settings = _make_settings()
        ch = _AsyncHistoryChannel(1001, [])

        # BoardGameCog.send_game_card
        bg_cog = BoardGameCog(MagicMock(), None, settings, MagicMock())
        game = {"id": 1, "status": "waiting", "game_type": "othello", "mode": "pvp", "p1_id": 1, "p1_name": "A", "p2_id": 0, "p2_name": "", "board": "", "turn": 1, "move_count": 0, "moves_history": []}
        turn = TurnLog()
        tok = current_turn.set(turn)
        try:
            with patch("cogs.boardgame_cog._build_board_embed", return_value=discord.Embed(title="B")), patch("cogs.boardgame_cog.LobbyChallengeView", return_value=SimpleNamespace(message=None)):
                sent = await bg_cog.send_game_card(ch, game)
            self.assertEqual(turn.reply_url, sent.jump_url)
        finally:
            current_turn.reset(tok)

        # LifeSimCog.send_life_card
        ls_cog = LifeSimCog(MagicMock(), None, settings, MagicMock())
        run = {"id": 2, "status": "active", "user_id": 1, "user_name": "A", "story_mode": "fast"}
        turn2 = TurnLog()
        tok2 = current_turn.set(turn2)
        try:
            with (
                patch("cogs.lifesim_cog.ls.get_user_country_dex", return_value=[]),
                patch("cogs.lifesim_cog.build_life_embed", return_value=discord.Embed(title="L")),
                patch("cogs.lifesim_cog.LifeSimActiveView", return_value=SimpleNamespace(message=None)),
            ):
                sent2 = await ls_cog.send_life_card(ch, run)
            self.assertEqual(turn2.reply_url, sent2.jump_url)
        finally:
            current_turn.reset(tok2)

        # RpgCog.send_check_prompt_view
        rpg_cog = RpgCog(MagicMock(), settings, MagicMock(), gemini_client=None)
        turn3 = TurnLog()
        tok3 = current_turn.set(turn3)
        try:
            with patch("cogs.rpg_cog.RpgRollCheckView", return_value=SimpleNamespace(message=None)):
                sent3 = await rpg_cog.send_check_prompt_view(ch, [{"check_name": "感知", "dc": 12}])
            self.assertEqual(turn3.reply_url, sent3.jump_url)
        finally:
            current_turn.reset(tok3)


if __name__ == "__main__":
    unittest.main()
