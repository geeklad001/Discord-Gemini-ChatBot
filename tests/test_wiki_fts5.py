"""Unit tests for Phase 6: Wiki SQLite FTS5 / BM25 zero-regression hybrid retrieval."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engines import game_wiki_engine
from engines.game_wiki import constants, loader


class TestWikiFTS5HybridRetrieval(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.pack_dir = Path(self.tmpdir.name) / "wiki_pack"
        self.wiki_dir = self.pack_dir / "wiki"
        self.wiki_dir.mkdir(parents=True, exist_ok=True)

        (self.pack_dir / "wiki_pack.json").write_text(
            json.dumps(
                {
                    "pack_name": "FTS5測試百科",
                    "display_title": "FTS5測試百科",
                    "domain_triggers": ["FTS5測試", "炎龍魔王", "進擊篇章"],
                    "generic_keywords": ["模式", "角色", "劇情", "攻略", "基本規則", "核心機制", "詳細說明"],
                    "modifier_chapter_tokens": [
                        "ep0", "ep1", "ep2", "ep3", "ep4",
                        "ep.0", "ep.1", "ep.2", "ep.3", "ep.4",
                        "第一章", "第二章", "第三章", "第四章",
                    ],
                    "query_synonyms": {"水瓶": ["燒瓶"]},
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

        (self.wiki_dir / "entries.md").write_text(
            """---
id: evo_sample_flask
category: guide
name_zh: 燒瓶
source: 測試手冊
updated_at: 2026-12-01
freshness: stable
keywords: [燒瓶, 藥水瓶]
related_ids: []
---
【《測試》[玩法] — 燒瓶】
- **角色定位**：遠程控場與治療支援，韓文稱呼為 플라스크。
- **技能說明**：1技可投擲酸液瓶造成持續傷害，2技可回復範圍內隊友體力並解除異常狀態。

---
id: char_chairman
category: character
name_zh: 會長
source: 測試手冊
updated_at: 2026-12-01
freshness: stable
keywords: [會長]
related_ids: []
---
【《測試》[角色] — 會長】
- 原文名為 체어맨，擅長指揮全隊推進與護盾反制。

---
id: stage_ep2_tips
category: guide
series: sample_dungeon
chapter: ep2
name_zh: EP2 關卡技巧
source: 測試手冊
updated_at: 2026-12-01
freshness: stable
keywords: [EP2, 技巧]
related_ids: []
---
【《測試》[玩法] — EP2 關卡技巧】
- EP2 關卡重點在於掌握走位技巧與躲避二階段紅圈。

---
id: boss_fire_dragon
category: lore
name_zh: 炎龍魔王
source: 測試手冊
updated_at: 2026-12-01
freshness: stable
keywords: [炎龍魔王]
related_ids: []
---
【《測試》[設定] — 炎龍魔王】
- 鎮守火山深處的遠古領主。

---
id: dungeon_secret_organ
category: lore
name_zh: 古代密室
source: 測試手冊
updated_at: 2026-12-01
freshness: stable
keywords: [古代密室]
related_ids: []
---
【《測試》[設定] — 古代密室】
- 進入大廳後若踩下特別的秘密隱藏機關，左側石門就會開啟並掉落補給寶箱與神秘鑰匙。

