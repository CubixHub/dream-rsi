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
    def test_export_defaults_to_query_pages_to_temp_dir_only(self):
        # a DiscoveryRSI hypothesis is an open question, not this project's own working thesis
        # (2026-10-27 review) -- "query" (schema.md's open-question type, wiki/queries/) is the
        # default page type, not "thesis".
        task, root = _make_task()
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        _seed(task)
        wiki_dir = tempfile.mkdtemp(prefix="discoveryrsi-wiki-")
        self.addCleanup(shutil.rmtree, wiki_dir, ignore_errors=True)
        n = WIKI.export(task, wiki_dir, select_top_n=5)
        self.assertEqual(n, 2)
        queries_dir = os.path.join(wiki_dir, "wiki", "queries")
        files = sorted(os.listdir(queries_dir))
        self.assertEqual(len(files), 2)
        self.assertFalse(os.path.isdir(os.path.join(wiki_dir, "wiki", "thesis")))
        text = open(os.path.join(queries_dir, files[0])).read()
        self.assertIn("type: query", text)
        self.assertNotIn("thesis_status:", text)   # thesis_status is a thesis-only field
        self.assertIn("hypothesis:", text)
        self.assertIn("decision_criteria:", text)
        self.assertIn("alternatives:", text)
        self.assertIn("## Decision criteria", text)

    def test_page_type_thesis_writes_to_wiki_thesis_with_thesis_status(self):
        task, root = _make_task()
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        _seed(task)
        wiki_dir = tempfile.mkdtemp(prefix="discoveryrsi-wiki-")
        self.addCleanup(shutil.rmtree, wiki_dir, ignore_errors=True)
        n = WIKI.export(task, wiki_dir, select_top_n=5, page_type="thesis")
        self.assertEqual(n, 2)
        thesis_dir = os.path.join(wiki_dir, "wiki", "thesis")
        files = sorted(os.listdir(thesis_dir))
        self.assertEqual(len(files), 2)
        text = open(os.path.join(thesis_dir, files[0])).read()
        self.assertIn("type: thesis", text)
        self.assertIn("thesis_status: speculative", text)

    def test_rejects_unknown_page_type(self):
        task, root = _make_task()
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        wiki_dir = tempfile.mkdtemp(prefix="discoveryrsi-wiki-")
        self.addCleanup(shutil.rmtree, wiki_dir, ignore_errors=True)
        with self.assertRaises(ValueError):
            WIKI.export(task, wiki_dir, select_top_n=5, page_type="synthesis")


class TestExportWikiSlugFromTitle(unittest.TestCase):
    """2026-10-27 review, a live export of a real agy DiscoveryRSI run: a long claim that quoted a
    wiki path inline produced a slug built from its first 60 characters, bleeding stop-words and
    the quoted path into the filename (e.g. "on-a-32-chip-tenstorrent-galaxy-mesh-wiki-hardware-
    galaxy-md"). Slugs are now built from <=8 meaningful words with stop-words and path-like
    tokens removed first."""

    def test_path_like_token_and_stopwords_dropped_from_slug(self):
        claim = ("On a 32-chip Tenstorrent Galaxy mesh (wiki/hardware/galaxy.md), does routing "
                 "change throughput?")
        slug = WIKI._slug(claim)
        self.assertNotIn("wiki", slug)
        self.assertNotIn("md", slug.split("-"))
        self.assertNotIn("galaxy-md", slug)
        self.assertNotIn("-on-", f"-{slug}-")   # "on" is a stop-word

    def test_slug_capped_at_eight_meaningful_words(self):
        claim = "Does caching the last several tool results across many agentic sessions reduce cost?"
        slug = WIKI._slug(claim)
        self.assertLessEqual(len(slug.split("-")), 8)

    def test_all_stopword_claim_falls_back_to_raw_words(self):
        # pathological: nothing but stop-words -- must still produce a non-empty slug.
        slug = WIKI._slug("Is it of the and or to")
        self.assertTrue(slug)
        self.assertNotEqual(slug, "hypothesis")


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
        WIKI.export(task, wiki_dir, select_top_n=5, page_type="thesis")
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
        n = WIKI.export(task, wiki_dir, select_top_n=5, page_type="thesis")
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
            WIKI.export(task, wiki_dir, select_top_n=5, page_type="thesis")
        # force=True is the explicit opt-in to overwrite
        n = WIKI.export(task, wiki_dir, select_top_n=5, force=True, page_type="thesis")
        self.assertEqual(n, 1)


