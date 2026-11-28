"""``discoveryrsi export-wiki`` -- write selected hypotheses as LLM Wiki ``query`` or ``thesis`` pages.

Writes plain Markdown files to disk (``<wiki>/wiki/queries/<slug>.md`` by default, or
``<wiki>/wiki/thesis/<slug>.md`` with ``page_type="thesis"``) matching a wiki project's
``schema.md`` Hypothesis format (``type: query`` or ``type: thesis``, frontmatter ``hypothesis`` /
``decision_criteria`` as ``["support: ...", "weaken: ...", "unclear: ..."]`` / ``alternatives`` /
``parents``, body sections ``## Hypothesis`` / ``## Investigation plan`` / ``## Decision criteria``
/ ``## Alternative explanations`` / ``## Evidence so far``). A DiscoveryRSI hypothesis is an open
research question, not this project's own working thesis, so ``query`` -- schema.md's "what is
known, what is missing, what would resolve it" -- is the default page type; ``--page-type thesis``
is available for when the caller specifically wants it filed as a working hypothesis instead
(2026-10-27 review: a batch export had been hardcoded to ``type: thesis`` under ``wiki/thesis/``
for every hypothesis regardless of status). This project's own research wiki
(an internal wiki project) defines exactly this shape and cites DiscoveryRSI's
Definition 1 directly -- see its ``schema.md``.

This module only writes files; it never calls the LLM Wiki app's API (no ``rescan_sources``/
``embed_page``), so a run of ``export-wiki`` never touches a *registered* wiki project, real or
test. The caller (a human, or an orchestrating session) decides when to point the wiki app at the
directory and re-embed. Tests must pass a throwaway temp directory as ``wiki_path``, never a real
wiki project path.

Integration with the target wiki's own lint (2026-10-26 review, verified by running the wiki's
real ``scripts/wiki-lint.py`` against an exported page): a wikilink is only ever emitted (in
``related:``/``parents:`` frontmatter and the body ``## Related`` section) to a slug that already
exists somewhere under ``<wiki>/wiki/`` or that this same export call is also creating
(``_existing_wiki_slugs``) -- never a page that doesn't exist, which the lint flags as a broken
link. Every exported page is also idempotently added to ``wiki/index.md``'s ``## Thesis`` section
(``_update_index``, created in schema.md's catalog order if the heading is missing, never
touching any other section or duplicating an entry) -- the lint separately flags any typed page
not listed there. ``_append_log_entry`` appends one ``## [date] research | ...`` entry to
``wiki/log.md`` if that file exists, matching schema.md's log-heading format.

Evidence resolution (2026-10-27 review, a live agy DiscoveryRSI run): a hypothesis's free-text
``evidence`` entries only ever land in frontmatter ``sources:`` (and the body ``## Sources``
section) once resolved to something the schema actually allows there -- an existing wiki-repo
path, a captured raw file or wiki/sources page whose own ``url:`` matches, or a bare URL; anything
else (free text, an internal role/history reference) is listed only under ``## Evidence so far``
as unsourced (``"- <text> [U]"``), never fabricated into a ``sources:`` entry that would fail the
target wiki's "source path does not exist" lint check. See ``_resolve_evidence``. A resolved path
that falls under ``<wiki>/wiki/`` (i.e. the evidence cites another *wiki page*, not a ``raw/``
capture) is written as a ``[[slug]]`` wikilink rather than the bare path -- schema.md's ``sources:``
only documents three shapes (a ``raw/`` path, a ``[[source-slug]]`` link, or a URL), and a wiki page
is cross-referenced the same way ``related:``/``parents:`` already are (2026-10-27 review, a batch
export had written ``wiki/concepts/tensix-core.md`` literally into ``sources:``).
"""
from __future__ import annotations

import hashlib
import os
import re

from dream_rsi.state import now_iso

from .records import RecordStore
from . import credit as C


