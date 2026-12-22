"""Rendering and per-click isolation for ephemeral Wiki citations."""

import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from core.access_control import GuardedView
from core.chat.evidence_view import attach_evidence, evidence_embed, evidence_pages
from engines.game_wiki.evidence import Evidence, Reference
from engines.game_wiki.sources import OnlineSource


def trace_with(*sources):
    return Evidence(entries={"secret_entry": Reference(sources, "2025-08-24", True, (), "lookup")})


def viewer(uid):
    return SimpleNamespace(user=SimpleNamespace(id=uid), response=AsyncMock())


class TestEvidencePages(unittest.IsolatedAsyncioTestCase):
    async def test_announcement_snapshot_and_single_page(self):
        source = OnlineSource(
            url="https://cafe.naver.com/onimobile/14506427", title="魔法高中 Chapter 2",
            platform="Naver Cafe", kind="official_notice", article_id="14506427",
            summary="新增學派、魔法與活動獎勵。", published_at="2023-09-06",
            availability="available", last_checked_at="2026-12-22T14:06:26Z",
        )
        trace = trace_with(source)
        view = attach_evidence(trace)
        trace.entries.clear()
        interaction = viewer(55)
        await view.children[0].callback(interaction)
        kwargs = interaction.response.send_message.await_args.kwargs
        self.assertTrue(kwargs["ephemeral"])
        self.assertNotIn("view", kwargs)
        self.assertFalse(kwargs["allowed_mentions"].everyone)
        page = kwargs["embed"]
        for expected in ("官方公告", f"[{source.title}]({source.url})", source.summary, "Naver Cafe", "2023-09-06",
                         "已確認可讀", "2026-12-22"):
            self.assertIn(expected, page.description)
        self.assertNotIn("secret_entry", page.description)
        self.assertIn("隨遊戲版本變動", page.footer.text)

    async def test_removed_and_unmapped_references_keep_article_number_without_link(self):
        trace = trace_with(
            OnlineSource(url="https://example.com/removed", article_id="123456", availability="removed"),
            OnlineSource(title="關聯資料", article_id="123457", platform="Naver Cafe"),
            OnlineSource(url="https://example.com/login", availability="restricted"),
            OnlineSource(url="https://example.com/retry", availability="temporary"),
        )
        body = evidence_embed(trace).description
        for expected in ("#123456", "原文已移除", "#123457", "連結待確認", "限制存取", "暫時無法確認"):
            self.assertIn(expected, body)
        self.assertNotIn("example.com/removed", body)
        self.assertEqual(body.count("]("), 2)

    async def test_malicious_markdown_and_raw_notes(self):
        trace = trace_with(
            OnlineSource(title="](@everyone) **[", summary="private.csv", url="https://example.org/a(b)/%20"),
            OnlineSource(title="raw.txt", summary="[偽裝](https://bad.example)", url="javascript:alert(1)"),
        )
        body = evidence_embed(trace).description
        self.assertEqual(body.count("]("), 1)
        self.assertIn("](https://example.org/a%28b%29/%20)", body)
        for unsafe in ("@everyone", "private.csv", "raw.txt", "bad.example", "javascript:"):
            self.assertNotIn(unsafe, body)

    async def test_long_links_and_astral_text_paginate_without_splitting(self):
        resources = [OnlineSource(title="🌏"*50, url=f"https://example.com/{i}/" + "a"*1250) for i in range(18)]
        pages = evidence_pages(trace_with(*resources))
        self.assertTrue(all(len(p.description.encode("utf-16-le")) <= 8192 for p in pages))
        self.assertTrue(all("連結尚未驗證" in p.footer.text for p in pages))
        self.assertTrue(all("連結尚未驗證" not in p.description for p in pages))
        rendered = "".join(page.description for page in pages)
        for source in resources:
            self.assertEqual(rendered.count(f"]({source.url})"), 1)

    async def test_each_viewer_gets_independent_navigation_and_permission_checks(self):
        trace = trace_with(*(OnlineSource(url=f"https://example.org/{i}") for i in range(6)))
        button = attach_evidence(trace).children[0]
        first, second = viewer(10), viewer(11)
        await button.callback(first)
        await button.callback(second)
        panel = first.response.send_message.await_args.kwargs["view"]
        other = second.response.send_message.await_args.kwargs["view"]
        self.assertIsNot(panel, other)
        with patch.object(GuardedView, "interaction_check", return_value=True):
            self.assertFalse(await panel.interaction_check(second))
            self.assertTrue(await panel.interaction_check(first))
        with patch.object(GuardedView, "interaction_check", return_value=False):
            self.assertFalse(await panel.interaction_check(first))
        self.assertTrue(panel.previous.disabled)
        await panel.next_page.callback(first)
        self.assertIn("第 2 / 2 頁", first.response.edit_message.await_args.kwargs["embed"].footer.text)
        self.assertTrue(panel.next_page.disabled)
        self.assertTrue(other.previous.disabled)
        self.assertEqual(other.index, 0)
        await panel.previous.callback(first)
        self.assertTrue(panel.previous.disabled)