# ---------------------------------------------------------------------------------------------
# A trimmed-but-structurally-real fixture of the target wiki's index.md/log.md/working-thesis.md
# (2026-10-26 review: running the REAL wiki-lint on an exported page surfaced two integration
# gaps -- a hardcoded broken [[discovery-rsi]] link, and exported pages never listed in
# wiki/index.md). Headings/order below mirror schema.md's "Index Format" exactly.
_INDEX_WITH_PLACEHOLDER_THESIS = """# Wiki Index

Catalog of every page, grouped by type.

## Overview

- [[overview]] — what this wiki covers

## Thesis

_None yet._

## Synthesis

_None yet._

## Queries

- [[some-query]] — an existing query page
"""

_INDEX_WITHOUT_THESIS_HEADING = """# Wiki Index

## Overview

- [[overview]] — what this wiki covers

## Queries

- [[some-query]] — an existing query page
"""

_LOG_MD = """# Research Log

Append-only, newest at the bottom.

## [2026-10-25] scaffold | Wiki scaffolded

- Initial setup. By claude.
"""


_CAPTURED_URL = "https://docs.tenstorrent.com/tt-metal/latest/ttnn/ttnn/tensor.html"
_SOURCE_PAGE_URL = "https://github.com/tenstorrent/tt-metal"


def _write_wiki_fixture(wiki_dir, index_text=_INDEX_WITH_PLACEHOLDER_THESIS, with_log=True, with_working_thesis=True,
                        with_raw_capture=False, with_source_page=False):
    wiki_root = os.path.join(wiki_dir, "wiki")
    os.makedirs(wiki_root, exist_ok=True)
    with open(os.path.join(wiki_root, "index.md"), "w") as f:
        f.write(index_text)
    if with_log:
        with open(os.path.join(wiki_root, "log.md"), "w") as f:
            f.write(_LOG_MD)
    if with_working_thesis:
        thesis_dir = os.path.join(wiki_root, "thesis")
        os.makedirs(thesis_dir, exist_ok=True)
        with open(os.path.join(thesis_dir, "working-thesis.md"), "w") as f:
            f.write('---\ntype: thesis\nhypothesis: "the evolving hypothesis"\n---\n\n# Working thesis\n')
    queries_dir = os.path.join(wiki_root, "queries")
    os.makedirs(queries_dir, exist_ok=True)
    with open(os.path.join(queries_dir, "some-query.md"), "w") as f:
        f.write('---\ntype: query\n---\n\n# Some query\n')
    if with_raw_capture:
        raw_dir = os.path.join(wiki_dir, "raw", "sources", "docs")
        os.makedirs(raw_dir, exist_ok=True)
        with open(os.path.join(raw_dir, "2026-10-25-ttnn-tensor.md"), "w") as f:
            f.write(f"---\nurl: {_CAPTURED_URL}\ntitle: \"ttnn.Tensor\"\ncaptured: 2026-10-25\n---\n\n"
                    "## ttnn.Tensor\n\nDocuments TILE_LAYOUT requiring 32x32 tiles.\n")
    if with_source_page:
        sources_dir = os.path.join(wiki_root, "sources")
        os.makedirs(sources_dir, exist_ok=True)
        with open(os.path.join(sources_dir, "tenstorrent-2026-tt-metal-repo.md"), "w") as f:
            f.write(f"---\ntype: source\ntitle: \"tt-metal\"\nurl: {_SOURCE_PAGE_URL}\nsource_kind: repo\n---\n\n"
                    "# tt-metal\n")