# Slugs are built from a short title -- up to this many *meaningful* words of the claim, not its
# first 60 characters (2026-10-27 review: a long claim that happened to quote a wiki path inline,
# e.g. "...on a 32-chip Tenstorrent Galaxy mesh (wiki/hardware/galaxy.md)...", produced a slug
# like "on-a-32-chip-tenstorrent-galaxy-mesh-wiki-hardware-galaxy-md" -- stop-words and the quoted
# path both bled into the filename). Path-like tokens (anything containing "/" or ending in a
# common file extension) are stripped first, then common English stop-words, before taking the
# first _TITLE_MAX_WORDS of what remains.
_TITLE_MAX_WORDS = 8
_STOPWORDS = frozenset({
    "a", "an", "and", "are", "as", "at", "be", "by", "can", "do", "does", "for", "from", "has",
    "have", "if", "in", "into", "is", "it", "its", "of", "on", "or", "our", "that", "the", "their",
    "this", "to", "under", "use", "using", "via", "we", "were", "what", "when", "where", "which",
    "who", "will", "with", "would", "you", "us", "than", "about", "each", "such", "any", "all",
})
_PATH_TOKEN_RE = re.compile(r"\S*/\S*|\S+\.(?:md|py|json|ya?ml|txt|pdf|csv)\b", re.I)
_WORD_RE = re.compile(r"[a-z0-9]+")


def _title_words(text: str, max_words: int = _TITLE_MAX_WORDS) -> list[str]:
    """Up to ``max_words`` meaningful words for a slug: path-like tokens and stop-words are
    dropped first; falls back to the first ``max_words`` raw words if that leaves nothing (e.g.
    an all-stopword claim), so a slug can still be built."""
    no_paths = _PATH_TOKEN_RE.sub(" ", text)
    raw_words = _WORD_RE.findall(no_paths.lower())
    meaningful = [w for w in raw_words if w not in _STOPWORDS]
    return (meaningful or raw_words)[:max_words]


def _slug(text: str) -> str:
    s = "-".join(_title_words(text)).strip("-")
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


# ---------------------------------------------------------------------------------------------
# Evidence resolution (2026-10-27 review, live export of a real agy DiscoveryRSI run): a
# hypothesis's `evidence` entries are free text written by the Generation/Evolution roles
# ("docs.tenstorrent.com/.../tensor.html: ...", "tt-metal/models/README.md (...): ...",
# "c000r000-lead assignment brief ..."), but the target wiki's schema allows ONLY a repo-relative
# raw/ path, a [[source-slug]] wikilink, or a URL in frontmatter `sources:`. Writing free text (or
# a path that doesn't exist in the wiki repo) there fails the real wiki-lint's "source path does
# not exist" check. Each entry is resolved, in order, to the first of:
#   1. an existing path under the wiki repo (kept as-is);
#   2. a URL (or a bare host/path like "docs.tenstorrent.com/..." -- "https://" is prepended)
#      that matches a captured raw file's `url:` header under <wiki>/raw/sources/** (best: cites
#      the raw capture, not the live URL);
#   3. failing that, a URL that matches a wiki/sources/<slug>.md page's frontmatter `url:` ->
#      `[[slug]]`;
#   4. failing that, a bare URL/host is kept as a URL citation; anything else (free text, an
#      internal role/history reference like "c000r000-lead...") is NOT a citable source at all --
#      it is listed only under "## Evidence so far" as unsourced ("- <text> [U]"), never in
#      frontmatter `sources:` and never in the body "## Sources" section.
_URL_RE = re.compile(r"^https?://", re.I)
_BARE_HOST_RE = re.compile(r"^[a-z0-9][a-z0-9.-]*\.[a-z]{2,}(?:/\S*)?$", re.I)
_HEADER_URL_RE = re.compile(r"^url:\s*(\S+)\s*$", re.M)


