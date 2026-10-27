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


# ---------------------------------------------------------------------------------------------
# Copied (not imported -- the TensTorrent wiki is a separate project, not a dependency) from its
# scripts/wikilib.py (as of 2026-10-26) for an exact-fidelity regression test of the frontmatter
# this module's export() writes. _unquote/_strip_comment/_inline_list/parse_frontmatter are
# unmodified; this is the actual "minimal YAML subset" parser the target wiki lints pages with,
# including its duplicate-frontmatter-key rejection added in response to this same review.
def _unquote(s: str) -> str:
    s = s.strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in "\"'":
        return s[1:-1]
    return s


def _strip_comment(val: str) -> str:
    if val[:1] in "\"'":
        q = val[0]
        end = val.find(q, 1)
        return val[: end + 1] if end != -1 else val
    if val.startswith("["):
        end = val.rfind("]")
        return val[: end + 1] if end != -1 else val
    return val.split(" #", 1)[0].rstrip()


def _inline_list(val: str) -> list[str]:
    inner = val.strip()[1:-1]
    items, buf, quote = [], "", None
    for ch in inner:
        if quote:
            buf += ch
            if ch == quote:
                quote = None
        elif ch in "\"'":
            quote = ch
            buf += ch
        elif ch == ",":
            items.append(buf)
            buf = ""
        else:
            buf += ch
    if buf.strip():
        items.append(buf)
    return [_unquote(i) for i in items if i.strip()]


def parse_frontmatter(text: str):
    """Minimal YAML subset: `key: scalar`, `key: [inline, list]`, block `- item` lists."""
    if not text.startswith("---\n"):
        return None, text
    end = text.find("\n---", 3)
    if end == -1:
        raise ValueError("frontmatter not closed with ---")
    block, body = text[4:end], text[end + 4:].lstrip("\n")
    data: dict = {}
    key = None
    for raw in block.splitlines():
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        stripped = raw.strip()
        if stripped.startswith("- ") and key is not None:
            if not isinstance(data.get(key), list):
                data[key] = []
            data[key].append(_unquote(stripped[2:]))
            continue
        if raw[:1] in " \t" or ":" not in raw:
            raise ValueError(f"unparsable frontmatter line: {raw!r}")
        key, _, val = raw.partition(":")
        key, val = key.strip(), _strip_comment(val.strip())
        if key in data:
            raise ValueError(f"duplicate frontmatter key {key!r} (an unescaped multi-line value?)")
        data[key] = _inline_list(val) if val.startswith("[") else _unquote(val)
    return data, body
# ---------------------------------------------------------------------------------------------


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


class TestExportWikiAdversarialFrontmatter(unittest.TestCase):
    """Blocker 1 (2026-10-26 review): a hypothesis's free-text fields must never be able to inject
    a second frontmatter key, break out via an unescaped quote, or get silently truncated by the
    target parser's ` #`-comment stripping. Parsed with the wiki's own parser (copied above)."""

    def _export_one(self, claim, investigation_plan="p", alt="alt", source="raw/sources/x.md"):
        task, root = _make_task()
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        store = RecordStore(task)
        store.add_node(HypothesisNode(id="h1", claim=claim, investigation_plan=investigation_plan,
                                      decision_criteria={"support": "s", "weaken": "w", "unclear": "u"},
                                      alternative_explanations=[alt], evidence=[source]))
        wiki_dir = tempfile.mkdtemp(prefix="discoveryrsi-wiki-adv-")
        self.addCleanup(shutil.rmtree, wiki_dir, ignore_errors=True)
        WIKI.export(task, wiki_dir, select_top_n=5)
        thesis_dir = os.path.join(wiki_dir, "wiki", "thesis")
        path = os.path.join(thesis_dir, os.listdir(thesis_dir)[0])
        with open(path, "r", encoding="utf-8") as f:
            text = f.read()
        meta, body = parse_frontmatter(text)
        return claim, meta, body, text

    def _assert_well_formed(self, claim, meta, body):
        self.assertIsNotNone(meta)
        self.assertEqual(meta["status"], "draft")
        self.assertEqual(meta["hypothesis"], " ".join(claim.split()).replace('"', "'"))
        for section in ("## Hypothesis", "## Investigation plan", "## Decision criteria",
                        "## Alternative explanations", "## Evidence so far"):
            self.assertIn(section, body)
        order = [body.index(s) for s in ("## Hypothesis", "## Investigation plan", "## Decision criteria",
                                         "## Alternative explanations", "## Evidence so far")]
        self.assertEqual(order, sorted(order))

    def test_embedded_newline_and_fake_status_key(self):
        # parse_frontmatter() itself would raise "duplicate frontmatter key" if the embedded
        # "status: active" had injected a second frontmatter line; _export_one() parses the
        # frontmatter already, so reaching this point (plus status == draft below, not "active")
        # is the proof. The claim's raw text still appears verbatim in the Markdown *body* below
        # the frontmatter -- that's just prose, not YAML, and is expected.
        claim, meta, body, text = self._export_one("Throughput improves under load\nstatus: active")
        self._assert_well_formed(claim, meta, body)
        frontmatter_block = text.split("\n---", 1)[0]
        self.assertEqual(frontmatter_block.count("\nstatus:"), 1)

    def test_hash_comment_lookalike_not_truncated(self):
        claim, meta, body, text = self._export_one('Reduces errors by 10% (see issue #42 for context)')
        self._assert_well_formed(claim, meta, body)
        self.assertIn("#42", meta["hypothesis"])

    def test_embedded_double_quotes(self):
        claim, meta, body, text = self._export_one('The paper calls this "catastrophic forgetting"')
        self._assert_well_formed(claim, meta, body)
        self.assertIn("catastrophic forgetting", meta["hypothesis"])

    def test_embedded_key_colon_value_text(self):
        claim, meta, body, text = self._export_one("Model config: batch_size: 32, lr: 0.001 improves convergence")
        self._assert_well_formed(claim, meta, body)
        self.assertEqual(len([ln for ln in text.splitlines() if ln.startswith("hypothesis:")]), 1)

    def test_very_long_claim(self):
        claim, meta, body, text = self._export_one("x" * 5000)
        self._assert_well_formed(claim, meta, body)

    def test_combined_adversarial_claim_across_all_scalar_fields(self):
        claim = 'Does "X" help\nstatus: active with a # comment and key: value text?'
        claim, meta, body, text = self._export_one(
            claim, investigation_plan='Plan with "quotes"\nstatus: active and a # comment',
            alt='Alt "quoted"\nstatus: active', source='raw/x.md\nstatus: active')
        self._assert_well_formed(claim, meta, body)
        # exactly the frontmatter keys this page declares -- a successful injection would add a
        # stray repeated key and parse_frontmatter would have already raised above.
        self.assertEqual(set(meta.keys()), {"type", "title", "tags", "related", "sources", "created",
                                            "updated", "status", "confidence", "evidence", "hypothesis",
                                            "decision_criteria", "alternatives", "parents", "thesis_status"})


