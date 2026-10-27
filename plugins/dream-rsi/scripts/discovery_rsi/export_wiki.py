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

import hashlib
import os
import re

from dream_rsi.state import now_iso

from .records import RecordStore
from . import credit as C


def _slug(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return s[:60] or "hypothesis"


def _scalar(text) -> str:
    """Collapse all whitespace (including embedded newlines -- the injection vector: a claim like
    ``"Throughput improves\\nstatus: active"`` would otherwise land as a second, overriding
    frontmatter line) and swap any ``"`` for ``'`` so the value is safe to wrap in double quotes.
    Matches the target wiki's parser (``wikilib.py``'s ``parse_frontmatter``/``_strip_comment``):
    a value starting with a quote is taken up to the next SAME quote char, so no inner ``"`` can
    close it early, and quoted values bypass the `` #`` comment-stripping a bare ``" #42"`` would
    otherwise trigger."""
    return " ".join(str(text).split()).replace('"', "'")


def _q(text) -> str:
    return f'"{_scalar(text)}"'


def _yaml_list(items: list[str]) -> str:
    if not items:
        return "[]"
    return f"[{', '.join(_q(i) for i in items)}]"


def _page(node, parents_slugs: list[str], today: str) -> str:
    dc = node.decision_criteria or {}
    criteria = [f"support: {dc.get('support', '')}", f"weaken: {dc.get('weaken', '')}", f"unclear: {dc.get('unclear', '')}"]
    claim_flat = _scalar(node.claim)
    title = (claim_flat[:70] + ("..." if len(claim_flat) > 70 else "")) or node.id
    sources = node.evidence or []
    fm = [
        "---",
        "type: thesis",
        f"title: {_q(title)}",
        "tags: " + _yaml_list(["discoveryrsi"]),
        "related: " + _yaml_list([]),
        "sources: " + _yaml_list(sources),
        f"created: {today}",
        f"updated: {today}",
        "status: draft",
        "confidence: low",
        "evidence: inferred",
        f"hypothesis: {_q(node.claim)}",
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


def _unique_slugs(nodes: dict) -> dict[str, str]:
    """One slug per node, unique across the WHOLE store (not just the selected subset), so a
    parent's wikilink always resolves to the same filename the parent's own export used, and an
    evolve parent/child pair sharing a 60-char claim prefix never collides. Deterministic
    (sorted by creation order) so repeated exports of an unchanged store keep the same slugs."""
    slugs: dict[str, str] = {}
    used: set[str] = set()
    for nid in sorted(nodes.keys(), key=lambda i: nodes[i].created_at):
        base = _slug(nodes[nid].claim)
        candidate = base
        if candidate in used:
            node_hash = hashlib.sha256(nid.encode()).hexdigest()[:6]
            candidate = f"{base}-{node_hash}"
            suffix = 2
            while candidate in used:
                candidate = f"{base}-{node_hash}-{suffix}"
                suffix += 1
        used.add(candidate)
        slugs[nid] = candidate
    return slugs


def export(task, wiki_path: str, select_top_n: int = 10, force: bool = False) -> int:
    store = RecordStore(task)
    nodes = store.nodes()
    ledger = C.compute_ledger(store, task["credit"])
    ranked = sorted(nodes.keys(), key=lambda nid: ledger.hypothesis_weights.get(nid, 0.0), reverse=True)
    selected = ranked[:select_top_n]
    today = now_iso()[:10]
    slugs = _unique_slugs(nodes)
    thesis_dir = os.path.join(wiki_path, "wiki", "thesis")
    os.makedirs(thesis_dir, exist_ok=True)
    n = 0
    for nid in selected:
        node = nodes[nid]
        parent_slugs = [slugs.get(p, p) for p in node.parents]
        path = os.path.join(thesis_dir, f"{slugs[nid]}.md")
        if os.path.isfile(path) and not force:
            with open(path, "r", encoding="utf-8") as f:
                existing = f.read()
            if _q(node.claim) not in existing:
                raise FileExistsError(
                    f"{path} already holds a different page (same slug, different hypothesis); "
                    f"pass force=True to overwrite")
        with open(path, "w", encoding="utf-8") as f:
            f.write(_page(node, parent_slugs, today))
        n += 1
    return n