def _split_evidence(entry: str) -> tuple[str | None, str]:
    """``"ref: note"`` -> ``(ref, note)``; no ``": "`` separator -> ``(None, entry)`` (free text,
    unsourced). Splits on the FIRST ``": "`` -- a URL's ``"://"`` has no space after the colon, so
    it is never mistaken for the separator."""
    if ": " in entry:
        ref, _, note = entry.partition(": ")
        return ref.strip(), note.strip()
    return None, entry.strip()


def _extract_header_url(path: str) -> str | None:
    try:
        with open(path, "r", encoding="utf-8") as f:
            head = f.read(4000)
    except OSError:
        return None
    if not head.startswith("---"):
        return None
    end = head.find("\n---", 3)
    block = head[:end] if end != -1 else head
    m = _HEADER_URL_RE.search(block)
    return m.group(1) if m else None


def _normalize_url(u: str) -> str:
    u = u.strip()
    if not _URL_RE.match(u):
        u = "https://" + u
    return re.sub(r"^https?://", "", u, flags=re.I).rstrip("/").lower()


def _scan_url_index(wiki_path: str) -> tuple[dict, dict]:
    """``(raw_by_url, source_page_by_url)``, each ``{normalized_url: relpath_or_slug}``, built
    once per ``export()`` call from every file's ``url:`` header under ``<wiki>/raw/sources/**``
    and ``<wiki>/wiki/sources/*.md``."""
    raw_by_url: dict[str, str] = {}
    source_by_url: dict[str, str] = {}
    raw_root = os.path.join(wiki_path, "raw", "sources")
    if os.path.isdir(raw_root):
        for dirpath, _, filenames in os.walk(raw_root):
            for fn in sorted(filenames):
                if fn.endswith(".md"):
                    p = os.path.join(dirpath, fn)
                    url = _extract_header_url(p)
                    if url:
                        raw_by_url.setdefault(_normalize_url(url), os.path.relpath(p, wiki_path))
    sources_root = os.path.join(wiki_path, "wiki", "sources")
    if os.path.isdir(sources_root):
        for fn in sorted(os.listdir(sources_root)):
            if fn.endswith(".md"):
                p = os.path.join(sources_root, fn)
                url = _extract_header_url(p)
                if url:
                    source_by_url.setdefault(_normalize_url(url), fn[:-3])
    return raw_by_url, source_by_url


def _resolve_evidence(entry: str, wiki_path: str, raw_by_url: dict, source_by_url: dict) -> dict:
    """One resolved evidence entry: ``{"kind": "path"|"wikilink"|"unsourced", "cite": str|None,
    "note": str}``. ``cite`` is a bare repo-relative path, a bare URL, or a bare slug (for
    ``"wikilink"`` -- the caller wraps it as ``[[cite]]``); ``None`` for ``"unsourced"``."""
    ref, note = _split_evidence(entry)
    if ref is None:
        return {"kind": "unsourced", "cite": None, "note": entry}
    if os.path.isfile(os.path.join(wiki_path, ref)):
        norm_ref = ref.replace(os.sep, "/").lstrip("/")
        if norm_ref.startswith("wiki/") and norm_ref.endswith(".md"):
            return {"kind": "wikilink", "cite": os.path.basename(norm_ref)[:-3], "note": note}
        return {"kind": "path", "cite": ref, "note": note}
    if _URL_RE.match(ref) or _BARE_HOST_RE.match(ref):
        norm = _normalize_url(ref)
        if norm in raw_by_url:
            return {"kind": "path", "cite": raw_by_url[norm], "note": note}
        if norm in source_by_url:
            return {"kind": "wikilink", "cite": source_by_url[norm], "note": note}
        full_url = ref if _URL_RE.match(ref) else "https://" + ref
        return {"kind": "path", "cite": full_url, "note": note}
    return {"kind": "unsourced", "cite": None, "note": entry}


