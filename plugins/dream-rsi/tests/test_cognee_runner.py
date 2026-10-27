"""Unit tests for ``cognee_runner.py``'s pure serialization helpers (``serialize_hit``,
``_json_default``) — live-run bug (independent review, 2026-10-26): a real headless run with
memory on found every Cognee recall failing with `TypeError: Object of type UUID is not JSON
serializable`, because the raw cognee chunk payload (which can carry a uuid.UUID `id`/
`document_id`, a datetime, or other non-JSON-native values) was dumped with no `default=` at all.
Tests here import cognee_runner.py directly with the *system* python3 — it imports nothing from
`cognee` at module level (only lazily inside the async search/add-cognify functions), so no real
cognee install is needed to exercise the serializer.
"""
from __future__ import annotations

import datetime
import json
import os
import sys
import unittest
import uuid

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS_DIR = os.path.join(ROOT, "scripts", "dream_rsi")
if SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, SCRIPTS_DIR)

import cognee_runner as CR  # noqa: E402


class TestJsonDefault(unittest.TestCase):
    def test_uuid_becomes_str(self):
        u = uuid.uuid4()
        self.assertEqual(CR._json_default(u), str(u))

    def test_datetime_becomes_str(self):
        d = datetime.datetime(2026, 10, 26, 3, 14, 15)
        self.assertEqual(CR._json_default(d), str(d))

    def test_arbitrary_object_never_raises(self):
        class Weird:
            def __str__(self):
                return "weird-repr"
        self.assertEqual(CR._json_default(Weird()), "weird-repr")


class TestSerializeHit(unittest.TestCase):
    def test_plain_text_hit(self):
        hit = CR.serialize_hit({"text": "a citable passage"}, dataset_name="tenstorrent")
        self.assertEqual(hit["text"], "a citable passage")
        self.assertEqual(hit["dataset"], "tenstorrent")
        self.assertIsNone(hit["score"])
        self.assertIsNone(hit["id"])

    def test_uuid_id_becomes_string_and_is_json_dumpable(self):
        """The exact live-run shape: a chunk payload whose id is a real uuid.UUID instance."""
        item = {"text": "circular buffer reader kernel notes", "id": uuid.uuid4(), "score": 0.87}
        hit = CR.serialize_hit(item, dataset_name="tenstorrent")
        self.assertIsInstance(hit["id"], str)
        self.assertEqual(hit["score"], 0.87)
        json.dumps(hit)   # must not raise — this is literally the bug that broke every real search

    def test_document_id_and_chunk_id_fallbacks(self):
        doc_id = uuid.uuid4()
        hit = CR.serialize_hit({"text": "x", "document_id": doc_id})
        self.assertEqual(hit["id"], str(doc_id))
        chunk_id = uuid.uuid4()
        hit2 = CR.serialize_hit({"text": "x", "chunk_id": chunk_id})
        self.assertEqual(hit2["id"], str(chunk_id))

    def test_missing_text_falls_back_to_safe_rendering_of_whatever_is_present(self):
        # a payload shape with no "text" key at all, but a UUID and a nested dict — must still
        # produce a JSON-dumpable hit, never raise.
        item = {"id": uuid.uuid4(), "metadata": {"source": uuid.uuid4(), "created": datetime.datetime.now()}}
        hit = CR.serialize_hit(item)
        self.assertIsInstance(hit["text"], str)
        json.dumps(hit)

    def test_non_dict_item_becomes_text(self):
        hit = CR.serialize_hit("a bare string result", dataset_name="tenstorrent")
        self.assertEqual(hit["text"], "a bare string result")

    def test_hit_always_json_dumpable_even_with_nested_non_serializable_values(self):
        """Nested dict containing uuid.UUID/datetime at depth — the whole output of serialize_hit
        must be dumpable with a bare json.dumps (no default= needed downstream)."""
        item = {"text": None, "id": uuid.uuid4(),
                "nested": {"a": uuid.uuid4(), "b": datetime.datetime.now(), "c": [uuid.uuid4(), 1, "x"]}}
        hit = CR.serialize_hit(item)
        # serialize_hit's own fallback-text path uses default=_json_default, so even though "nested"
        # isn't itself a top-level field of the returned hit, confirm the whole hit round-trips:
        dumped = json.dumps(hit)
        self.assertIn("text", json.loads(dumped))

    def test_full_search_result_capped_by_max_hit_chars(self):
        item = {"text": "x" * 5000, "id": uuid.uuid4()}
        hit = CR.serialize_hit(item)
        self.assertLessEqual(len(hit["text"]), CR.MAX_HIT_CHARS)


class TestExtractItems(unittest.TestCase):
    """Live-run finding (2026-10-26): the real cognee SearchResult came back as a plain dict, not
    an attribute-bearing object — getattr(a_dict, "search_result", default) silently misses it."""

    def test_dict_shaped_search_result(self):
        """The exact live shape: {"dataset_id", "dataset_name", "search_result": [...]}."""
        chunk = {"text": "a real citable passage", "id": uuid.uuid4()}
        r = {"dataset_id": str(uuid.uuid4()), "dataset_name": "tenstorrent", "search_result": [chunk]}
        items, dataset_name = CR.extract_items(r)
        self.assertEqual(items, [chunk])
        self.assertEqual(dataset_name, "tenstorrent")

    def test_attribute_object_search_result(self):
        class FakeSearchResult:
            def __init__(self):
                self.search_result = [{"text": "x"}]
                self.dataset_name = "tenstorrent"
        items, dataset_name = CR.extract_items(FakeSearchResult())
        self.assertEqual(items, [{"text": "x"}])
        self.assertEqual(dataset_name, "tenstorrent")

    def test_dict_without_search_result_key_falls_back_to_whole_dict_as_one_item(self):
        # an unexpected/legacy shape with no "search_result" key at all: the whole dict becomes
        # the one item, same degrade-gracefully behaviour as before (serialize_hit's own fallback
        # then renders it safely rather than extract_items raising).
        r = {"text": "legacy shape", "dataset_name": "tenstorrent"}
        items, dataset_name = CR.extract_items(r)
        self.assertEqual(items, [r])
        self.assertEqual(dataset_name, "tenstorrent")

    def test_non_list_search_result_wrapped_in_list(self):
        r = {"search_result": {"text": "single dict, not a list"}, "dataset_name": "ws"}
        items, dataset_name = CR.extract_items(r)
        self.assertEqual(items, [{"text": "single dict, not a list"}])


if __name__ == "__main__":
    unittest.main()