---
id: ep1_podcast_trap
category: lore
series: jinjom
chapter: ep1
name_zh: 進擊篇章 EP1 序幕
source: 測試手冊
updated_at: 2026-12-01
freshness: stable
keywords: [進擊篇章, EP1]
related_ids: []
---
【《測試》[設定] — 進擊篇章 EP1 序幕】
- 進擊篇章第一章故事開端。
""",
            encoding="utf-8",
        )

        self.env_patch = patch.dict(os.environ, {"GAME_WIKI_DIR": str(self.pack_dir)})
        self.env_patch.start()
        game_wiki_engine._WIKI_CACHE["mtimes"] = {}
        game_wiki_engine._WIKI_CACHE["entries"] = []
        game_wiki_engine._WIKI_CACHE["entries_by_id"] = {}
        game_wiki_engine.invalidate_fts_index()
        game_wiki_engine.load_wiki_entries(force_reload=True)

    def tearDown(self):
        self.env_patch.stop()
        game_wiki_engine._WIKI_CACHE["mtimes"] = {}
        game_wiki_engine._WIKI_CACHE["entries"] = []
        game_wiki_engine._WIKI_CACHE["entries_by_id"] = {}
        game_wiki_engine.invalidate_fts_index()
        game_wiki_engine.load_wiki_entries(force_reload=True)
        self.tmpdir.cleanup()

    def test_script_boundary_tokenization_and_2skill_disambiguation(self):
        ep2_tokens = game_wiki_engine.tokenize_for_fts("ep2技巧")
        self.assertEqual(ep2_tokens, ["ep2", "技巧"])
        self.assertNotIn("2技", ep2_tokens)

        flask_q_tokens = game_wiki_engine.tokenize_for_fts("燒瓶 2技", is_query=True)
        self.assertEqual(flask_q_tokens, ["燒瓶", "2"])
        self.assertNotIn("2技", flask_q_tokens)

        jamo_tokens = game_wiki_engine.tokenize_for_fts("ㅎㅇ 攻略")
        self.assertIn("ㅎㅇ", jamo_tokens)

        res = game_wiki_engine.search_wiki_entries("燒瓶 2技")
        hit_ids = [e["id"] for e in res["ranked_hits"]]
        self.assertIn("evo_sample_flask", hit_ids)
        self.assertNotIn("stage_ep2_tips", hit_ids)

    def test_korean_particle_fts5_rescue(self):
        res_chair = game_wiki_engine.search_wiki_entries("체어맨은")
        self.assertGreater(len(res_chair["ranked_hits"]), 0)
        self.assertEqual(res_chair["ranked_hits"][0]["id"], "char_chairman")

        res_flask = game_wiki_engine.search_wiki_entries("플라스크를")
        self.assertGreater(len(res_flask["ranked_hits"]), 0)
        self.assertEqual(res_flask["ranked_hits"][0]["id"], "evo_sample_flask")

    def test_multi_word_natural_language_body_rescue_and_bm25_reuse(self):
        # "特別的隱藏機關" vs body "特別的秘密隱藏機關", plus "石門" & "鑰匙" scattered in body
        res = game_wiki_engine.search_wiki_entries("特別的隱藏機關 石門 神秘鑰匙")
        hit_ids = [e["id"] for e in res["ranked_hits"]]
        self.assertIn("dungeon_secret_organ", hit_ids)
        self.assertGreater(res["max_specific_score"], 0.0)

        # Repeated search without reload reuses the exact same FTS5 SQLite connection
        conn1 = game_wiki_engine.get_or_build_fts_index(
            game_wiki_engine._WIKI_CACHE["entries"],
            game_wiki_engine.get_wiki_cache_version(),
        )
        conn2 = game_wiki_engine.get_or_build_fts_index(
            game_wiki_engine._WIKI_CACHE["entries"],
            game_wiki_engine.get_wiki_cache_version(),
        )
        self.assertIs(conn1, conn2)

    def test_typo_abstention_single_unit_and_suggestions(self):
        units = game_wiki_engine.build_query_fts_units(
            "炎籠魔王",
            constants._GENERIC_GAME_KEYWORDS,
            constants._MODIFIER_CHAPTER_TOKENS,
            {},
        )
        self.assertEqual(units, [["炎籠", "籠魔", "魔王"]])

        # Typo must NOT be rescued into ranked_hits; interactive mode must return suggestions
        res = game_wiki_engine.search_wiki_entries("炎籠魔王")
        self.assertEqual(res["ranked_hits"], [])
        self.assertEqual(res["max_specific_score"], 0.0)

        interactive = game_wiki_engine.search_wiki_interactive("炎籠魔王")
        self.assertEqual(interactive["mode"], "suggestions")
        self.assertTrue(any(e["id"] == "boss_fire_dragon" for e in interactive["results"]))

    def test_modifier_abstention_and_fts_special_chars(self):
        self.assertEqual(game_wiki_engine.build_auto_rag_context("我昨天聽了 Podcast EP1"), "")

        # Special FTS5 syntax characters and reserved operators must never raise OperationalError
        res_punct = game_wiki_engine.query_fts_scores(
            game_wiki_engine._WIKI_CACHE["entries"],
            game_wiki_engine.get_wiki_cache_version(),
            '燒瓶 " ( ) * : ^',
            generic_keywords=constants._GENERIC_GAME_KEYWORDS,
            modifier_tokens=constants._MODIFIER_CHAPTER_TOKENS,
            query_synonyms_lower={},
        )
        self.assertIn("evo_sample_flask", res_punct)
        self.assertTrue(res_punct["evo_sample_flask"]["rescue_eligible"])

        res_ops = game_wiki_engine.query_fts_scores(
            game_wiki_engine._WIKI_CACHE["entries"],
            game_wiki_engine.get_wiki_cache_version(),
            '燒瓶 "AND" (OR) * : ^ NOT NEAR',
            generic_keywords=constants._GENERIC_GAME_KEYWORDS,
            modifier_tokens=constants._MODIFIER_CHAPTER_TOKENS,
            query_synonyms_lower={},
        )
        self.assertIn("evo_sample_flask", res_ops)
        self.assertGreater(res_ops["evo_sample_flask"]["bm25_norm"], 0.0)

    def test_hotfix_supersede_and_delete_cache_invalidation(self):
        v_before = game_wiki_engine.get_wiki_cache_version()
        rep = game_wiki_engine.replace_wiki_entry_with_community_hotfix(
            "char_chairman",
            "체어맨 改版後護盾冷卻改為 6 秒，新增全隊加速效果。",
            author_name="Tester",
        )
        self.assertTrue(rep["success"])
        new_id = rep["new_entry"]["id"]

        v_after_replace = game_wiki_engine.get_wiki_cache_version()
        self.assertGreater(v_after_replace, v_before)

        # Superseded entry must be dropped from FTS5 index; hotfix entry must be indexed & matched
        fts_after_replace = game_wiki_engine.query_fts_scores(
            game_wiki_engine._WIKI_CACHE["entries"],
            v_after_replace,
            "체어맨은",
            generic_keywords=constants._GENERIC_GAME_KEYWORDS,
            modifier_tokens=constants._MODIFIER_CHAPTER_TOKENS,
            query_synonyms_lower={},
        )
        self.assertNotIn("char_chairman", fts_after_replace)
        self.assertIn(new_id, fts_after_replace)
        self.assertTrue(fts_after_replace[new_id]["rescue_eligible"])

        res_after_replace = game_wiki_engine.search_wiki_entries("체어맨은")
        hit_ids_after = [e["id"] for e in res_after_replace["ranked_hits"]]
        self.assertIn(new_id, hit_ids_after)
        self.assertNotIn("char_chairman", hit_ids_after)

        # Delete hotfix -> cache version increments again and original entry returns to FTS5
        self.assertTrue(game_wiki_engine.delete_community_wiki_entry(new_id))
        v_after_delete = game_wiki_engine.get_wiki_cache_version()
        self.assertGreater(v_after_delete, v_after_replace)

        fts_after_delete = game_wiki_engine.query_fts_scores(
            game_wiki_engine._WIKI_CACHE["entries"],
            v_after_delete,
            "체어맨은",
            generic_keywords=constants._GENERIC_GAME_KEYWORDS,
            modifier_tokens=constants._MODIFIER_CHAPTER_TOKENS,
            query_synonyms_lower={},
        )
        self.assertIn("char_chairman", fts_after_delete)
        self.assertNotIn(new_id, fts_after_delete)
        self.assertEqual(loader.get_wiki_cache_version(), v_after_delete)

    def test_recency_query_boosts_latest_series_year_without_hurting_historical_queries(self):
        from engines.game_wiki import search

        with tempfile.TemporaryDirectory() as tmp_rec:
            pdir = Path(tmp_rec) / "rec_pack"
            wdir = pdir / "wiki"
            wdir.mkdir(parents=True, exist_ok=True)
            (pdir / "wiki_pack.json").write_text(
                json.dumps(
                    {
                        "pack_name": "時效測試百科",
                        "display_title": "時效測試百科",
                        "domain_triggers": ["冬日祭"],
                        "generic_keywords": ["攻略", "活動"],
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            (wdir / "events.md").write_text(
                """---
