"""Optional pack hooks stay scoped to the active pack and to trusted entries."""
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from engines.game_wiki.rag import build_verified_answer
from engines.game_wiki.search import focused_wiki_entry


class VerifiedAnswers(unittest.TestCase):
    def test_absent_hook_defers_without_loading_entries(self):
        with patch("engines.game_wiki.rag.get_active_wiki_hooks", return_value=None):
            self.assertEqual(build_verified_answer("test"), "")

    def test_focus_rejects_untrusted_or_replaced_data(self):
        hooks = SimpleNamespace(focus_entry_id=lambda query, prev, ocr: "one")
        with patch("engines.game_wiki.search.get_active_wiki_hooks", return_value=hooks):
            for row in (dict(id="one", category="community_contrib"), dict(id="one", superseded_by=["two"])):
                self.assertIsNone(focused_wiki_entry("term", entries=[row]))
            row = dict(id="one", category="game_mode")
            self.assertIs(focused_wiki_entry("term", entries=[row]), row)
