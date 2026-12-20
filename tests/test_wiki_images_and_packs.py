"""Unit and async tests for external wiki pack aliases and Route A curated wiki image citation engine."""

from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from cogs.wiki_views import WikiImagePickerView, WikiSearchView
from core.chat_pipeline import (
    build_wiki_image_attribution_embed,
    dispatch_wiki_images,
    handle_japanese_learning_chat,
)
from core.config import BotSettings
from engines import assistant_tools, game_wiki_engine


def _make_png_bytes(width: int = 32, height: int = 32, color: tuple[int, int, int] = (40, 120, 200)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (width, height), color).save(buf, format="PNG")
    return buf.getvalue()


def _make_discord_image_item(**overrides) -> dict:
    base = {
        "id": "img_discord_1",
        "title": "EP2 圖書館路線圖",
        "source_type": "discord_message",
        "source_guild_id": 111111,
        "source_channel_id": 222222,
        "source_message_id": 333333,
        "source_url": "https://discord.com/channels/111111/222222/333333",
        "source_author": "攻略作者A",
        "source_channel_name": "攻略討論區",
        "keywords": ["圖書館", "路線圖", "ep2"],
        "entry_ids": ["ep2_library"],
        "batch": "ep2",
        "note": "含 2025 舊制提醒，實際以最新版本為準",
    }
    base.update(overrides)
    return base


