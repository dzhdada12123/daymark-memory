"""Lexical retrieval within the current gateway's authorized catalog."""

import unittest

from daymark_memory import Key, Layer, Memory
from daymark_memory.tools import MemoryTools


class LexicalTests(unittest.TestCase):
    def setUp(self):
        self.memory = Memory(":memory:", "owner")
        self.addCleanup(self.memory.close)

    def catalog(self, labels, **kwargs):
        for name, label in labels.items():
            self.memory.remember(
                Key(Layer.FACT, name, "home"), label, source="test", confirmed=True
            )
        return MemoryTools(self.memory, "home", facts=labels, **kwargs)

    def test_question_words_do_not_beat_content(self):
        gateway = self.catalog(
            {"a": "Where did I go on the day of the picnic?", "b": "Repaired bicycles at home"}
        )
        result = gateway.call("memory_search", query="Where did I repair the bicycle?")
        self.assertEqual(result[0]["name"], "b")

    def test_inflection_preserves_exact_form_preference(self):
        gateway = self.catalog(
            {"a": "the artist painted", "b": "the artist paints", "c": "the artist paint"}
        )
        self.assertEqual(gateway._ranked_names("paint"), ["c", "a", "b"])
        self.assertEqual(gateway._ranked_names("painted"), ["a", "b", "c"])

    def test_plural_and_verb_variants(self):
        gateway = self.catalog(
            {
                "a": "Hiking trails",
                "b": "packed boxes",
                "c": "running races",
                "d": "studied languages",
            }
        )
        for q, expected in [("hike", "a"), ("box", "b"), ("run", "c"), ("study", "d")]:
            with self.subTest(query=q):
                self.assertEqual(gateway._ranked_names(q), [expected])

    def test_speaker_not_mention(self):
        gateway = self.catalog({"a": "Nora: Leo won gold.", "b": "Leo: I won gold."})
        self.assertEqual(gateway._ranked_names("Leo gold"), ["b", "a"])
        self.assertEqual(gateway._ranked_names("Nora gold"), ["a", "b"])

    def test_declaration_before_question(self):
        gateway = self.catalog({"a": "10:00 | Mira: The kite?", "b": "10:02 | Mira: The kite."})
        self.assertEqual(gateway._ranked_names("Mira kite"), ["b", "a"])

    def test_catalog_changes_and_external_forget(self):
        gateway = self.catalog({"a": "cedar", "b": "elm"})
        self.assertEqual(gateway._ranked_names("cedar"), ["a"])
        gateway.facts.update(a="elm", b="cedar")
        self.assertEqual(gateway._ranked_names("cedar"), ["b"])
        self.memory.forget(Key(Layer.FACT, "b", "home"))
        self.assertEqual(gateway._ranked_names("cedar"), [])
        self.assertEqual(gateway._ranked_names("elm"), ["a"])

    def test_scopes_and_no_hit(self):
        gateway = self.catalog({"a": "woven linen"})
        self.memory.remember(
            Key(Layer.FACT, "b", "work"), "woven wool", source="test", confirmed=True
        )
        gateway.facts["b"] = "woven wool"
        self.assertEqual(gateway._ranked_names("wool"), [])
        self.assertEqual(gateway._ranked_names("?!"), [])
        self.assertEqual(gateway._ranked_names("woven"), ["a"])
        self.assertEqual(gateway._ranked_names("linen"), ["a"])

    def test_han_or_numeric_terms_are_not_english_inflections(self):
        gateway = self.catalog({"a": "2024 年出差 bike", "b": "2025 年会议 bikes"})
        self.assertEqual(gateway._ranked_names("2025"), ["b"])
        self.assertEqual(gateway._ranked_names("出差 bike"), ["a"])
        self.assertEqual(gateway._ranked_names("会议"), ["b"])

    def test_ties_follow_current_catalog_order(self):
        gateway = self.catalog({"a": "red bag", "b": "red bag"})
        self.assertEqual(gateway._ranked_names("red"), ["a", "b"])
        gateway.facts["a"] = gateway.facts.pop("a")
        self.assertEqual(gateway._ranked_names("red"), ["b", "a"])

    def test_equal_bm25_contributions_in_different_term_order(self):
        gateway = self.catalog(
            {
                "a": "丁 丙 乙",
                "b": "丙 乙 甲",
                "0": "丁 丙 乙 甲",
                "1": "丙",
                "2": "乙 甲",
                "3": "丁 己",
            }
        )
        # The first two labels have equal lengths and the same multiset of term weights.
        self.assertEqual(gateway._ranked_names("甲 乙 丙 丁")[:3], ["0", "a", "b"])

    def test_speaker_weight_is_disabled_for_multiple_people(self):
        gateway = self.catalog({"a": "Eli: Ask Bea.", "b": "Bea: Ask Eli."})
        self.assertEqual(gateway._ranked_names("Bea Eli"), ["a", "b"])

    def test_forget_clears_index_before_a_rewrite(self):
        gateway = self.catalog(
            {"key": "old receipt"}, mutate={"key"}, approve=lambda *_: True, source="test"
        )
        self.assertEqual(gateway._ranked_names("receipts"), ["key"])
        gateway.call("memory_forget", name="key")
        self.assertIsNone(gateway._lexical)
        gateway.call("memory_write", name="key", value="replacement")
        self.assertFalse(gateway._ranked_names("receipts"))

    def test_isolated_field_heading_is_not_a_speaker(self):
        gateway = self.catalog({"a": "Project: invoice", "b": "project invoice project"})
        self.assertEqual(gateway._ranked_names("project invoice"), ["b", "a"])

    def test_function_words_are_not_stemmed_into_names(self):
        gateway = self.catalog({"a": "Doe family", "b": "hiking"})
        self.assertEqual(gateway._ranked_names("does"), [])
