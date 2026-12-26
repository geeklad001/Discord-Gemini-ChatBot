"""Exercise routing and Wiki provenance without live Discord, models or project DBs."""
import asyncio
import os
import unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, MagicMock, patch

import discord

from cogs.assistant.channel_commands import AssistantChannelMixin
from core import config
from core.access_control import GuardedView
from core.chat.cards import send_split_messages
from core.chat.coordinator import ChannelTurnCoordinator
from core.chat.dispatch import send_synchronized_response
from core.chat.evidence_view import attach_evidence, evidence_embed, evidence_pages
from core.chat.route import ChannelRoute, allows_voice
from engines.game_wiki import rag
from engines.game_wiki.evidence import Evidence, current_evidence


def fake_channel(cid, guild=77):
    return NS(id=cid, guild=NS(id=guild), send=AsyncMock())


class Routes(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.settings = config.BotSettings("example", "test", "tok", "key", 1, tts_channel_id=2, enable_voice_tts=False)
        self.channels = {i: fake_channel(i) for i in range(1, 4)}
        self.bot = NS(get_channel=self.channels.get, is_owner=AsyncMock(return_value=False))
        mock = patch("core.chat.prompts.assistant_db.get_channel_config", return_value=None)
        self.addCleanup(mock.stop)
        self.policy = mock.start()

    async def test_only_configured_pair_shares_context(self):
        origin = self.channels[3]
        self.policy.return_value = {"mode": "japanese"}
        self.assertEqual(ChannelRoute.resolve(self.bot, self.settings, origin).history_id, 3)
        await send_synchronized_response(self.bot, self.settings, origin, "[JP]ねこ[ZH]貓")
        origin.send.assert_awaited_once()
        self.channels[1].send.assert_not_awaited()
        self.channels[2].send.assert_not_awaited()
        self.assertEqual(ChannelRoute.resolve(self.bot, self.settings, self.channels[2]).history_id, 1)
        self.channels[1].guild.id = 8
        self.assertEqual(ChannelRoute.resolve(self.bot, self.settings, self.channels[2]).history_id, 2)

    async def test_private_thread_and_disabled_peer(self):
        thread = MagicMock(spec=discord.Thread)
        thread.id = 7
        thread.is_private.return_value = True
        self.assertFalse(allows_voice(thread))
        self.assertFalse(ChannelRoute.resolve(self.bot, self.settings, thread).paired)
        self.policy.side_effect = lambda cid: {"mode": "disabled"} if cid == 2 else None
        self.assertFalse(ChannelRoute.resolve(self.bot, self.settings, self.channels[1]).paired)

    async def test_separate_bursts_share_lock(self):
        coordinator = ChannelTurnCoordinator()
        received = []
        async def dispatch(message):
            received.append((message.channel.id, message.content))
        await asyncio.gather(*(
            coordinator.submit_and_run(1, NS(channel=self.channels[i], author=NS(id=88), content=str(i)),
                                       debounce_seconds=0.02, dispatch_fn=dispatch) for i in [1, 2]
        ))
        self.assertEqual(received, [(1, "1"), (2, "2")])

    async def test_admin_scope_and_member_denial(self):
        ctx = NS(channel=self.channels[1], guild=NS(id=77), send=AsyncMock(), author=NS(id=888))
        cog = NS(bot=self.bot, settings=self.settings, _has_admin_or_owner=AsyncMock(return_value=False))
        run = AssistantChannelMixin._handle_channel_command
        with patch("cogs.assistant.channel_commands.get_assistant_db") as db_factory:
            db = db_factory.return_value
            await run(cog, ctx, "list")
            db.list_channel_configs.assert_not_called()
            cog._has_admin_or_owner.return_value = True
            self.channels[3].guild.id = 9
            for act, arg in [("bind", "<#3> general"), ("flag", "wiki off <#3>"), ("style", "<#3> abc"), ("unbind", "<#3>")]:
                await run(cog, ctx, act, arg)
            db.upsert_channel_config.assert_not_called()
            db.delete_channel_config.assert_not_called()
            await run(cog, ctx, "inspect", "<#2>")
            self.assertIn("<#1>", ctx.send.await_args.kwargs["embed"].description)
            await run(cog, ctx, "bind", "<#2> general")
            db.upsert_channel_config.assert_called_once_with(2, guild_id=77, mode="general")

    def test_reload_snapshot_has_no_process_writes(self):
        new = dict(DB_NAME="second.db", TARGET_CHANNEL_ID="10", DISCORD_BOT_TOKEN="tok", GEMINI_API_KEY="key")
        with patch.dict(os.environ, {"DB_NAME": "first.db"}, clear=True), patch.object(config, "dotenv_values", return_value=new):
            self.assertEqual(config.reload_settings_snapshot("example").target_channel_id, 10)
            self.assertEqual(os.environ["DB_NAME"], "first.db")
            new["TARGET_CHANNEL_ID"] = "bad"
            with self.assertRaises(ValueError):
                config.reload_settings_snapshot("example")
            self.assertEqual(os.environ["DB_NAME"], "first.db")


class References(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.trace = Evidence()
        token = current_evidence.set(self.trace)
        self.addCleanup(current_evidence.reset, token)
        self.entry = dict(id="one", name_zh="第一項", source="本地測試", body="內容", updated_at="2025")

    async def test_budget_removes_unseen_results(self):
        sections = {"slang": [], "lore": [self.entry], "related": [dict(self.entry, id="two", body="x"*250)]}
        await asyncio.to_thread(rag._fit_rag_sections, sections, {}, "內容", 85, False)
        self.assertEqual(list(self.trace.entries), ["one"])
        self.assertIn("直接", self.trace.status)

    async def test_tool_snapshot_is_ephemeral_and_preserves_existing_view(self):
        self.entry.update(source="notes.md / Naver Cafe (14429433, 14506427) / Discord 123456789012345678",
                          resource_links=["附件.txt｜https://cafe.naver.com/onimobile/14429433"])
        result = dict(ranked_hits=[self.entry], related_hits=[], dynamic_notes=[])
        with patch.object(rag, "search_wiki_entries", return_value=result) as search:
            await asyncio.to_thread(rag.lookup_game_wiki_tool_impl, "測試")
            view = GuardedView()
            view.add_item(discord.ui.Button(label="existing"))
            self.assertIs(attach_evidence(self.trace, view), view)
            self.entry["resource_links"].clear()
            response = NS(send_message=AsyncMock())
            await view.children[1].callback(NS(response=response))
            self.assertEqual(search.call_count, 1)
            kw = response.send_message.await_args.kwargs
            self.assertTrue(kw["ephemeral"])
            text = kw["embed"].description
            self.assertIn("https://cafe.naver.com/onimobile/14429433", text)
            self.assertIn("14506427", text)
            self.assertNotIn("附件.txt", text)
            self.assertNotIn("notes.md", text)
            self.assertNotIn("123456789012345678", text)
            ch = fake_channel(5)
            self.assertEqual(await send_split_messages(ch, "x"*2001, view=view), 2)
            self.assertIs(ch.send.await_args_list[0].kwargs["view"], view)
            self.assertNotIn("view", ch.send.await_args_list[1].kwargs)

    async def test_rag_only_lists_links_that_fit_and_removes_duplicates(self):
        links = [f"https://example.com/post/{i}" for i in range(5)]
        entry = dict(self.entry, resource_links=links, guide_url=links[0])
        rendered = rag._fit_rag_sections({"slang": [], "lore": [entry], "related": []}, {}, "", 4000, False)
        self.assertNotIn(links[4], "\n".join(rendered))
        self.assertEqual(self.trace.sources, links[:4])
        self.trace.record(entry, "lookup", " ".join(links))
        self.assertEqual(self.trace.sources, links)

    async def test_no_raw_source_or_untrusted_links(self):
        entry = dict(self.entry, source="raw.md / secret.txt / Discord 123456789012345678")
        self.trace.record(entry, "lookup", entry["source"] + " https://user@site.org https://localhost http://127.0.0.1")
        self.trace.record(dict(entry, id="hot"), "hotfix", "https://example.com/untrusted")
        self.assertEqual(evidence_embed(self.trace).description, "本回合沒有可列出的線上連結或文章編號。")

    async def test_long_links_never_split(self):
        links = ["https://example.org/" + str(i) + "x"*1080 for i in range(6)]
        self.trace.record(self.entry, "lookup", " ".join(links))
        pages = evidence_pages(self.trace)
        self.assertGreater(len(pages), 1)
        for page in pages:
            self.assertLessEqual(len(page.description.encode("utf-16-le")), 8192)
        for url in links:
            self.assertEqual(sum(page.description.count(url) for page in pages), 1)

    async def test_no_results_weak_and_versioned(self):
        self.assertIsNone(attach_evidence(self.trace))
        self.trace.missed = True
        self.assertIn("未收錄", self.trace.status)
        self.assertIsNotNone(attach_evidence(self.trace))
        self.trace.record(self.entry, "related", "內容")
        self.assertIn("間接", self.trace.status)
        self.trace.record(dict(self.entry, id="two", supersedes=["one"]), "lookup", "內容")
        self.assertIn("差異", self.trace.status)

    async def test_align_with_reply_prioritizes_lookup_and_drops_unrelated_rag_and_related(self):
        noisy_rag = dict(
            id="noise_leveling",
            name_zh="重啟9999練等貼紙",
            keywords=["9999", "練等", "貼紙"],
            freshness="volatile",
            updated_at="2026-12",
            source="Naver Cafe (11111111)",
            resource_links=["練等貼紙｜https://cafe.naver.com/onimobile/11111111"],
            body="介紹 9999 練等貼紙與覺醒賽季機制。",
        )
        noisy_rel = dict(
            id="noise_xmas_rel",
            name_zh="聖誕次元列車擴充",
            keywords=["次元列車", "聖誕翅膀"],
            freshness="volatile",
            updated_at="2026-12",
            source="Naver Cafe (22222222)",
            resource_links=["聖誕擴充｜https://cafe.naver.com/onimobile/22222222"],
            body="2019 聖誕翅膀與雪花村。",
        )
        real_launch = dict(
            id="hist_tw_launch",
            name_zh="台服開服與營運大事記",
            keywords=["台服開服", "LINE代理", "黑色廚房"],
            freshness="stable",
            updated_at="2026-12-25",
            source="巴哈姆特GNN",
            resource_links=[
                "📰 GNN 開服報導(150793)｜https://gnn.gamer.com.tw/detail.php?sn=150793",
                "📘 台服官方FB｜https://www.facebook.com/example_tw/posts/12345",
            ],
            body="2017-08-08 由 LINE 代理開服，9 月推出黑色廚房。",
        )
        real_close = dict(
            id="hist_tw_close",
            name_zh="台服關服與後續動向",
            keywords=["台服關服", "2018-12-18", "韓服轉移"],
            freshness="stable",
            updated_at="2026-12-25",
            source="Namuwiki",
            resource_links=["📖 Namuwiki 主條目｜https://namu.wiki/w/example_game"],
            body="於 2018-12-18 停服關服，多數玩家進行韓服轉移。",
        )

        self.trace.record(noisy_rag, "lore", f"{noisy_rag['body']}\nhttps://cafe.naver.com/onimobile/11111111", score=6.7)
        self.trace.record(noisy_rel, "related", f"{noisy_rel['body']}\nhttps://cafe.naver.com/onimobile/22222222", score=0.0)
        self.trace.record(
            real_launch,
            "lookup",
            f"{real_launch['body']}\nhttps://gnn.gamer.com.tw/detail.php?sn=150793 https://www.facebook.com/example_tw/posts/12345",
            score=42.0,
        )
        self.trace.record(real_close, "lookup", f"{real_close['body']}\nhttps://namu.wiki/w/example_game", score=40.0)

        reply = (
            "台服於 2017-08-08 由 LINE 代理開服（報導：https://gnn.gamer.com.tw/detail.php?sn=150793），"
            "後續推出黑色廚房，並於 2018-12-18 關服停運，不少玩家選擇韓服轉移。"
        )
        self.trace.align_with_reply(reply, query_text="可以跟我說一下台服的歷史嗎")

        # Raw entries remain intact for offline diagnostics, while active resources drop noise.
        self.assertEqual(len(self.trace.entries), 4)
        self.assertEqual(list(self.trace.active_entries), ["hist_tw_launch", "hist_tw_close"])
        urls = self.trace.sources
        self.assertEqual(urls[0], "https://gnn.gamer.com.tw/detail.php?sn=150793")
        self.assertIn("https://namu.wiki/w/example_game", urls)
        self.assertNotIn("https://cafe.naver.com/onimobile/11111111", urls)
        self.assertNotIn("https://cafe.naver.com/onimobile/22222222", urls)

        # Platform formatting, duplicate icon stripping, cited badge, and volatile footer reflect active entries only.
        pages = evidence_pages(self.trace)
        self.assertEqual(len(pages), 1)
        desc = pages[0].description
        self.assertIn("⭐ 本則回覆引用", desc)
        self.assertIn("巴哈姆特 GNN", desc)
        self.assertIn("GNN 開服報導(150793)", desc)
        self.assertNotIn("📰", desc)
        self.assertNotIn("部分內容可能隨遊戲版本變動", pages[0].footer.text)

    async def test_align_with_reply_drops_unrelated_urls_when_matched_entry_has_no_urls(self):
        matched_no_url = dict(
            id="card_table_only",
            name_zh="冰桶強化卡表",
            keywords=["冰桶", "力量提升", "有力支援", "沙灘派對"],
            updated_at="2026-12",
            source="本地卡表",
            body="- 稀有｜力量提升｜攻擊力提升\n- 稀有｜有力支援｜隊友增傷\n- 傳奇｜沙灘派對｜範圍增傷",
        )
        unrelated_with_urls = dict(
            id="unrelated_rk_videos",
            name_zh="極限刷分影片總集",
            keywords=["刷分影片", "極限打榜", "煙霧戰術"],
            updated_at="2026-12",
            source="YouTube",
            resource_links=[f"刷分影片{i}｜https://www.youtube.com/watch?v=vid0000000{i}" for i in range(5)],
            body="收錄多支極限打榜與煙霧戰術影片。",
        )
        self.trace.record(matched_no_url, "lore", matched_no_url["body"], score=42.0)
        self.trace.record(
            unrelated_with_urls,
            "lore",
            unrelated_with_urls["body"] + " " + " ".join(f"https://www.youtube.com/watch?v=vid0000000{i}" for i in range(5)),
            score=30.0,
        )
        self.trace.align_with_reply("冰桶建議優先點力量提升、有力支援與沙灘派對來強化隊友輸出。")

        self.assertEqual(list(self.trace.active_entries), ["card_table_only"])
        self.assertEqual(self.trace.sources, [])
        self.assertIn("直接", self.trace.status)
        self.assertEqual(evidence_embed(self.trace).description, "本回合沒有可列出的線上連結或文章編號。")

    async def test_align_with_reply_does_not_pull_secondary_entry_for_already_covered_citation(self):
        primary = dict(
            id="farm_99_primary",
            name_zh="重啟99攻略",
            keywords=["99攻略", "3滅1弓", "9999", "刷礦"],
            updated_at="2026-12",
            source="Naver Cafe (17116490)",
            resource_links=[
                "Cafe 99攻略｜https://cafe.naver.com/onimobile/17116490",
                "99實戰｜https://www.youtube.com/watch?v=vidprimary1",
            ],
            body="重啟 99攻略使用 3滅1弓 在普通難度快速刷礦 9999 分。",
        )
        secondary = dict(
            id="rift_metrics_secondary",
            name_zh="裂隙關卡統計表",
            keywords=["無人機", "統計表", "全圖路線"],
            updated_at="2026-12",
            source="Naver Cafe (17116490)",
            resource_links=[
                "Cafe 99攻略｜https://cafe.naver.com/onimobile/17116490",
                "無關路線｜https://cafe.naver.com/onimobile/99998888",
            ],
            body="列出無人機與各關卡統計表資訊。",
        )
        self.trace.record(
            primary,
            "lore",
            f"{primary['body']}\nhttps://cafe.naver.com/onimobile/17116490 https://www.youtube.com/watch?v=vidprimary1",
            score=110.0,
        )
        self.trace.record(
            secondary,
            "lore",
            f"{secondary['body']}\nhttps://cafe.naver.com/onimobile/17116490 https://cafe.naver.com/onimobile/99998888",
            score=12.0,
        )
        self.trace.align_with_reply("99攻略使用 3滅1弓 快速刷礦 9999 分，可參考 Cafe 17116490。")

        self.assertEqual(list(self.trace.active_entries), ["farm_99_primary"])
        self.assertNotIn("https://cafe.naver.com/onimobile/99998888", self.trace.sources)
        self.assertEqual(self.trace.sources[0], "https://cafe.naver.com/onimobile/17116490")

    async def test_align_with_reply_hides_evidence_button_when_speculative_rag_unused(self):
        lore_entry = dict(
            id="unused_lore",
            name_zh="極限衝榜指南",
            keywords=["衝榜指南", "極限跑法"],
            updated_at="2026-12",
            source="YouTube",
            resource_links=["教學｜https://www.youtube.com/watch?v=vidunused01"],
            body="介紹衝榜指南與極限跑法細節。",
        )
        rel_entry = dict(
            id="unused_rel",
            name_zh="相關地圖統計",
            keywords=["地圖統計"],
            updated_at="2026-12",
            source="YouTube",
            resource_links=["統計｜https://www.youtube.com/watch?v=vidunused02"],
            body="統計各關卡時間與怪物數。",
        )
        self.trace.record(lore_entry, "lore", f"{lore_entry['body']}\nhttps://www.youtube.com/watch?v=vidunused01", score=15.0)
        self.trace.record(rel_entry, "related", f"{rel_entry['body']}\nhttps://www.youtube.com/watch?v=vidunused02", score=0.0)

        self.trace.align_with_reply("沒問題！我幫你設定好 17:34 的提醒：「叫妖貓」。")
        self.assertEqual(self.trace.active_entries, {})
        self.assertEqual(len(self.trace.entries), 2)  # Raw entries kept for offline diagnostics
        self.assertIsNone(attach_evidence(self.trace))

        # Active lookup tool call still attaches the button even when reply has 0 overlap.
        lookup_trace = Evidence()
        lookup_trace.record(lore_entry, "lookup", f"{lore_entry['body']}\nhttps://www.youtube.com/watch?v=vidunused01", score=15.0)
        lookup_trace.align_with_reply("沒問題，查完之後發現沒有特別要補充的。")
        self.assertIn("unused_lore", lookup_trace.active_entries)
        self.assertIsNotNone(attach_evidence(lookup_trace))

    async def test_auto_rag_alarm_skips_followup_and_clock_time_and_attribution_credit(self):
        from engines import game_wiki_engine

        game_wiki_engine.load_wiki_entries(force_reload=True)
        entries_by_id = game_wiki_engine._WIKI_CACHE.get("entries_by_id") or {}
        if "gloss_pve_division_room_codes" not in entries_by_id:
            self.skipTest("External ZombieHighWiki pack not mounted")

        # 1. Alarm short sentence with prior Wiki context must NOT pull unrelated Wiki entries
        for q, recent in (
            ("一小時後提醒我叫妖貓", "[極可愛妖貓]: 剛剛在聊殭屍學園 EP2H 41.8萬"),
            ("幫我訂一小時後的鬧鐘叫妖貓", "[極可愛妖貓]: 測試"),
            ("一小時後提醒我叫妖貓", "[極可愛妖貓]: 台服有出H1H跟H3H嗎"),
        ):
            with self.subTest(alarm=q, recent=recent):
                ctx = rag.build_auto_rag_context(q, recent_context_text=recent)
                self.assertEqual(ctx, "")

        # 2. Clock timestamp HH:MM must NOT match Division room code "34"
        clock_res = game_wiki_engine.search_wiki_entries("幫我訂鬧鐘 17:34 叫妖貓")
        self.assertEqual(clock_res["max_specific_score"], 0.0)
        room_res = game_wiki_engine.search_wiki_entries("34")
        self.assertGreater(room_res["max_specific_score"], 0.0)

        # 3. Organizer attribution credit （整理：... 妖貓 ...） must NOT cause false hits
        credit_res = game_wiki_engine.search_wiki_entries("妖貓")
        self.assertEqual(credit_res["max_specific_score"], 0.0)
        self.assertEqual(credit_res["ranked_hits"], [])

        # 4. Genuine short follow-ups STILL retrieve the right Wiki context
        ice_ctx = rag.build_auto_rag_context("那傳奇卡呢？", recent_context_text="冰桶怎麼配")
        self.assertIn("冰桶", ice_ctx)
        ep2_ctx = rag.build_auto_rag_context("有影片嗎？", recent_context_text="EP2H")
        self.assertTrue(ep2_ctx)
        self.assertIn("EP2", ep2_ctx)
