"""export-sft and export-wiki (docs/DISCOVERY-RSI.md). Writes only to temp directories -- never a
real wiki or Honcho/Cognee endpoint."""
import json
import os
import shutil
import tempfile
import unittest

from discovery_rsi import export_sft as SFT
from discovery_rsi import export_wiki as WIKI
from discovery_rsi.config import Task
from discovery_rsi.records import RecordStore, HypothesisNode, Contribution, Assessment


def _make_task():
    root = tempfile.mkdtemp(prefix="discoveryrsi-export-")
    run_dir = os.path.join(root, ".discovery-rsi")
    os.makedirs(run_dir)
    with open(os.path.join(run_dir, "question.md"), "w") as f:
        f.write("q\n")
    with open(os.path.join(run_dir, "task.json"), "w") as f:
        json.dump({"name": "t", "agent": {"worker": "mock"}}, f)
    return Task.load(run_dir), root


def _seed(task):
    store = RecordStore(task)
    n1 = HypothesisNode(id="h1", claim="Does X help Y?", investigation_plan="Measure Y under X vs control.",
                        decision_criteria={"support": "Y improves", "weaken": "Y unchanged", "unclear": "noisy"},
                        alternative_explanations=["confound Z"], evidence=["raw/sources/x.md"])
    n2 = HypothesisNode(id="h2", claim="weaker alt", investigation_plan="p2",
                        decision_criteria={"support": "s", "weaken": "w", "unclear": "u"})
    store.add_node(n1)
    store.add_node(n2)
    store.add_contribution(Contribution(id="c1", node_id="h1", history_id="hist-gen",
                                        role="generation", contribution_type="proposal",
                                        prompt_file="/tmp/p.md", output_file="/tmp/o.json"))
    store.add_assessment(Assessment(id="a1", kind="pairwise_critique", history_id="crit1",
                                    subject_a="h1", subject_b="h2", outcome="a"))
    return store


class TestExportSft(unittest.TestCase):
    def test_export_writes_jsonl_with_credit_and_pointers(self):
        task, root = _make_task()
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        _seed(task)
        out = os.path.join(root, "out.jsonl")
        n = SFT.export(task, out)
        self.assertGreater(n, 0)
        with open(out) as f:
            rows = [json.loads(l) for l in f]
        self.assertTrue(any(r["node_id"] == "h1" for r in rows))
        row = next(r for r in rows if r["node_id"] == "h1")
        self.assertGreater(row["credit_b_ih"], 0)
        self.assertEqual(row["output_file"], "/tmp/o.json")
        self.assertTrue(row["supervised_spans"])


class TestExportWiki(unittest.TestCase):
    def test_export_writes_thesis_pages_to_temp_dir_only(self):
        task, root = _make_task()
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        _seed(task)
        wiki_dir = tempfile.mkdtemp(prefix="discoveryrsi-wiki-")
        self.addCleanup(shutil.rmtree, wiki_dir, ignore_errors=True)
        n = WIKI.export(task, wiki_dir, select_top_n=5)
        self.assertEqual(n, 2)
        thesis_dir = os.path.join(wiki_dir, "wiki", "thesis")
        files = sorted(os.listdir(thesis_dir))
        self.assertEqual(len(files), 2)
        text = open(os.path.join(thesis_dir, files[0])).read()
        self.assertIn("type: thesis", text)
        self.assertIn("hypothesis:", text)
        self.assertIn("decision_criteria:", text)
        self.assertIn("alternatives:", text)
        self.assertIn("## Decision criteria", text)


if __name__ == "__main__":
    unittest.main()