class TestExportWikiSlugUniqueness(unittest.TestCase):
    """Should-fix 5 (2026-10-26 review): an evolve parent/child pair whose claims share a 60-char
    prefix must not collide into the same filename and silently overwrite one another."""

    def test_parent_and_child_sharing_claim_prefix_get_distinct_files(self):
        task, root = _make_task()
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        store = RecordStore(task)
        shared_prefix = "Does caching the last N tool results reduce repeated exploration failures"
        store.add_node(HypothesisNode(id="h1", claim=shared_prefix + " in a short agentic session?",
                                      investigation_plan="p1",
                                      decision_criteria={"support": "s", "weaken": "w", "unclear": "u"}))
        store.add_node(HypothesisNode(id="h2", claim=shared_prefix + " across a long agentic session?",
                                      investigation_plan="p2", parents=["h1"], operation="evolve",
                                      decision_criteria={"support": "s", "weaken": "w", "unclear": "u"}))
        wiki_dir = tempfile.mkdtemp(prefix="discoveryrsi-wiki-slug-")
        self.addCleanup(shutil.rmtree, wiki_dir, ignore_errors=True)
        n = WIKI.export(task, wiki_dir, select_top_n=5)
        self.assertEqual(n, 2)
        thesis_dir = os.path.join(wiki_dir, "wiki", "thesis")
        files = sorted(os.listdir(thesis_dir))
        self.assertEqual(len(files), 2)
        texts = [open(os.path.join(thesis_dir, f)).read() for f in files]
        hyps = [parse_frontmatter(t)[0]["hypothesis"] for t in texts]
        self.assertEqual(len(set(hyps)), 2)   # each file holds its own, distinct hypothesis

    def test_export_refuses_to_clobber_a_different_page_at_the_same_slug(self):
        task, root = _make_task()
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        wiki_dir = tempfile.mkdtemp(prefix="discoveryrsi-wiki-clobber-")
        self.addCleanup(shutil.rmtree, wiki_dir, ignore_errors=True)
        thesis_dir = os.path.join(wiki_dir, "wiki", "thesis")
        os.makedirs(thesis_dir, exist_ok=True)
        # pre-seed a colliding filename with unrelated content (simulating a different run's page)
        from discovery_rsi.export_wiki import _slug
        slug = _slug("Does X help Y?")
        with open(os.path.join(thesis_dir, f"{slug}.md"), "w") as f:
            f.write("---\ntype: thesis\nhypothesis: \"a completely different, unrelated hypothesis\"\n---\n")
        store = RecordStore(task)
        store.add_node(HypothesisNode(id="h1", claim="Does X help Y?", investigation_plan="p",
                                      decision_criteria={"support": "s", "weaken": "w", "unclear": "u"}))
        with self.assertRaises(FileExistsError):
            WIKI.export(task, wiki_dir, select_top_n=5)
        # force=True is the explicit opt-in to overwrite
        n = WIKI.export(task, wiki_dir, select_top_n=5, force=True)
        self.assertEqual(n, 1)


if __name__ == "__main__":
    unittest.main()
