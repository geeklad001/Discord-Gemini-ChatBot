"""Verify offline metadata matching, pack boundaries and per-turn snapshots."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from engines.game_wiki.evidence import Evidence
from engines.game_wiki.rag import _format_entry_for_rag


class SourceCatalogTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "source_catalog.json"
        self.enterContext(patch.dict(os.environ, GAME_WIKI_DIR=tmp.name))
        self.entry = dict(id="one", name_zh="魔法高中", source="Naver Cafe (14506427)", body="資料")
        self.short = "https://cafe.naver.com/onimobile/14506427"
        self.long = "https://cafe.naver.com/f-e/cafes/27131930/articles/14506427?menuid=1"
        self.row = dict(platform="naver_cafe", type="official_notice", title_zh="第二章",
                        article_id="14506427", url=self.short, published_at="2023-09-06",
                        summary_zh="學派與獎勵", availability="restricted", last_checked_at="2026-12-22")

    def save(self, **kwargs):
        self.path.write_text(json.dumps({"naver_onimobile_14506427": {**self.row, **kwargs}}), encoding="utf-8")

    def record(self, *urls):
        trace = Evidence()
        trace.record(self.entry, "lore", " ".join([self.entry["source"], *urls]))
        return trace

    def test_catalog_supplements_id_and_deduplicates_two_naver_routes(self):
        self.save()
        for trace in [self.record(), self.record(self.long, self.short)]:
            self.assertEqual(len(trace.resources), 1)
            ref = trace.resources[0]
            self.assertIn(ref.url, (self.short, self.long))
            self.assertEqual((ref.kind, ref.title, ref.published_at, ref.summary, ref.availability),
                             ("official_notice", "第二章", "2023-09-06", "學派與獎勵", "restricted"))

    def test_no_fabricated_cafe_or_cross_pack_links(self):
        for url in ("https://cafe.naver.com/other/14506427", "https://cafe.naver.com/onimobile/14506428",
                    "https://cafe.naver.com.invalid/onimobile/14506427", "https://[", "file:///sample"):
            self.save(url=url)
            self.assertEqual(self.record().resources[0].url, "")
        self.save()
        first = self.record()
        with patch.dict(os.environ, GAME_WIKI_DIR=str(self.path.parent / "empty")):
            self.assertFalse(self.record().resources[0].url)
        self.assertEqual(first.sources, [self.short])

    def test_reload_only_changes_new_turns_and_invalid_catalog_is_optional(self):
        self.save()
        first = self.record()
        self.save(title_zh="改版後的公告", availability="removed")
        self.assertEqual(self.record().resources[0].availability, "removed")
        self.assertEqual(first.resources[0].title, "第二章")
        self.path.write_text("{", encoding="utf-8")
        self.assertEqual(self.record().sources, ["Naver Cafe #14506427"])

    def test_label_fallback_and_budget(self):
        self.save()
        entry = dict(self.entry, source="", resource_links=[
            "實戰示範｜https://youtu.be/abcd", "未送出｜" + self.short])
        body = _format_entry_for_rag(entry, max_links=1)
        trace = Evidence()
        trace.record(entry, "lore", body)
        self.assertEqual([(s.title, s.platform, s.kind) for s in trace.resources],
                         [("實戰示範", "YouTube", "video")])

    def test_hidden_metadata_never_becomes_a_caption(self):
        self.save(title_zh="folder/raw.md", summary_zh="raw.txt", title_original="第二章公告")
        ref = self.record().resources[0]
        self.assertEqual(ref.title, "第二章公告")
        self.assertEqual(ref.summary, "")