def _cite_display(r: dict) -> str:
    if r["kind"] == "wikilink":
        return f"[[{r['cite']}]]"
    if _URL_RE.match(r["cite"]):
        return r["cite"]
    return f"`{r['cite']}`"


def _page(node, parents_slugs: list[str], related_slugs: list[str], resolved_evidence: list[dict], today: str,
         page_type: str = "query") -> str:
    dc = node.decision_criteria or {}
    criteria = [f"support: {dc.get('support', '')}", f"weaken: {dc.get('weaken', '')}", f"unclear: {dc.get('unclear', '')}"]
    claim_flat = _scalar(node.claim)
    title = (claim_flat[:70] + ("..." if len(claim_flat) > 70 else "")) or node.id
    # frontmatter sources: only citable (resolved) entries -- never free text, never an unsourced
    # internal reference (2026-10-27 review: those fail the target wiki's "source path does not
    # exist" lint check).
    sources_frontmatter = [(f"[[{r['cite']}]]" if r["kind"] == "wikilink" else r["cite"])
                          for r in resolved_evidence if r["kind"] != "unsourced"]
    fm = [
        "---",
        f"type: {page_type}",
        f"title: {_q(title)}",
        "tags: " + _yaml_list(["discoveryrsi"]),
        "related: " + _yaml_list([f"[[{s}]]" for s in related_slugs]),
        "sources: " + _yaml_list(sources_frontmatter),
        f"created: {today}",
        f"updated: {today}",
        "status: draft",
        "confidence: low",
        "evidence: inferred",
        f"hypothesis: {_q(node.claim)}",
        "decision_criteria: " + _yaml_list(criteria),
        "alternatives: " + _yaml_list(node.alternative_explanations or []),
        "parents: " + _yaml_list([f"[[{s}]]" for s in parents_slugs]),
    ]
    if page_type == "thesis":
        # schema.md: thesis_status is a thesis-only addition to the shared thesis/query fields.
        fm.append("thesis_status: speculative")
    fm += [
        "---",
        "",
    ]
    # "## Evidence so far": every entry, resolved ones with their citation inline, unsourced ones
    # flagged "[U]" (schema.md's unsourced tag) instead of a fabricated citation.
    evidence_so_far_lines = []
    sources_body_lines = []
    for r in resolved_evidence:
        note = _scalar(r["note"]) if r["note"] else ""
        if r["kind"] == "unsourced":
            evidence_so_far_lines.append(f"- {note} [U]")
        else:
            cite = _cite_display(r)
            line = f"- {note} ({cite})" if note else f"- ({cite})"
            evidence_so_far_lines.append(line)
            sources_body_lines.append(line)
    evidence_lines = "\n".join(evidence_so_far_lines) or "- (none yet — hypothesis not yet investigated)"
    sources_lines = "\n".join(sources_body_lines) or "- (no citable source yet -- see Evidence so far)"
    alt_lines = "\n".join(f"- {a}" for a in (node.alternative_explanations or [])) or "- (none recorded)"
    # Only ever link pages that actually exist (or are created by this same export run) --
    # review 2026-10-26: a hardcoded "[[discovery-rsi]]" link was a broken link in every real
    # target wiki, since no such page exists there. related_slugs is pre-filtered by export().
    related_lines = "\n".join(f"- [[{s}]]" for s in related_slugs) or "- (no existing related page to link yet)"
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
        related_lines,
        "",
        "## Sources",
        "",
        sources_lines,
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


def _existing_wiki_slugs(wiki_path: str) -> set[str]:
    """Every page slug that already exists anywhere under ``<wiki>/wiki/`` (any subfolder --
    thesis/, queries/, hardware/, ...), by filename. Used so a wikilink is only ever emitted to a
    page that is actually there (review 2026-10-26: a page that links a nonexistent page fails
    the target wiki's lint as a broken link)."""
    wiki_root = os.path.join(wiki_path, "wiki")
    slugs: set[str] = set()
    if os.path.isdir(wiki_root):
        for _, _, filenames in os.walk(wiki_root):
            for fn in filenames:
                if fn.endswith(".md"):
                    slugs.add(fn[:-3])
    return slugs


