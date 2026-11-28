"""``discoveryrsi export-sft`` -- paper Section 3.3 / Appendix C: credit-weighted supervision.

**We do not train a model from this output.** The paper fine-tunes DiscoveryRSI-27B on
credit-weighted trajectories (Eq. 4, Appendix C); that is out of scope for this plugin (there is
no training loop here, and running one is explicitly not part of this port). This command instead
writes the one artifact a later training run would need: for every (history, contributing
hypothesis) pair with positive final credit ``b_ih`` (``credit.py``'s ``CreditLedger.final``), one
JSONL record naming the history's recorded prompt/output files (its "transcript"), the hypothesis
it supported, its credit, its trajectory weight ``w_i``, and the balanced objective coefficient
``omega_i`` -- i.e. exactly the per-trajectory supervision Eq. 4 needs, without performing Eq. 4
itself. ``supervised_spans`` names the output file as the one span eligible for direct
imitation loss (paper: "Tool observations and known failed actions remain available as context
but receive no direct loss") -- the prompt file is context, never a target.
"""
from __future__ import annotations

import json
import os

from .records import RecordStore
from . import credit as C


def export(task, out_path: str, cycle: int | None = None) -> int:
    store = RecordStore(task)
    contributions = store.contributions()
    if cycle is not None:
        nodes = store.nodes()
        contributions = [c for c in contributions if nodes.get(c.node_id) and nodes[c.node_id].cycle == cycle]
    ledger = C.compute_ledger(store, task["credit"])
    by_history_node: dict[tuple[str, str], list] = {}
    for c in contributions:
        by_history_node.setdefault((c.history_id, c.node_id), []).append(c)

    n = 0
    os.makedirs(os.path.dirname(os.path.abspath(out_path)) or ".", exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        for node_id, by_hist in ledger.final.items():
            for history_id, b_ih in by_hist.items():
                if b_ih <= 0:
                    continue
                key = (history_id, node_id)
                contribs = by_history_node.get(key, [])
                role = contribs[0].role if contribs else "unknown"
                prompt_file = contribs[0].prompt_file if contribs else ""
                output_file = contribs[0].output_file if contribs else ""
                rec = {
                    "history_id": history_id, "node_id": node_id, "role": role,
                    "credit_b_ih": b_ih, "trajectory_weight_w_i": ledger.trajectory_weights.get(history_id, 0.0),
                    "balanced_objective_omega_i": ledger.balanced.get(history_id, 0.0),
                    "hypothesis_weight_q_h": ledger.hypothesis_weights.get(node_id, 0.0),
                    "prompt_file": prompt_file, "output_file": output_file,
                    "supervised_spans": [{"file": output_file, "note": "structured role output; eligible target"}] if output_file else [],
                    "context_only": [{"file": prompt_file}] if prompt_file else [],
                }
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
                n += 1
    return n
