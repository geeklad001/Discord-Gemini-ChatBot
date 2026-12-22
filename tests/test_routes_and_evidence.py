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