# wiki/index.md's catalog order (schema.md -> "Index Format"): a heading we have to create gets
# inserted before the first LATER heading that already exists, never just appended at the end.
_INDEX_HEADING_ORDER = ("Overview", "Thesis", "Synthesis", "Decisions", "Queries", "Hardware",
                        "Concepts", "Software", "Benchmarks", "Comparisons", "Entities", "Sources",
                        "Methodology")
_NONE_YET = "_None yet._"


def _update_index(wiki_path: str, entries: list[tuple[str, str]], heading: str = "Thesis") -> None:
    """Idempotently add ``- [[slug]] — <one-line hypothesis>`` under wiki/index.md's
    ``## <heading>`` heading (``"Thesis"`` or ``"Queries"``, matching ``page_type``; created, in
    schema order, if missing). Never duplicates an existing ``[[slug]]`` entry already in that
    section; never touches any other section. No-op if ``entries`` is empty (e.g. every selected
    hypothesis is already indexed)."""
    if not entries:
        return
    index_path = os.path.join(wiki_path, "wiki", "index.md")
    if os.path.isfile(index_path):
        with open(index_path, "r", encoding="utf-8") as f:
            text = f.read()
    else:
        os.makedirs(os.path.dirname(index_path), exist_ok=True)
        text = "# Wiki Index\n\n"
    lines = text.splitlines()
    heading_re = re.compile(rf"^## {re.escape(heading)}\s*$")

    section_idx, section_end = None, len(lines)
    for i, ln in enumerate(lines):
        if heading_re.match(ln):
            section_idx = i
            section_end = len(lines)
            for j in range(i + 1, len(lines)):
                if re.match(r"^## ", lines[j]):
                    section_end = j
                    break
            break

    already_listed: set[str] = set()
    if section_idx is not None:
        for ln in lines[section_idx + 1:section_end]:
            m = re.match(r"-\s*\[\[([^\]]+)\]\]", ln.strip())
            if m:
                already_listed.add(m.group(1))

    new_bullets = []
    for slug, one_liner in entries:
        if slug in already_listed:
            continue
        new_bullets.append(f"- [[{slug}]] — {_scalar(one_liner)[:120]}")
        already_listed.add(slug)
    if not new_bullets:
        return   # every selected hypothesis is already listed -- nothing to add (idempotent)

    if section_idx is None:
        insert_at = len(lines)
        for later_heading in _INDEX_HEADING_ORDER[_INDEX_HEADING_ORDER.index(heading) + 1:]:
            found = next((i for i, ln in enumerate(lines) if re.match(rf"^## {re.escape(later_heading)}\s*$", ln)), None)
            if found is not None:
                insert_at = found
                break
        block = [f"## {heading}", ""] + new_bullets + [""]
        lines[insert_at:insert_at] = block
    else:
        section = lines[section_idx + 1:section_end]
        if all(ln.strip() in ("", _NONE_YET) for ln in section):
            lines[section_idx + 1:section_end] = [""] + new_bullets + [""]
        else:
            insert_rel = len(section)
            while insert_rel > 0 and section[insert_rel - 1].strip() == "":
                insert_rel -= 1
            lines[section_idx + 1 + insert_rel:section_idx + 1 + insert_rel] = new_bullets

    new_text = "\n".join(lines)
    if not new_text.endswith("\n"):
        new_text += "\n"
    with open(index_path, "w", encoding="utf-8") as f:
        f.write(new_text)


_LOG_HEADING_RE = re.compile(r"^## \[\d{4}-\d{2}-\d{2}\] research \| .+$", re.M)