class TestWikiImagesAndPacks(unittest.IsolatedAsyncioTestCase):
    def test_external_pack_preserves_custom_keys_and_aliases(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            pack_dir = Path(tmpdir)
            (pack_dir / "wiki").mkdir()
            pack_cfg = {
                "pack_name": "自訂測試知識庫",
                "display_title": "自訂測試知識庫",
                "story_overview_ids": ["main_story_01", "main_story_02"],
                "story_overview_cues": ["主線故事", "年表總整理"],
                "lore_section_title": "📜 **【自訂劇情與設定集】**：",
                "custom_pack_flag": {"mode": "test", "version": 2},
            }
            (pack_dir / "wiki_pack.json").write_text(json.dumps(pack_cfg, ensure_ascii=False), encoding="utf-8")

            with patch.dict(os.environ, {"GAME_WIKI_DIR": str(pack_dir)}):
                pack = game_wiki_engine.get_active_wiki_pack()

            self.assertEqual(pack["story_overview_ids"], ["main_story_01", "main_story_02"])
            self.assertEqual(pack["story_overview_cues"], ["主線故事", "年表總整理"])
            self.assertEqual(pack["story_overview_query_cues"], ["主線故事", "年表總整理"])
            self.assertEqual(pack["section_titles"]["lore"], "📜 **【自訂劇情與設定集】**：")
            self.assertEqual(pack["custom_pack_flag"], {"mode": "test", "version": 2})

    def test_image_validation_rejects_missing_attribution(self):
        # Reject missing id/title
        self.assertFalse(game_wiki_engine.validate_image_item({"id": "", "title": "x"}))
        self.assertFalse(game_wiki_engine.validate_image_item({"id": "a", "title": ""}))

        # Reject discord_message missing source_url or source_author or channel
        bad_url = _make_discord_image_item(source_url="")
        bad_author = _make_discord_image_item(source_author="   ")
        bad_channel = _make_discord_image_item(source_channel_name="", source_label="")
        bad_ids = _make_discord_image_item(source_guild_id=0)
        self.assertFalse(game_wiki_engine.validate_image_item(bad_url))
        self.assertFalse(game_wiki_engine.validate_image_item(bad_author))
        self.assertFalse(game_wiki_engine.validate_image_item(bad_channel))
        self.assertFalse(game_wiki_engine.validate_image_item(bad_ids))

        # Reject local_file missing source_author or source_label/source_url
        bad_local_author = {
            "id": "loc1",
            "title": "本地攻略圖",
            "source_type": "local_file",
            "local_path": "images/map.png",
            "source_author": "",
            "source_label": "社群整理",
        }
        bad_local_source = {
            "id": "loc2",
            "title": "本地攻略圖",
            "source_type": "local_file",
            "local_path": "images/map.png",
            "source_author": "作者B",
        }
        self.assertFalse(game_wiki_engine.validate_image_item(bad_local_author))
        self.assertFalse(game_wiki_engine.validate_image_item(bad_local_source))

        # Accept valid discord_message, local_file, png_bytes
        self.assertTrue(game_wiki_engine.validate_image_item(_make_discord_image_item()))
        self.assertTrue(
            game_wiki_engine.validate_image_item(
                {
                    "id": "loc_ok",
                    "title": "本地配置圖",
                    "source_type": "local_file",
                    "local_path": "images/chart.png",
                    "source_author": "作者B",
                    "source_label": "官方攻略區",
                }
            )
        )
        self.assertTrue(
            game_wiki_engine.validate_image_item(
                {
                    "id": "bytes_ok",
                    "title": "即時圖表",
                    "kind": "png_bytes",
                    "png_bytes": _make_png_bytes(),
                    "filename": "chart.png",
                    "source_label": "統計資料庫",
                }
            )
        )

    def test_search_and_queue_wiki_images(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            pack_dir = Path(tmpdir)
            (pack_dir / "wiki").mkdir()
            (pack_dir / "wiki_pack.json").write_text(
                json.dumps(
                    {
                        "pack_name": "測試圖庫",
                        "query_synonyms": {"圖館": ["圖書館"]},
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            catalog = {
                "images": [
                    _make_discord_image_item(id="img_1", title="EP2 圖書館路線圖", keywords=["圖書館", "路線圖"]),
                    _make_discord_image_item(
                        id="img_2",
                        title="EP2 圖書館寶箱位置",
                        keywords=["圖書館", "寶箱"],
                        source_message_id=333334,
                        source_url="https://discord.com/channels/111111/222222/333334",
                    ),
                    _make_discord_image_item(
                        id="img_3",
                        title="EP2 圖書館隱藏房間",
                        keywords=["圖書館", "隱藏"],
                        source_message_id=333335,
                        source_url="https://discord.com/channels/111111/222222/333335",
                    ),
                    # Invalid item without source_author should be filtered out
                    _make_discord_image_item(id="img_invalid", title="圖書館無署名", source_author=""),
                ]
            }
            (pack_dir / "image_catalog.json").write_text(
                json.dumps(catalog, ensure_ascii=False),
                encoding="utf-8",
            )

            with patch.dict(os.environ, {"GAME_WIKI_DIR": str(pack_dir)}):
                loaded = game_wiki_engine.load_image_catalog()
                self.assertEqual([x["id"] for x in loaded], ["img_1", "img_2", "img_3"])

                results = game_wiki_engine.search_wiki_images("圖館 路線圖", max_results=2)
                self.assertEqual(len(results), 2)
                self.assertEqual(results[0]["id"], "img_1")

                pending: list[dict] = []
                token = game_wiki_engine.pending_wiki_images.set(pending)
                try:
                    q1 = game_wiki_engine.queue_wiki_images([loaded[0], loaded[0], loaded[1], loaded[2]], max_per_turn=2)
                    self.assertEqual([x["id"] for x in q1], ["img_1", "img_2"])
                    self.assertEqual([x["id"] for x in pending], ["img_1", "img_2"])

                    # Calling AI tool again in the same turn respects max_per_turn=2
                    tool_msg = assistant_tools.send_game_wiki_image("圖書館")
                    self.assertIn("上限", tool_msg)
                    self.assertEqual(len(pending), 2)
                finally:
                    game_wiki_engine.pending_wiki_images.reset(token)

    def test_send_game_wiki_image_supports_single_and_multi_era_max_results(self):
        with tempfile.TemporaryDirectory() as tmp:
            pack_dir = Path(tmp) / "pack"
            (pack_dir / "wiki").mkdir(parents=True)
            (pack_dir / "wiki_pack.json").write_text(
                json.dumps({"pack_name": "立繪測試", "image_catalog_file": "image_catalog.json"}, ensure_ascii=False),
                encoding="utf-8",
            )
            catalog = [
                {
                    "id": "img_char_a_reboot",
                    "title": "角色A — 重啟版 (Reboot) 官方立繪",
                    "source_type": "local_file",
                    "local_path": "images/a_reboot.png",
                    "source_author": "Official",
                    "source_label": "Namuwiki",
                    "entry_ids": ["char_a"],
                    "keywords": ["角色A", "角色A 立繪", "角色A 重啟立繪", "重啟", "Reboot"],
                },
                {
                    "id": "img_char_a_s1",
                    "title": "角色A — 經典 S1 (第一季) 官方立繪",
                    "source_type": "local_file",
                    "local_path": "images/a_s1.png",
                    "source_author": "Official",
                    "source_label": "Namuwiki",
                    "entry_ids": ["char_a"],
                    "keywords": ["角色A", "角色A 立繪", "角色A S1 立繪", "S1", "經典"],
                },
                {
                    "id": "img_char_a_s2",
                    "title": "角色A — 經典 S2 (Division) 官方立繪",
                    "source_type": "local_file",
                    "local_path": "images/a_s2.png",
                    "source_author": "Official",
                    "source_label": "Namuwiki",
                    "entry_ids": ["char_a"],
                    "keywords": ["角色A", "角色A 立繪", "角色A S2 立繪", "S2", "Division"],
                },
                {
                    "id": "img_char_b_reboot",
                    "title": "角色B — 重啟版 (Reboot) 官方立繪",
                    "source_type": "local_file",
                    "local_path": "images/b_reboot.png",
                    "source_author": "Official",
                    "source_label": "Namuwiki",
                    "entry_ids": ["char_b"],
                    "keywords": ["角色B", "角色B 立繪", "角色B 重啟立繪", "重啟", "Reboot"],
                },
                {
                    "id": "img_char_b_s1",
                    "title": "角色B — 經典 S1 (Classic) 官方立繪",
                    "source_type": "local_file",
                    "local_path": "images/b_s1.png",
                    "source_author": "Official",
                    "source_label": "Namuwiki",
                    "entry_ids": ["char_b"],
                    "keywords": ["角色B", "角色B 立繪", "角色B S1 立繪", "S1", "經典"],
                },
            ]
            (pack_dir / "image_catalog.json").write_text(json.dumps(catalog, ensure_ascii=False), encoding="utf-8")

            with patch.dict(os.environ, {"GAME_WIKI_DIR": str(pack_dir)}):
                # 1. Single era with max_results=1 queues only 1 matching image
                pending: list[dict] = []
                token = game_wiki_engine.pending_wiki_images.set(pending)
                try:
                    assistant_tools.send_game_wiki_image("角色A 重啟立繪", max_results=1)
                    self.assertEqual([x["id"] for x in pending], ["img_char_a_reboot"])
                    # 2. Calling again with max_results=1 for S1 queues BOTH
                    assistant_tools.send_game_wiki_image("角色A S1 立繪", max_results=1)
                    self.assertEqual([x["id"] for x in pending], ["img_char_a_reboot", "img_char_a_s1"])
                finally:
                    game_wiki_engine.pending_wiki_images.reset(token)

                # 3. Multi-era comparison with max_results=3 queues all 3 eras
                pending3: list[dict] = []
                token3 = game_wiki_engine.pending_wiki_images.set(pending3)
                try:
                    assistant_tools.send_game_wiki_image("角色A 立繪", max_results=3)
                    self.assertEqual(
                        {x["id"] for x in pending3},
                        {"img_char_a_reboot", "img_char_a_s1", "img_char_a_s2"},
                    )
                finally:
                    game_wiki_engine.pending_wiki_images.reset(token3)

                # 4. 2-era Character B with max_results=3 must NOT leak Character A
                pending_b: list[dict] = []
                token_b = game_wiki_engine.pending_wiki_images.set(pending_b)
                try:
                    assistant_tools.send_game_wiki_image("角色B 立繪", max_results=3)
                    self.assertEqual(
                        [x["id"] for x in pending_b],
                        ["img_char_b_reboot", "img_char_b_s1"],
                    )
                finally:
                    game_wiki_engine.pending_wiki_images.reset(token_b)

    async def test_story_cg_guardrails_and_spoiler_dispatch(self):
        with tempfile.TemporaryDirectory() as tmp:
            pack_dir = Path(tmp) / "pack"
            (pack_dir / "wiki").mkdir(parents=True)
            (pack_dir / "images").mkdir(parents=True)
            (pack_dir / "wiki_pack.json").write_text(
                json.dumps({"pack_name": "CG測試", "image_catalog_file": "image_catalog.json"}, ensure_ascii=False),
                encoding="utf-8",
            )
            png_data = _make_png_bytes(40, 24, (120, 40, 60))
            for fn in ("ep3_cg.png", "ep4_cg.png", "portrait.png", "p2.png", "p3.png"):
                (pack_dir / "images" / fn).write_bytes(png_data)

            catalog = [
                {
                    "id": "img_char_x_reboot",
                    "title": "角色X — 重啟立繪",
                    "source_type": "local_file",
                    "local_path": "images/portrait.png",
                    "source_author": "Official",
                    "source_label": "Namuwiki",
                    "entry_ids": ["char_x"],
                    "keywords": ["角色X", "角色X 立繪", "重啟立繪"],
                },
                {
                    "id": "img_char_x_s1",
                    "title": "角色X — S1 立繪",
                    "source_type": "local_file",
                    "local_path": "images/p2.png",
                    "source_author": "Official",
                    "source_label": "Namuwiki",
                    "entry_ids": ["char_x"],
                    "keywords": ["角色X", "角色X 立繪", "S1 立繪"],
                },
                {
                    "id": "img_char_x_s2",
                    "title": "角色X — S2 立繪",
                    "source_type": "local_file",
                    "local_path": "images/p3.png",
                    "source_author": "Official",
                    "source_label": "Namuwiki",
                    "entry_ids": ["char_x"],
                    "keywords": ["角色X", "角色X 立繪", "S2 立繪"],
                },
                {
                    "id": "cg_s2_ep3_ending",
                    "title": "S2 Division EP3 — 壞結局火海 CG",
                    "media_kind": "story_cg",
                    "spoiler": True,
                    "series": "division",
                    "chapter": "ep3",
                    "source_type": "local_file",
                    "local_path": "images/ep3_cg.png",
                    "source_author": "Official",
                    "source_label": "Namuwiki",
                    "entry_ids": ["story_div_ep3"],
                    "keywords": ["Division EP3 壞結局 CG", "D3 壞結局過場", "Division EP3 宿舍大火"],
                },
                {
                    "id": "cg_act1_ep4_betrayal",
                    "title": "重啟 Act 1 EP4 — 背叛事件 CG",
                    "media_kind": "story_cg",
                    "spoiler": True,
                    "series": "jinjom",
                    "chapter": "ep4",
                    "source_type": "local_file",
                    "local_path": "images/ep4_cg.png",
                    "source_author": "Official",
                    "source_label": "Namuwiki",
                    "entry_ids": ["story_act1_ep4"],
                    "keywords": ["重啟 Act1 EP4 背叛 CG", "悲劇序幕 過場圖"],
                },
            ]
            (pack_dir / "image_catalog.json").write_text(json.dumps(catalog, ensure_ascii=False), encoding="utf-8")

            with patch.dict(os.environ, {"GAME_WIKI_DIR": str(pack_dir)}):
                # 1. Default search excludes story_cg even when matching chapter tokens
                self.assertEqual(game_wiki_engine.search_wiki_images("Division EP3", max_results=3), [])
                self.assertEqual(game_wiki_engine.search_wiki_images("Division EP3 壞結局", max_results=3), [])
                # 2. Vague CG queries must return empty list (no random guess)
                self.assertEqual(game_wiki_engine.search_wiki_images("劇情 CG", max_results=3), [])
                self.assertEqual(game_wiki_engine.search_wiki_images("結局 CG", max_results=3, include_story_cg=True), [])
                # 3. Specific chapter + scene with explicit CG intent returns exact CG only
                hit_cg = game_wiki_engine.search_wiki_images("Division EP3 壞結局 CG", max_results=3)
                self.assertEqual([x["id"] for x in hit_cg], ["cg_s2_ep3_ending"])
                # 4. include_story_cg=True works without "CG" word when chapter+scene is specific
                hit_flag = game_wiki_engine.search_wiki_images("Division EP3 宿舍大火", max_results=3, include_story_cg=True)
                self.assertEqual([x["id"] for x in hit_flag], ["cg_s2_ep3_ending"])
                # 5. Tool string marks spoiler warning
                pending: list[dict] = []
                tok = game_wiki_engine.pending_wiki_images.set(pending)
                try:
                    msg = assistant_tools.send_game_wiki_image("Division EP3 宿舍大火", max_results=1, include_story_cg=True)
                    self.assertIn("含劇透防雷遮罩", msg)
                    self.assertEqual([x["id"] for x in pending], ["cg_s2_ep3_ending"])
                finally:
                    game_wiki_engine.pending_wiki_images.reset(tok)
                # 6. dispatch_wiki_images sends native spoiler attachment WITHOUT embed.set_image
                channel = MagicMock()
                channel.guild = SimpleNamespace(id=111111)
                channel.send = AsyncMock()
                sent_cg = await dispatch_wiki_images(channel, [hit_cg[0]])
                self.assertEqual(sent_cg, 1)
                kw = channel.send.await_args.kwargs
                self.assertTrue(kw["file"].spoiler)
                self.assertIsNone(kw["embed"].image.url)
                self.assertIn("劇透防雷", kw["embed"].title)
                self.assertIn("防雷提醒", kw["embed"].description)
                # 7. dispatch_wiki_images dispatches up to 3 non-spoiler images
                channel.send.reset_mock()
                three = game_wiki_engine.search_wiki_images("角色X 立繪", max_results=3)
                self.assertEqual(len(three), 3)
                sent_3 = await dispatch_wiki_images(channel, three)
                self.assertEqual(sent_3, 3)

    async def test_dispatch_same_server_native_forward_and_fallback(self):
        item = _make_discord_image_item()
        channel = MagicMock()
        channel.guild = SimpleNamespace(id=111111)
        channel.send = AsyncMock()

        count = await dispatch_wiki_images(channel, [item])
        self.assertEqual(count, 1)
        self.assertEqual(channel.send.await_count, 2)

        first_kwargs = channel.send.await_args_list[0].kwargs
        self.assertIn("embed", first_kwargs)
        self.assertIn("攻略作者A", first_kwargs["embed"].description)
        self.assertIn("#攻略討論區", first_kwargs["embed"].description)
        self.assertIn(item["source_url"], first_kwargs["embed"].description)
        self.assertIn("2025 舊制提醒", first_kwargs["embed"].description)

        second_kwargs = channel.send.await_args_list[1].kwargs
        ref = second_kwargs["reference"]
        self.assertIsInstance(ref, discord.MessageReference)
        self.assertEqual(ref.type, discord.MessageReferenceType.forward)
        self.assertEqual(ref.message_id, 333333)
        self.assertEqual(ref.channel_id, 222222)
        self.assertEqual(ref.guild_id, 111111)

        # Fallback when native forward raises HTTPException
        channel.send.reset_mock()
        fake_resp = SimpleNamespace(status=404, reason="Unknown Message")
        http_err = discord.HTTPException(fake_resp, "Unknown Message")
        channel.send.side_effect = [None, http_err, None]

        count_fb = await dispatch_wiki_images(channel, [item])
        self.assertEqual(count_fb, 1)
        self.assertEqual(channel.send.await_count, 3)
        fallback_kwargs = channel.send.await_args_list[2].kwargs
        self.assertNotIn("file", fallback_kwargs)
        self.assertIn("無法直接轉發原訊息", fallback_kwargs["embed"].description)
        self.assertIn(item["source_url"], fallback_kwargs["embed"].description)

    async def test_dispatch_cross_server_never_reuploads(self):
        item = _make_discord_image_item(source_guild_id=111111)
        other_channel = MagicMock()
        other_channel.guild = SimpleNamespace(id=999999)
        other_channel.send = AsyncMock()

        count = await dispatch_wiki_images(other_channel, [item])
        self.assertEqual(count, 1)
        other_channel.send.assert_awaited_once()
        kwargs = other_channel.send.await_args.kwargs
        self.assertNotIn("reference", kwargs)
        self.assertNotIn("file", kwargs)
        emb = kwargs["embed"]
        self.assertIn(item["source_url"], emb.description)
        self.assertIn("跨伺服器", emb.description)

    async def test_dispatch_local_file_and_png_bytes(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            pack_dir = Path(tmpdir)
            (pack_dir / "wiki").mkdir()
            (pack_dir / "images").mkdir()
            (pack_dir / "images" / "boss_map.png").write_bytes(_make_png_bytes(64, 64))
            secret_file = pack_dir.parent / "secret_outside.png"
            secret_file.write_bytes(_make_png_bytes(16, 16))
            try:
                with patch.dict(os.environ, {"GAME_WIKI_DIR": str(pack_dir)}):
                    # Path traversal must be blocked
                    self.assertIsNone(game_wiki_engine._safe_wiki_image_path(f"../{secret_file.name}"))
                    self.assertIsNone(game_wiki_engine._safe_wiki_image_path("/etc/passwd"))
                    safe = game_wiki_engine._safe_wiki_image_path("images/boss_map.png")
                    self.assertIsNotNone(safe)

                    channel = MagicMock()
                    channel.guild = SimpleNamespace(id=555)
                    channel.send = AsyncMock()

                    traversal_item = {
                        "id": "bad_trav",
                        "title": "不該送出的外部檔案",
                        "source_type": "local_file",
                        "local_path": f"../{secret_file.name}",
                        "source_author": "攻擊者",
                        "source_label": "測試",
                    }
                    local_item = {
                        "id": "local_1",
                        "title": "Boss 站位圖",
                        "source_type": "local_file",
                        "local_path": "images/boss_map.png",
                        "source_author": "作者C",
                        "source_label": "社群手繪攻略",
                    }
                    bytes_item = {
                        "id": "bytes_1",
                        "title": "統計分布圖",
                        "kind": "png_bytes",
                        "png_bytes": _make_png_bytes(48, 48),
                        "filename": "stats_chart.png",
                        "source_label": "Python 本地統計",
                    }

                    sent = await dispatch_wiki_images(channel, [traversal_item, local_item])
                    self.assertEqual(sent, 1)
                    channel.send.assert_awaited_once()
                    kw1 = channel.send.await_args.kwargs
                    self.assertIsInstance(kw1["file"], discord.File)
                    self.assertEqual(kw1["file"].filename, "boss_map.png")
                    self.assertEqual(kw1["embed"].image.url, "attachment://boss_map.png")
                    self.assertIn("作者C", kw1["embed"].description)

                    channel.send.reset_mock()
                    sent_bytes = await dispatch_wiki_images(channel, [bytes_item])
                    self.assertEqual(sent_bytes, 1)
                    kw2 = channel.send.await_args.kwargs
                    self.assertIsInstance(kw2["file"], discord.File)
                    self.assertEqual(kw2["file"].filename, "stats_chart.png")
                    self.assertEqual(kw2["embed"].image.url, "attachment://stats_chart.png")
                    self.assertIn("Python 本地統計", kw2["embed"].description)
            finally:
                if secret_file.exists():
                    secret_file.unlink()

    async def test_japanese_chat_flushes_wiki_images_to_main_only(self):
        settings = BotSettings(
            env_file=".env",
            bot_instance_name="TestJPBot",
            discord_bot_token="tok",
            gemini_api_key="key",
            target_channel_id=1001,
            tts_channel_id=1002,
            enable_japanese_mode=True,
            enable_flashcard_mode=False,
            enable_game_wiki=True,
            enable_voice_tts=True,
            enable_safety_guardrail=False,
        )

        main_ch = MagicMock()
        main_ch.id = 1001
        main_ch.guild = SimpleNamespace(id=777)
        main_ch.send = AsyncMock()
        typing_cm = MagicMock()
        typing_cm.__aenter__ = AsyncMock(return_value=None)
        typing_cm.__aexit__ = AsyncMock(return_value=None)
        main_ch.typing.return_value = typing_cm

        tts_ch = MagicMock()
        tts_ch.id = 1002
        tts_ch.guild = SimpleNamespace(id=777)
        tts_ch.send = AsyncMock()

        tts_cog = MagicMock(spec=["enqueue_ai_speech"])
        tts_cog.enqueue_ai_speech = AsyncMock()

        bot = MagicMock()
        bot.user = SimpleNamespace(id=99999)
        bot.get_channel.side_effect = lambda cid: main_ch if cid == 1001 else (tts_ch if cid == 1002 else None)
        bot.get_cog.side_effect = lambda name: tts_cog if name == "TtsCog" else None

        msg = MagicMock()
        msg.id = 4444
        msg.channel = main_ch
        msg.guild = main_ch.guild
        msg.author = SimpleNamespace(display_name="Ken", display_avatar=None)
        msg.clean_content = "請給我看攻略圖"
        msg.attachments = []
        msg.stickers = []

        sample_img = _make_discord_image_item(source_guild_id=777)

        async def _fake_prepare_chat(*args, **kwargs):
            game_wiki_engine.queue_wiki_images([sample_img], max_per_turn=2)
            return "[JP]地図を送るね。\n[ZH]攻略圖已經幫你附在主頻道囉。", "gemini-flash-lite-latest"

        with (
            patch("core.chat_pipeline.build_chat_history_contents", new=AsyncMock(return_value=["dummy"])),
            patch("core.chat_pipeline.prepare_and_generate_chat_response", new=_fake_prepare_chat),
            patch("core.chat_pipeline._get_tts_cog", return_value=tts_cog),
        ):
            await handle_japanese_learning_chat(bot, MagicMock(), settings, msg)

        # tts_channel receives only user mirror embed + pure Japanese text, NEVER wiki image embeds or forwards
        self.assertEqual(tts_ch.send.await_count, 2)
        mirror_emb = tts_ch.send.await_args_list[0].kwargs["embed"]
        self.assertIn("(來自綜合頻道)", mirror_emb.author.name)
        self.assertEqual(tts_ch.send.await_args_list[1].kwargs, {"content": "地図を送るね。"})
        for call in tts_ch.send.await_args_list:
            self.assertNotIn("reference", call.kwargs)
            self.assertNotIn("file", call.kwargs)
        tts_cog.enqueue_ai_speech.assert_awaited_once()

        # main_channel receives synchronized reply + attribution embed + native forward
        self.assertEqual(main_ch.send.await_count, 3)
        attr_emb = main_ch.send.await_args_list[1].kwargs["embed"]
        self.assertIn("EP2 圖書館路線圖", attr_emb.title)
        fwd_ref = main_ch.send.await_args_list[2].kwargs["reference"]
        self.assertEqual(fwd_ref.type, discord.MessageReferenceType.forward)

    async def test_wiki_search_view_image_button_single_and_picker(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            pack_dir = Path(tmpdir)
            (pack_dir / "wiki").mkdir()
            entry_single = {
                "id": "entry_one",
                "category": "guide",
                "category_label": "玩法與系統指南",
                "name_zh": "單圖條目",
                "body": "測試內容",
            }
            entry_multi = {
                "id": "entry_two",
                "category": "guide",
                "category_label": "玩法與系統指南",
                "name_zh": "雙圖條目",
                "body": "測試內容二",
            }
            catalog = {
                "images": [
                    _make_discord_image_item(
                        id="img_s1",
                        title="單張攻略圖",
                        entry_ids=["entry_one"],
                    ),
                    _make_discord_image_item(
                        id="img_m1",
                        title="第一張攻略圖",
                        entry_ids=["entry_two"],
                        source_message_id=444001,
                        source_url="https://discord.com/channels/111111/222222/444001",
                    ),
                    _make_discord_image_item(
                        id="img_m2",
                        title="第二張攻略圖",
                        entry_ids=["entry_two"],
                        source_message_id=444002,
                        source_url="https://discord.com/channels/111111/222222/444002",
                    ),
                ]
            }
            (pack_dir / "image_catalog.json").write_text(json.dumps(catalog, ensure_ascii=False), encoding="utf-8")

            with patch.dict(os.environ, {"GAME_WIKI_DIR": str(pack_dir)}):
                # Single image button test
                view_single = WikiSearchView(
                    query="單圖條目",
                    entries=[entry_single],
                    focused_snippets={"entry_one": ("測試內容", False)},
                )
                labels_single = [getattr(c, "label", "") for c in view_single.children]
                self.assertIn("🖼️ 引用攻略圖 (1)", labels_single)

                inter_single = MagicMock()
                inter_single.channel = MagicMock()
                inter_single.channel.guild = SimpleNamespace(id=111111)
                inter_single.channel.send = AsyncMock()
                inter_single.response = MagicMock()
                inter_single.response.defer = AsyncMock()
                inter_single.response.send_message = AsyncMock()
                inter_single.followup = MagicMock()
                inter_single.followup.send = AsyncMock()

                await view_single._on_cite_images(inter_single)
                inter_single.response.defer.assert_awaited_once_with(ephemeral=True)
                self.assertEqual(inter_single.channel.send.await_count, 2)
                inter_single.followup.send.assert_awaited_once()
                self.assertTrue(inter_single.followup.send.await_args.kwargs["ephemeral"])

                # Multi-image picker flow test
                view_multi = WikiSearchView(
                    query="雙圖條目",
                    entries=[entry_multi],
                    focused_snippets={"entry_two": ("測試內容二", False)},
                )
                labels_multi = [getattr(c, "label", "") for c in view_multi.children]
                self.assertIn("🖼️ 引用攻略圖 (2)", labels_multi)

                inter_multi = MagicMock()
                inter_multi.response = MagicMock()
                inter_multi.response.send_message = AsyncMock()

                await view_multi._on_cite_images(inter_multi)
                inter_multi.response.send_message.assert_awaited_once()
                sent_kw = inter_multi.response.send_message.await_args.kwargs
                self.assertTrue(sent_kw["ephemeral"])
                picker = sent_kw["view"]
                self.assertIsInstance(picker, WikiImagePickerView)
                self.assertEqual(len(picker.images), 2)

                # Selecting second image from picker
                inter_pick = MagicMock()
                inter_pick.data = {"values": ["1"]}
                inter_pick.channel = MagicMock()
                inter_pick.channel.guild = SimpleNamespace(id=111111)
                inter_pick.channel.send = AsyncMock()
                inter_pick.response = MagicMock()
                inter_pick.response.defer = AsyncMock()
                inter_pick.followup = MagicMock()
                inter_pick.followup.send = AsyncMock()

                await picker._on_select_image(inter_pick)
                inter_pick.response.defer.assert_awaited_once_with(ephemeral=True)
                self.assertEqual(inter_pick.channel.send.await_count, 2)
                self.assertEqual(
                    inter_pick.channel.send.await_args_list[1].kwargs["reference"].message_id,
                    444002,
                )
                inter_pick.followup.send.assert_awaited_once()
                self.assertTrue(inter_pick.followup.send.await_args.kwargs["ephemeral"])


if __name__ == "__main__":
    unittest.main()
