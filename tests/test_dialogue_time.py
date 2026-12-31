"""Conservative evidence selection for timestamped short utterances."""

import unittest

from daymark_memory import Key, Layer, Memory
from daymark_memory.tools import MemoryTools


class TimeCues(unittest.TestCase):
    def setUp(self):
        self.db = Memory(":memory:", "local")
        self.addCleanup(self.db.close)
        self.labels = {}
        self.docs = [
            "Alex: I enjoy cycling to work.",
            "Alex: The cycling commute goes past the station.",
            "Robin: There are more people using the new cycling route every week!",
            "Alex: I spend 25 minutes cycling.",
        ]
        self.q = "How long does Alex spend cycling?"

    def ranks(self, *, enabled=True, query=None, counter=None):
        for i, d in enumerate(self.docs):
            k = str(i)
            self.labels[k] = f"2026-01-01 | {d}"
            self.db.remember(Key(Layer.FACT, k, "ride"), self.labels[k], source=k, confirmed=True)
        gw = MemoryTools(self.db, "ride", facts=self.labels)
        gw._candidates = lambda query, labels: list(labels)
        hits = gw.search_conversations(query or self.q, time_cues=enabled, count_tokens=counter)
        return [h["name"] for h in hits]

    def test_explicit_question_and_duration(self):
        self.assertEqual(self.ranks(), ["0", "1", "3"])

    def test_location_and_duration_are_different(self):
        self.assertEqual(self.ranks(query="Where does Alex go cycling?"), ["0", "1", "2"])

    def test_wrong_event_or_speaker(self):
        for text in (
            "Alex: 25 minutes swimming.",
            "Robin: 25 minutes cycling.",
            "Alex: 25 minutes cycling?",
            "Alex: I like cycling.",
        ):
            self.docs[-1] = text
            self.assertEqual(self.ranks(), ["0", "1", "2"])

    def test_cost_limit_and_explicit_opt_in(self):
        self.assertEqual(self.ranks(counter=lambda s: len(s) + 200 * ("25" in s)), ["0", "1", "2"])
        self.assertEqual(self.ranks(enabled=False), ["0", "1", "2"])
        self.docs[-1] += " Additional details." * 9
        self.assertEqual(self.ranks(), ["0", "1", "2"])

    def test_existing_duration_is_enough(self):
        self.docs[0] += " It takes half an hour."
        self.assertEqual(self.ranks(), ["0", "1", "2"])

    def test_event_date_requires_more_than_an_ordinal(self):
        self.docs[0] = "Alex: Finished my third cycling challenge!"
        self.docs[-1] = "Alex: Adopted my third dog on Friday."
        q = "When did Alex do the third cycling challenge?"
        self.assertEqual(self.ranks(query=q), ["0", "1", "2"])
        self.docs[-1] = "Alex: The cycling challenge was on Friday."
        self.assertEqual(self.ranks(query=q), ["0", "1", "3"])

    def test_real_ranking_with_no_shared_speaker(self):
        facts = {}
        for i, body in enumerate(self.docs + ["Robin: I cycle for 25 minutes."]):
            k = str(i)
            facts[k] = f"2026-01-01 | {body}"
            self.db.remember(Key(Layer.FACT, k, "ride"), facts[k], source=k, confirmed=True)
        gw = MemoryTools(self.db, "ride", facts=facts)
        q = "When was the cycling commute?"
        original = gw.search_conversations(q)
        self.assertEqual(original, gw.search_conversations(q, time_cues=True))
        with self.assertRaises(ValueError):
            gw.search_conversations(q, time_cues="false")
        with self.assertRaises(ValueError):
            gw.call("memory_search", query=q, time_cues=True)

    def test_time_cue_in_fifth_place_and_multiline_fallback(self):
        self.docs.insert(3, "Alex: There is a shorter bike path.")
        self.assertEqual(self.ranks(), ["0", "1", "4"])
        self.docs[-1] += "\nmy note"
        self.assertEqual(self.ranks(), ["0", "1", "2"])

    def test_units_and_generic_verbs_do_not_identify_an_activity(self):
        self.docs[0] = "Alex: I spend minutes cycling to my office."
        self.docs[-1] = "Alex: I spend 25 minutes swimming."
        self.assertEqual(
            self.ranks(query="How many minutes does Alex spend cycling?"), ["0", "1", "2"]
        )

    def test_preserve_existing_calendar_dates(self):
        q = "When did Alex finish the cycling challenge?"
        self.docs[0] = "Alex: Finished my cycling challenge."
        self.docs[-1] = "Alex: Cycling challenge? Last year."
        for date in ("June 4", "4th June", "Jun. 4th", "4 June", "05/04", "May 3"):
            self.docs[2] = f"Alex: I finished the cycling challenge on {date}."
            self.assertEqual(self.ranks(query=q), ["0", "1", "2"])
