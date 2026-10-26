"""``discoveryrsi export-wiki`` -- write selected hypotheses as LLM Wiki ``thesis`` pages.

Writes plain Markdown files to disk (``<wiki>/wiki/thesis/<slug>.md``) matching a wiki project's
``schema.md`` Hypothesis format (``type: thesis``, frontmatter ``hypothesis`` / ``decision_criteria``
as ``["support: ...", "weaken: ...", "unclear: ..."]`` / ``alternatives`` / ``parents``, body
sections ``## Hypothesis`` / ``## Investigation plan`` / ``## Decision criteria`` /
``## Alternative explanations`` / ``## Evidence so far``). This project's own research wiki
(an internal wiki project) defines exactly this shape and cites DiscoveryRSI's
Definition 1 directly -- see its ``schema.md``.

This module only writes files; it never calls the LLM Wiki app's API (no ``rescan_sources``/
``embed_page``), so a run of ``export-wiki`` never touches a *registered* wiki project, real or
test. The caller (a human, or an orchestrating session) decides when to point the wiki app at the
directory and re-embed. Tests must pass a throwaway temp directory as ``wiki_path``, never a real
wiki project path.
"""
from __future__ import annotations

import os
import re

from dream_rsi.state import now_iso

from .records import RecordStore
from . import credit as C


def _slug(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return s[:60] or "hypothesis"


def _yaml_list(items: list[str]) -> str:
    if not items:
        return "[]"
    quoted = ", ".join('"' + str(i).replace('"', "'") + '"' for i in items)
    return f"[{quoted}]"


def _page(node, parents_slugs: list[str], today: str) -> str:
    dc = node.decision_criteria or {}
    criteria = [f"support: {dc.get('support', '')}", f"weaken: {dc.get('weaken', '')}", f"unclear: {dc.get('unclear', '')}"]
    title = (node.claim[:70] + ("..." if len(node.claim) > 70 else "")) or node.id
    sources = node.evidence or []
    fm = [
        "---",
        "type: thesis",
        f"title: {title}",
        "tags: " + _yaml_list(["discoveryrsi"]),
        "related: " + _yaml_list([]),
        "sources: " + _yaml_list(sources),
        f"created: {today}",
        f"updated: {today}",
        "status: draft",
        "confidence: low",
        "evidence: inferred",
        f"hypothesis: {node.claim}",
        "decision_criteria: " + _yaml_list(criteria),
        "alternatives: " + _yaml_list(node.alternative_explanations or []),
        "parents: " + _yaml_list([f"[[{s}]]" for s in parents_slugs]),
        "thesis_status: speculative",
        "---",
        "",
    ]
    evidence_lines = "\n".join(f"- {e}" for e in sources) or "- (none yet — hypothesis not yet investigated)"
    alt_lines = "\n".join(f"- {a}" for a in (node.alternative_explanations or [])) or "- (none recorded)"
    body = [
        f"# {title}",
        "",
        node.claim,
        "",
        "## Hypothesis",
        "",
        node.claim,
        "",
        "## Investigation plan",
        "",
        node.investigation_plan,
        "",
        "## Decision criteria",
        "",
        f"**Support**: {dc.get('support', '')}",
        "",
        f"**Weaken**: {dc.get('weaken', '')}",
        "",
        f"**Unclear**: {dc.get('unclear', '')}",
        "",
        "## Alternative explanations",
        "",
        alt_lines,
        "",
        "## Evidence so far",
        "",
        evidence_lines,
        "",
        "## Related",
        "",
        "- [[discovery-rsi]]",
        "",
        "## Sources",
        "",
        evidence_lines,
        "",
    ]
    return "\n".join(fm + body)


def export(task, wiki_path: str, select_top_n: int = 10) -> int:
    store = RecordStore(task)
    nodes = store.nodes()
    ledger = C.compute_ledger(store, task["credit"])
    ranked = sorted(nodes.keys(), key=lambda nid: ledger.hypothesis_weights.get(nid, 0.0), reverse=True)
    selected = ranked[:select_top_n]
    today = now_iso()[:10]
    slugs = {nid: _slug(nodes[nid].claim) for nid in nodes}
    thesis_dir = os.path.join(wiki_path, "wiki", "thesis")
    os.makedirs(thesis_dir, exist_ok=True)
    n = 0
    for nid in selected:
        node = nodes[nid]
        parent_slugs = [slugs.get(p, p) for p in node.parents]
        path = os.path.join(thesis_dir, f"{slugs[nid]}.md")
        with open(path, "w", encoding="utf-8") as f:
            f.write(_page(node, parent_slugs, today))
        n += 1
    return n