class TestExportWikiIntegration(unittest.TestCase):
    """2026-10-26 review: real wiki-lint integration gaps -- broken [[discovery-rsi]] link, pages
    not listed in wiki/index.md. Fixed by filtering wikilinks to what actually exists, and by
    idempotently adding exported pages to index.md's ## Thesis section + log.md."""

    def _wiki_dir(self):
        d = tempfile.mkdtemp(prefix="discoveryrsi-wiki-integ-")
        self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        return d

    def test_no_broken_discovery_rsi_link(self):
        task, root = _make_task()
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        _seed(task)
        wiki_dir = self._wiki_dir()
        _write_wiki_fixture(wiki_dir, with_working_thesis=False)
        WIKI.export(task, wiki_dir, select_top_n=5, page_type="thesis")
        thesis_dir = os.path.join(wiki_dir, "wiki", "thesis")
        for fn in os.listdir(thesis_dir):
            text = open(os.path.join(thesis_dir, fn)).read()
            self.assertNotIn("discovery-rsi", text)

    def test_links_to_nonexistent_pages_are_dropped(self):
        task, root = _make_task()
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        store = RecordStore(task)
        store.add_node(HypothesisNode(id="h1", claim="root claim", investigation_plan="p",
                                      decision_criteria={"support": "s", "weaken": "w", "unclear": "u"}))
        store.add_node(HypothesisNode(id="h2", claim="revision of root claim", investigation_plan="p2",
                                      parents=["h1"], operation="evolve",
                                      decision_criteria={"support": "s", "weaken": "w", "unclear": "u"}))
        wiki_dir = self._wiki_dir()
        _write_wiki_fixture(wiki_dir, with_working_thesis=False)
        # export ONLY h2 (top-ranked by credit since it's the only one with any contribution/credit
        # path here -- select_top_n=1 picks whichever ranks first, so just assert on whichever file
        # got written instead of hardcoding which node).
        WIKI.export(task, wiki_dir, select_top_n=1, page_type="thesis")
        thesis_dir = os.path.join(wiki_dir, "wiki", "thesis")
        files = os.listdir(thesis_dir)
        self.assertEqual(len(files), 1)
        text = open(os.path.join(thesis_dir, files[0])).read()
        meta, _ = parse_frontmatter(text)
        # h1 was never created in this run and does not exist on disk -> its slug must not appear
        # as a wikilink anywhere (parents: or related:), even if h2 (which has h1 as a parent) was
        # the one exported alone.
        import discovery_rsi.export_wiki as WIKI_MOD
        h1_slug = WIKI_MOD._slug("root claim")
        self.assertNotIn(f"[[{h1_slug}]]", text)

    def test_links_to_parent_created_in_same_export_batch_are_kept(self):
        task, root = _make_task()
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        store = RecordStore(task)
        store.add_node(HypothesisNode(id="h1", claim="a parent hypothesis", investigation_plan="p",
                                      decision_criteria={"support": "s", "weaken": "w", "unclear": "u"}))
        store.add_node(HypothesisNode(id="h2", claim="a child hypothesis", investigation_plan="p2",
                                      parents=["h1"], operation="evolve",
                                      decision_criteria={"support": "s", "weaken": "w", "unclear": "u"}))
        wiki_dir = self._wiki_dir()
        _write_wiki_fixture(wiki_dir, with_working_thesis=False)
        n = WIKI.export(task, wiki_dir, select_top_n=5, page_type="thesis")   # both get exported in the same run
        self.assertEqual(n, 2)
        import discovery_rsi.export_wiki as WIKI_MOD
        slugs = WIKI_MOD._unique_slugs(store.nodes())
        child_text = open(os.path.join(wiki_dir, "wiki", "thesis", f"{slugs['h2']}.md")).read()
        self.assertIn(f"[[{slugs['h1']}]]", child_text)   # parent exists (created this run) -> kept

    def test_working_thesis_linked_when_present(self):
        task, root = _make_task()
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        _seed(task)
        wiki_dir = self._wiki_dir()
        _write_wiki_fixture(wiki_dir, with_working_thesis=True)
        WIKI.export(task, wiki_dir, select_top_n=1, page_type="thesis")
        thesis_dir = os.path.join(wiki_dir, "wiki", "thesis")
        files = [f for f in os.listdir(thesis_dir) if f != "working-thesis.md"]
        text = open(os.path.join(thesis_dir, files[0])).read()
        self.assertIn("[[working-thesis]]", text)

    def test_index_thesis_section_gets_entries_idempotently_other_sections_untouched(self):
        task, root = _make_task()
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        _seed(task)
        wiki_dir = self._wiki_dir()
        _write_wiki_fixture(wiki_dir)
        WIKI.export(task, wiki_dir, select_top_n=5, page_type="thesis")
        index_text = open(os.path.join(wiki_dir, "wiki", "index.md")).read()
        thesis_section = index_text.split("## Thesis", 1)[1].split("## Synthesis", 1)[0]
        self.assertNotIn("_None yet._", thesis_section, "Thesis placeholder must be replaced, not left")
        synthesis_section = index_text.split("## Synthesis", 1)[1].split("## Queries", 1)[0]
        self.assertIn("_None yet._", synthesis_section)   # a section we never touch stays as-is
        self.assertIn("## Overview", index_text)
        self.assertIn("[[overview]] — what this wiki covers", index_text)   # untouched
        self.assertIn("## Queries", index_text)
        self.assertIn("[[some-query]]", index_text)   # untouched
        bullet_count_first = thesis_section.count("- [[")
        self.assertGreaterEqual(bullet_count_first, 2)   # h1 and h2 from _seed()

        # exporting again must not duplicate entries (idempotent)
        WIKI.export(task, wiki_dir, select_top_n=5, page_type="thesis")
        index_text2 = open(os.path.join(wiki_dir, "wiki", "index.md")).read()
        thesis_section2 = index_text2.split("## Thesis", 1)[1].split("## Synthesis", 1)[0]
        self.assertEqual(thesis_section.count("- [["), thesis_section2.count("- [["))

    def test_index_creates_thesis_heading_in_schema_order_when_missing(self):
        task, root = _make_task()
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        _seed(task)
        wiki_dir = self._wiki_dir()
        _write_wiki_fixture(wiki_dir, index_text=_INDEX_WITHOUT_THESIS_HEADING)
        WIKI.export(task, wiki_dir, select_top_n=5, page_type="thesis")
        index_text = open(os.path.join(wiki_dir, "wiki", "index.md")).read()
        overview_pos = index_text.index("## Overview")
        thesis_pos = index_text.index("## Thesis")
        queries_pos = index_text.index("## Queries")
        self.assertTrue(overview_pos < thesis_pos < queries_pos, "Thesis must land between Overview and Queries")

    def test_log_entry_appended_in_schema_format_idempotent_for_same_count(self):
        task, root = _make_task()
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        _seed(task)
        wiki_dir = self._wiki_dir()
        _write_wiki_fixture(wiki_dir, with_log=True)
        import re as _re
        n = WIKI.export(task, wiki_dir, select_top_n=5, page_type="thesis")
        log_text = open(os.path.join(wiki_dir, "wiki", "log.md")).read()
        pattern = _re.compile(rf"^## \[\d{{4}}-\d{{2}}-\d{{2}}\] research \| DiscoveryRSI export \({n} hypotheses\)$", _re.M)
        self.assertRegex(log_text, pattern)
        self.assertEqual(len(pattern.findall(log_text)), 1)
        WIKI.export(task, wiki_dir, select_top_n=5, page_type="thesis")   # same count again -> no duplicate heading
        log_text2 = open(os.path.join(wiki_dir, "wiki", "log.md")).read()
        self.assertEqual(len(pattern.findall(log_text2)), 1)

    def test_no_log_md_means_no_log_file_created(self):
        task, root = _make_task()
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        _seed(task)
        wiki_dir = self._wiki_dir()
        _write_wiki_fixture(wiki_dir, with_log=False)
        WIKI.export(task, wiki_dir, select_top_n=5, page_type="thesis")
        self.assertFalse(os.path.isfile(os.path.join(wiki_dir, "wiki", "log.md")))