def _append_log_entry(wiki_path: str, count: int) -> None:
    """Append one ``## [YYYY-MM-DD] research | DiscoveryRSI export (<n> hypotheses)`` entry to
    wiki/log.md, only if that file already exists (log.md is append-only by convention; we never
    create it). No-op if ``count`` is 0."""
    if count <= 0:
        return
    log_path = os.path.join(wiki_path, "wiki", "log.md")
    if not os.path.isfile(log_path):
        return
    today = now_iso()[:10]
    heading = f"## [{today}] research | DiscoveryRSI export ({count} hypotheses)"
    assert _LOG_HEADING_RE.match(heading)   # must match schema.md's own log-heading format
    with open(log_path, "r", encoding="utf-8") as f:
        text = f.read()
    if heading in text:
        return   # idempotent: the exact same day+count entry is not duplicated
    with open(log_path, "w", encoding="utf-8") as f:
        f.write(text.rstrip() + "\n\n" + heading + "\n")


# page_type -> (wiki/<dir>/, index.md heading). A DiscoveryRSI hypothesis defaults to "query"
# (schema.md: an open question), not this project's own working "thesis" -- see the module
# docstring and the --page-type CLI flag (2026-10-27 review).
_PAGE_TYPE_DIR = {"query": "queries", "thesis": "thesis"}
_PAGE_TYPE_INDEX_HEADING = {"query": "Queries", "thesis": "Thesis"}


def export(task, wiki_path: str, select_top_n: int = 10, force: bool = False, page_type: str = "query") -> int:
    if page_type not in _PAGE_TYPE_DIR:
        raise ValueError(f"page_type must be one of {sorted(_PAGE_TYPE_DIR)}, got {page_type!r}")
    store = RecordStore(task)
    nodes = store.nodes()
    ledger = C.compute_ledger(store, task["credit"])
    ranked = sorted(nodes.keys(), key=lambda nid: ledger.hypothesis_weights.get(nid, 0.0), reverse=True)
    selected = ranked[:select_top_n]
    today = now_iso()[:10]
    slugs = _unique_slugs(nodes)
    pages_dir = os.path.join(wiki_path, "wiki", _PAGE_TYPE_DIR[page_type])
    os.makedirs(pages_dir, exist_ok=True)

    existing = _existing_wiki_slugs(wiki_path)
    # Pages this same export run is about to create also count as "existing" for cross-linking
    # purposes (e.g. a child hypothesis linking a parent selected in the same batch).
    existing_after_this_run = existing | {slugs[nid] for nid in selected}
    raw_by_url, source_by_url = _scan_url_index(wiki_path)

    n = 0
    index_entries: list[tuple[str, str]] = []
    for nid in selected:
        node = nodes[nid]
        parent_slugs_all = [slugs.get(p, p) for p in node.parents]
        parent_slugs = [s for s in parent_slugs_all if s in existing_after_this_run]
        related_slugs = list(parent_slugs)
        if "working-thesis" in existing_after_this_run and "working-thesis" not in related_slugs:
            related_slugs.append("working-thesis")
        resolved_evidence = [_resolve_evidence(e, wiki_path, raw_by_url, source_by_url) for e in (node.evidence or [])]
        path = os.path.join(pages_dir, f"{slugs[nid]}.md")
        if os.path.isfile(path) and not force:
            with open(path, "r", encoding="utf-8") as f:
                existing_text = f.read()
            if _q(node.claim) not in existing_text:
                raise FileExistsError(
                    f"{path} already holds a different page (same slug, different hypothesis); "
                    f"pass force=True to overwrite")
        with open(path, "w", encoding="utf-8") as f:
            f.write(_page(node, parent_slugs, related_slugs, resolved_evidence, today, page_type))
        index_entries.append((slugs[nid], node.claim))
        n += 1

    _update_index(wiki_path, index_entries, _PAGE_TYPE_INDEX_HEADING[page_type])
    _append_log_entry(wiki_path, n)
    return n