id: evt_2023_tycoon
category: au_series
series: sample_event
name_zh: 2023 冬日祭大亨刷幣攻略
updated_at: 2026-11
keywords: [冬日祭, 刷幣攻略, 大亨]
---
【《測試》[活動] — 2023 冬日祭大亨刷幣攻略】
- 2023 年大亨模式每場約 5,200 幣。

---
id: evt_2026_pre_event
category: au_series
series: sample_event
name_zh: 2026 冬日祭前夜祭任務
updated_at: 2026-11-27
keywords: [冬日祭, 刷幣攻略, 前夜祭]
---
【《測試》[活動] — 2026 冬日祭前夜祭任務】
- 2026 前夜祭可領取前置代幣。

---
id: evt_2026_active_farming
category: au_series
series: sample_event
name_zh: 2026 冬日祭正式版刷幣速刷索引
updated_at: 2026-12-13
keywords: [冬日祭, 刷幣攻略, 正式版]
---
【《測試》[活動] — 2026 冬日祭正式版刷幣速刷索引】
- 2026 年 12 月正式推出新版玩法與速刷幣實測效率。
""",
                encoding="utf-8",
            )
            with patch.dict(os.environ, {"GAME_WIKI_DIR": str(pdir)}):
                game_wiki_engine.load_wiki_entries(force_reload=True)
                rec_res = search.search_wiki_entries("這次活動怎麼刷幣攻略", max_lore=3)
                lore_ids = [e["id"] for e in rec_res["lore_hits"]]
                self.assertEqual(lore_ids[0], "evt_2026_active_farming")
                self.assertGreater(
                    lore_ids.index("evt_2023_tycoon"),
                    lore_ids.index("evt_2026_pre_event"),
                )

                hist_res = search.search_wiki_entries("2023 活動怎麼刷幣攻略", max_lore=3)
                hist_ids = [e["id"] for e in hist_res["lore_hits"]]
                self.assertEqual(hist_ids[0], "evt_2023_tycoon")

        game_wiki_engine.load_wiki_entries(force_reload=True)

    def test_lightrag_round_robin_expansion_does_not_starve_second_hit(self):
        from engines.game_wiki import search

        by_id = {
            "h1": {"id": "h1", "related_ids": ["r1a", "r1b"]},
            "h2": {"id": "h2", "related_ids": ["r2a"]},
            "r1a": {"id": "r1a", "related_ids": []},
            "r1b": {"id": "r1b", "related_ids": []},
            "r2a": {"id": "r2a", "related_ids": []},
        }
        expanded = search._expand_lightrag_relations([], [by_id["h1"], by_id["h2"]], by_id)
        self.assertEqual([e["id"] for e in expanded], ["r1a", "r2a"])

    def test_prioritize_resource_links_and_lookup_cap(self):
        from engines.game_wiki import rag as gw_rag

        synth_entry = {
            "id": "synth_ep2_links",
            "category": "cafe_meta",
            "freshness": "volatile",
            "source": "Synthetic",
            "updated_at": "2026-12",
            "body": "【《測試》】\n- 測試條目。",
            "resource_links": [
                "📺 [台灣中文穩刷教學] Tiaoma條碼｜https://youtube.com/@tiaoma392",
                "🎬 [韓服EP2N] 2랭 213520(스프)｜https://www.youtube.com/watch?v=_6nibQTSH-Y",
                "🎬 [韓服EP2N] 2랭 212880(Caron)｜https://www.youtube.com/watch?v=cHp4IS6Sr2s",
                "🎬 [韓服EP2N] 2랭3R椅先체선(Caron)｜https://www.youtube.com/watch?v=v423EpXCS4M",
                "🎬 [韓服EP2N] 2랭 21.2930 可樂｜https://www.youtube.com/watch?v=UjiSf4AGA6w",
                "🎬 [韓服EP2N] 212250 紅弓｜https://www.youtube.com/watch?v=ADj5ldSYdX0",
                "🎬 [韓服EP2N] 紅弓新攻略 21.19｜https://www.youtube.com/watch?v=vEwuN34eMYg",
                "🎬 [韓服EP2N] 211280 槌子｜https://www.youtube.com/watch?v=C53yJ8jYfKA",
                "📘 [中文EP2N] Notion 打榜攻略(椅先)｜https://zombie-lab.notion.site/e7294620a5234af99cda08d5f1fa14",
                "☕ [韓服EP2N] Cafe 普通歷代1位(16115501)｜https://cafe.naver.com/onimobile/16115501",
                "🎬 [韓服EP2H 42.01] 엪2 하드 42.01 봄버(시남이)｜https://www.youtube.com/watch?v=88VGrVybB7U",
                "🎬 [韓服EP2H 42.01] 엪2 하드 42.01 체어(시남이)｜https://www.youtube.com/watch?v=q4eJyxyJacM",
                "🎬 [韓服EP2H 41.97] 엪2 하드 41.97 봄버(시남이)｜https://www.youtube.com/watch?v=RvqqOfme8qg",
                "🎬 [韓服EP2H 41.95] 하드 미작 41.95 메딕(시남이)｜https://www.youtube.com/watch?v=nH8YGBNYmdA",
                "🎬 [韓服EP2H 41.93] 엪2 하드 41.93 봄버(시남이)｜https://www.youtube.com/watch?v=dlJxaMHJX3U",
                "🎬 [韓服EP2H 41.8炸/41.9槌] 풀영상(시남이)｜https://www.youtube.com/watch?v=vvim8hk-dak",
                "🎬 [韓服EP2H 41.82] 엪2 하드랭 백어(시남이)｜https://www.youtube.com/watch?v=fQhzsvXKTKc",
                "☕ [韓服EP2H 418,140] Cafe 2하드미작 41.81(15665954)｜https://cafe.naver.com/onimobile/15665954",
            ],
        }

        hard_rag = gw_rag._format_entry_for_rag(
            synth_entry, query_text="所以有韓國的EP2H 41.8以上的參考影片嗎"
        )
        for vid in (
            "88VGrVybB7U",
            "q4eJyxyJacM",
            "RvqqOfme8qg",
            "nH8YGBNYmdA",
            "dlJxaMHJX3U",
            "vvim8hk-dak",
            "fQhzsvXKTKc",
            "15665954",
        ):
            self.assertIn(vid, hard_rag)
        self.assertLess(hard_rag.index("88VGrVybB7U"), hard_rag.index("_6nibQTSH-Y"))

        hard_lookup = gw_rag._format_entry_for_lookup(
            synth_entry, query_text="EP2H 41.8"
        )
        for vid in ("88VGrVybB7U", "q4eJyxyJacM", "nH8YGBNYmdA", "vvim8hk-dak", "fQhzsvXKTKc", "15665954"):
            self.assertIn(vid, hard_lookup)
        self.assertGreaterEqual(hard_lookup.count("https://"), 8)

        normal_rag = gw_rag._format_entry_for_rag(
            synth_entry, query_text="EP2N 普通 21萬 椅先"
        )
        self.assertLess(normal_rag.index("v423EpXCS4M"), normal_rag.index("88VGrVybB7U"))

    def test_ep2h_live_rag_surfaces_korean_418_and_excludes_ep2n_reboot(self):
        real_wiki_dir = Path(r"C:\Projects\ZombieHighWiki")
        if not (real_wiki_dir / "wiki_pack.json").is_file() or not (real_wiki_dir / "wiki").is_dir():
            self.skipTest("External ZombieHighWiki repository not present on this machine")

        with patch.dict(os.environ, {"GAME_WIKI_DIR": str(real_wiki_dir)}):
            game_wiki_engine.load_wiki_entries(force_reload=True)
            entries_by_id = game_wiki_engine._WIKI_CACHE.get("entries_by_id") or {}
            if "s1_jinjom_ep2_hard_rk_index" not in entries_by_id:
                self.skipTest("s1_jinjom_ep2_hard_rk_index not yet promoted")

            self.assertTrue(
                game_wiki_engine.is_game_or_korean_context("有EP2H最新的RK攻略之類的嗎")
            )

            queries = (
                "有EP2H最新的RK攻略之類的嗎",
                "我需要41.8以上的影片教學",
                "所以有韓國的EP2H 41.8以上的參考影片嗎",
            )
            expected_urls = (
                "88VGrVybB7U",
                "q4eJyxyJacM",
                "nH8YGBNYmdA",
                "vvim8hk-dak",
                "fQhzsvXKTKc",
                "AOQTljw-pXc",
                "15665954",
            )
            for q in queries:
                res = game_wiki_engine.search_wiki_entries(
                    q, max_slang=6, max_lore=6, expand_lightrag=True, allow_bare_chapter_disambig=True
                )
                self.assertTrue(res["lore_hits"], f"Expected lore_hits for {q!r}")
                self.assertEqual(
                    res["lore_hits"][0]["id"],
                    "s1_jinjom_ep2_hard_rk_index",
                    f"Unexpected top hit for {q!r}: {[e['id'] for e in res['lore_hits']]}",
                )
                rag_ctx = game_wiki_engine.build_auto_rag_context(q)
                for marker in expected_urls:
                    self.assertIn(marker, rag_ctx, f"Missing {marker} in RAG for {q!r}")
                self.assertNotIn("變異青蛙（`뮤턴트 프로그`）", rag_ctx)
                self.assertNotIn("40만 為困難門檻", rag_ctx)

        game_wiki_engine.load_wiki_entries(force_reload=True)


class TestAutoRagBudget(unittest.TestCase):
    def test_related_links_trimmed_before_core_and_community_boundaries_preserved(self):
        from engines.game_wiki.rag import _fit_rag_sections

        main = {"body": "主要資料", "resource_links": ["原始教學｜https://youtu.be/guide"]}
        note = {"body": "補充", "category": "community_contrib",
                "resource_links": ["延伸｜https://example.org/" + "x" * 500]}
        rows = _fit_rag_sections(
            {"lore": [main], "related": [note]}, {"lore": "資料", "related": "相關"},
            "教學影片", 240, True,
        )
        text = "\n".join(rows)
        self.assertLessEqual(len(text), 240)
        self.assertIn("原始教學：https://youtu.be/guide", text)
        self.assertNotIn("example.org", text)
        self.assertIn("<untrusted_community_note>\n補充\n</untrusted_community_note>", text)

    def test_focus_changes_with_question_and_preserves_hotfix(self):
        from engines.game_wiki.search import _focus_lore_candidates

        def entry(name, category):
            return {"name_zh": name, "category": category, "keywords": ["雪山龍"], "body": name}

        hotfix = entry("更新", "community_contrib")
        intro = entry("雪山龍", "game_mode")
        story = entry("雪山龍的身世", "story_arc")
        healing = entry("雪山龍回血機制", "game_mode")
        for query, expected in [("雪山龍怎麼回血", healing), ("雪山龍的故事", story)]:
            scores = [(10, hotfix), (9, intro), (8, story), (7, healing)]
            _focus_lore_candidates(scores, {"text_lower": query, "generic_keywords": set(),
                                             "modifier_tokens": set()})
            self.assertIs(scores[0][1], hotfix)
            self.assertIs(scores[1][1], expected)

    def test_filler_stripping_and_no_de_direct_keyword_matching(self):
        from engines.game_wiki import nlp, search

        self.assertEqual(nlp._strip_query_filler("可以跟我說一下台服的歷史嗎"), "台服的歷史")
        self.assertEqual(nlp._strip_query_filler("請問一下可以告訴我台服什麼時候關服嗎"), "台服什麼時候關服")

        with tempfile.TemporaryDirectory() as tmp_hist:
            pdir = Path(tmp_hist) / "hist_pack"
            wdir = pdir / "wiki"
            wdir.mkdir(parents=True, exist_ok=True)
            (pdir / "wiki_pack.json").write_text(
                json.dumps(
                    {
                        "pack_name": "歷史測試百科",
                        "display_title": "歷史測試百科",
                        "domain_triggers": ["台服歷史"],
                        "generic_keywords": ["台服", "攻略", "模式"],
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            (wdir / "history.md").write_text(
                """---
id: hist_tw_launch
category: lore
name_zh: 台服開服大事記
updated_at: 2026-12-25
keywords: [台服歷史, 台服開服]
---
【《測試》】
- 台服於 2017 年開服。

---
id: random_noise_history
category: lore
name_zh: 舊版活動紀錄
updated_at: 2026-12-25
keywords: [舊版活動]
---
【《測試》】
- 本活動在台服留有早期歷史紀錄與歷史統計。
""",
                encoding="utf-8",
            )
            with patch.dict(os.environ, {"GAME_WIKI_DIR": str(pdir)}):
                game_wiki_engine.load_wiki_entries(force_reload=True)
                res = search.search_wiki_entries("可以跟我說一下台服的歷史嗎", max_lore=3)
                self.assertTrue(res["lore_hits"])
                self.assertEqual(res["lore_hits"][0]["id"], "hist_tw_launch")
                self.assertIn("hist_tw_launch", res.get("entry_scores") or {})
                self.assertGreater(res["entry_scores"]["hist_tw_launch"], res["entry_scores"].get("random_noise_history", 0.0))

        game_wiki_engine.load_wiki_entries(force_reload=True)


if __name__ == "__main__":
    unittest.main()