class TestExportWikiEvidenceResolution(unittest.TestCase):
    """2026-10-27 review, live agy run: evidence is free text ("ref: note", or no ref at all),
    but frontmatter sources: only allows a repo-relative raw path, a [[slug]] wikilink, or a URL.
    Each entry is resolved in order: existing wiki-repo path -> raw capture whose url: matches ->
    wiki/sources page whose url: matches -> bare URL kept as-is -> unsourced (not in sources: at
    all, listed under "## Evidence so far" as "- <text> [U]")."""

    def _wiki_dir(self):
        d = tempfile.mkdtemp(prefix="discoveryrsi-wiki-evidence-")
        self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        return d

    def _export_with_evidence(self, evidence, **fixture_kwargs):
        task, root = _make_task()
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        store = RecordStore(task)
        store.add_node(HypothesisNode(id="h1", claim="a claim about ttnn tile layout", investigation_plan="p",
                                      decision_criteria={"support": "s", "weaken": "w", "unclear": "u"},
                                      evidence=evidence))
        wiki_dir = self._wiki_dir()
        _write_wiki_fixture(wiki_dir, with_working_thesis=False, **fixture_kwargs)
        WIKI.export(task, wiki_dir, select_top_n=5, page_type="thesis")
        thesis_dir = os.path.join(wiki_dir, "wiki", "thesis")
        text = open(os.path.join(thesis_dir, os.listdir(thesis_dir)[0])).read()
        meta, body = parse_frontmatter(text)
        return meta, body, text

    def test_bare_host_path_resolves_to_captured_raw_file(self):
        # the exact real-world string from the live run, minus the trailing "…" the model wrote.
        evidence = ["docs.tenstorrent.com/tt-metal/latest/ttnn/ttnn/tensor.html: Documents "
                   "ttnn.TILE_LAYOUT requiring 32x32 tiles"]
        meta, body, text = self._export_with_evidence(evidence, with_raw_capture=True)
        self.assertEqual(meta["sources"], ["raw/sources/docs/2026-10-25-ttnn-tensor.md"])
        self.assertIn("raw/sources/docs/2026-10-25-ttnn-tensor.md", body)
        self.assertIn("Documents ttnn.TILE_LAYOUT requiring 32x32 tiles", body)
        self.assertNotIn("[U]", body)

    def test_non_repo_path_with_no_matching_capture_is_unsourced(self):
        # "tt-metal/models/README.md (...)" is not a path that exists in the WIKI repo (it names a
        # path inside a different, external repo) and matches no raw capture's url: -- unsourced.
        evidence = ["tt-metal/models/README.md (Performance Matrix, Dec 2025): Demonstrates "
                   "measured throughput across SKUs"]
        meta, body, text = self._export_with_evidence(evidence, with_raw_capture=True)
        self.assertEqual(meta.get("sources"), [])
        self.assertIn("Demonstrates measured throughput across SKUs", body)
        self.assertIn("[U]", body)
        self.assertNotIn("tt-metal/models/README.md", meta.get("sources", []))

    def test_internal_role_reference_is_unsourced_never_in_sources(self):
        evidence = ["c000r000-lead assignment brief identifying the tile-layout constraint"]
        meta, body, text = self._export_with_evidence(evidence, with_raw_capture=True)
        self.assertEqual(meta.get("sources"), [])
        self.assertIn("c000r000-lead assignment brief identifying the tile-layout constraint [U]", body)

    def test_url_matching_a_wiki_source_page_becomes_a_wikilink(self):
        evidence = [f"{_SOURCE_PAGE_URL}: the tt-metal repository itself"]
        meta, body, text = self._export_with_evidence(evidence, with_source_page=True)
        self.assertEqual(meta["sources"], ["[[tenstorrent-2026-tt-metal-repo]]"])
        self.assertIn("[[tenstorrent-2026-tt-metal-repo]]", body)

    def test_bare_url_with_no_match_anywhere_is_kept_as_a_url_citation(self):
        evidence = ["https://example.com/some/paper: an unrelated paper nobody has captured yet"]
        meta, body, text = self._export_with_evidence(evidence)
        self.assertEqual(meta["sources"], ["https://example.com/some/paper"])
        self.assertIn("https://example.com/some/paper", body)
        self.assertNotIn("[U]", body)

    def test_raw_capture_takes_priority_over_a_matching_source_page(self):
        # per spec ordering: (2) raw capture match is tried BEFORE (3) a wiki/sources page match.
        evidence = [f"{_CAPTURED_URL}: tile layout docs"]
        meta, body, text = self._export_with_evidence(evidence, with_raw_capture=True, with_source_page=True)
        self.assertEqual(meta["sources"], ["raw/sources/docs/2026-10-25-ttnn-tensor.md"])

    def test_existing_wiki_repo_path_is_kept_as_is(self):
        task, root = _make_task()
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        wiki_dir = self._wiki_dir()
        _write_wiki_fixture(wiki_dir, with_working_thesis=False)
        real_path = os.path.join(wiki_dir, "raw", "sources", "docs", "preexisting.md")
        os.makedirs(os.path.dirname(real_path), exist_ok=True)
        with open(real_path, "w") as f:
            f.write("---\nurl: https://example.com/preexisting\n---\n")
        store = RecordStore(task)
        store.add_node(HypothesisNode(id="h1", claim="a claim", investigation_plan="p",
                                      decision_criteria={"support": "s", "weaken": "w", "unclear": "u"},
                                      evidence=["raw/sources/docs/preexisting.md: directly cited by repo path"]))
        WIKI.export(task, wiki_dir, select_top_n=5, page_type="thesis")
        thesis_dir = os.path.join(wiki_dir, "wiki", "thesis")
        text = open(os.path.join(thesis_dir, os.listdir(thesis_dir)[0])).read()
        meta, _ = parse_frontmatter(text)
        self.assertEqual(meta["sources"], ["raw/sources/docs/preexisting.md"])

    def test_existing_wiki_internal_page_path_becomes_a_wikilink(self):
        # 2026-10-27 review: a live export had written "wiki/concepts/tensix-core.md" literally
        # into sources: -- schema.md only documents a raw/ path, a [[source-slug]] link, or a URL
        # there, so a reference to another WIKI page (as opposed to a raw/ capture) must become a
        # [[wikilink]] instead of a bare path, the same way related:/parents: already do.
        task, root = _make_task()
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        wiki_dir = self._wiki_dir()
        _write_wiki_fixture(wiki_dir, with_working_thesis=False)
        concepts_dir = os.path.join(wiki_dir, "wiki", "concepts")
        os.makedirs(concepts_dir, exist_ok=True)
        with open(os.path.join(concepts_dir, "tensix-core.md"), "w") as f:
            f.write('---\ntype: concept\n---\n\n# Tensix core\n')
        store = RecordStore(task)
        store.add_node(HypothesisNode(id="h1", claim="a claim", investigation_plan="p",
                                      decision_criteria={"support": "s", "weaken": "w", "unclear": "u"},
                                      evidence=["wiki/concepts/tensix-core.md: directly cited wiki page"]))
        WIKI.export(task, wiki_dir, select_top_n=5, page_type="thesis")
        thesis_dir = os.path.join(wiki_dir, "wiki", "thesis")
        text = open(os.path.join(thesis_dir, os.listdir(thesis_dir)[0])).read()
        meta, body = parse_frontmatter(text)
        self.assertEqual(meta["sources"], ["[[tensix-core]]"])
        self.assertNotIn("wiki/concepts/tensix-core.md", text)
        self.assertIn("[[tensix-core]]", body)


if __name__ == "__main__":
    unittest.main()
