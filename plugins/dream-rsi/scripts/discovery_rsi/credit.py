"""Hypothesis credit optimization (paper Section 3.3, Appendix B). Pure Python, deterministic,
no LLM calls -- this runs inline inside ``step()``.

Pipeline, matching Appendix B's structure exactly:

1. :func:`update_ratings` -- sequential Bayesian preference inference from blinded pairwise
   Critique outcomes (Eq. 8-13: TrueSkill-style Gaussian belief update via moment matching,
   generalized to the two-sided "tie" truncation with :func:`_truncated_moments`).
2. :func:`hypothesis_weight` -- bounded outcome transformation from a rating to q_h (Eq. 14-17).
3. :func:`contributor_shares` -- alpha_ih contributor pools (Eq. 18, Appendix B.3).
4. :func:`apply_family_caps` -- local/global scientific-family budget caps (Eq. 19-20, B.4).
5. :func:`trajectory_weights` -- w_i = min(W_max, sum_h b_ih) (Eq. 3/B.6).
6. :func:`balance_objective` -- domain/group balancing coefficients omega_i (Eq. 21, B.5).

PAPER-GAPs (the paper leaves these as implementation/hyperparameter choices, or as later
training-time machinery out of scope here -- documented at each site, not hidden):

* beta (TrueSkill performance-noise scale) and the rating prior sigma0 are not given numeric
  defaults in the paper body; Table B.6 only lists kappa, nu, sigma_ref, etc. We default both
  to sigma_ref (8.3333) so a single decisive comparison is informative without being decisive
  on one data point; configurable in task.json's ``credit`` block.
* Preference inference is processed as a sequential stream of single-comparison Gaussian
  updates (exactly Eq. 11-13, generalized to ties), not a batched approximate-message-passing
  solve over the whole comparison graph; the paper itself notes "stored online updates
  summarize the evidence available at their update time ... without claiming an exact batch
  re-inference of the complete comparison graph" (Appendix B.1), so this is within the paper's
  own stated approximation.
* Rank r_h (Eq. 15) is computed over one stratum = every hypothesis rated anywhere in the run so
  far (across all cycles `compute_ledger` has seen, since it is called on the whole store, not a
  per-cycle slice), rather than per rubric/dataset/comparison-pool stratification. (Corrected
  2026-10-26 review: an earlier version of this docstring said "within the run's current cycle",
  which did not match `hypothesis_weight`'s actual pool -- `ratings` is built from every node id
  in `store.nodes()`, with no cycle filter.)
* Global scientific families (Appendix B.4) reduce to local ancestry families (no
  cross-snapshot proposal-identity matching across separate runs is implemented).
* Objective balancing (Eq. 21, B.5) treats the whole run as one domain (eta_d = 1) *and one
  shared-memory group* (no campaign-memory/resumed-trajectory closure is tracked, so every
  history that earned any credit falls into the same group) -- so `balance_objective`
  (`compute_ledger`'s final step) reduces to `w_i / sum_k w_k` over ALL credited histories in the
  run, a single renormalization, never per-history. This is a conservative simplification: it
  never inflates credit beyond w_i. (Corrected 2026-10-26 review: an earlier version of this
  docstring said "each history as its own shared-memory group", which would describe `w_i / w_i
  == 1` for every history -- not what the code computes.)
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

from .records import HypothesisNode, Contribution, Assessment, RecordStore

NEG_INF = float("-inf")
POS_INF = float("inf")


def _phi(x: float) -> float:
    """Standard normal CDF."""
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def _pdf(x: float) -> float:
    return math.exp(-x * x / 2.0) / math.sqrt(2.0 * math.pi)


def _truncated_moments(m: float, c: float, lo: float, hi: float) -> tuple[float, float]:
    """Mean and variance of D ~ N(m, c^2) truncated to (lo, hi]. ``lo``/``hi`` may be +/-inf.

    Generalizes the paper's one-sided Eq. 11 (lo=eps, hi=+inf) and its two-sided tie truncation
    (lo=-eps, hi=eps) with a single formula (standard truncated-Gaussian moments).
    """
    alpha = (lo - m) / c if lo != NEG_INF else NEG_INF
    beta = (hi - m) / c if hi != POS_INF else POS_INF
    phi_lo = _pdf(alpha) if alpha != NEG_INF else 0.0
    phi_hi = _pdf(beta) if beta != POS_INF else 0.0
    Phi_lo = _phi(alpha) if alpha != NEG_INF else 0.0
    Phi_hi = _phi(beta) if beta != POS_INF else 1.0
    z = max(Phi_hi - Phi_lo, 1e-12)
    mean = m + c * (phi_lo - phi_hi) / z
    term_lo = alpha * phi_lo if alpha != NEG_INF else 0.0
    term_hi = beta * phi_hi if beta != POS_INF else 0.0
    var = c * c * (1.0 + (term_lo - term_hi) / z - ((phi_lo - phi_hi) / z) ** 2)
    return mean, max(var, 1e-9)


@dataclass
class Rating:
    mu: float
    sigma: float
    n: int = 0          # effective comparison count (coverage)


def pairwise_update(a: Rating, b: Rating, outcome: str, beta: float, epsilon: float) -> tuple[Rating, Rating]:
    """One sequential Gaussian-belief update from a single blinded comparison (Eq. 8-13)."""
    if outcome == "insufficient_evidence":
        return a, b
    sa2, sb2 = a.sigma ** 2, b.sigma ** 2
    c2 = sa2 + sb2 + 2.0 * beta * beta
    c = math.sqrt(c2)
    m = a.mu - b.mu
    if outcome == "a":
        lo, hi = epsilon, POS_INF
    elif outcome == "b":
        lo, hi = NEG_INF, -epsilon
    elif outcome == "tie":
        lo, hi = -epsilon, epsilon
    else:
        raise ValueError(f"unknown pairwise outcome {outcome!r}")
    mean_d, var_d = _truncated_moments(m, c, lo, hi)
    shift = (mean_d - m) / c2
    shrink = max(0.0, min(1.0, 1.0 - var_d / c2))
    mu_a2 = a.mu + sa2 * shift
    mu_b2 = b.mu - sb2 * shift
    sigma_a2 = math.sqrt(max(sa2 - (sa2 ** 2 / c2) * shrink, 1e-6))
    sigma_b2 = math.sqrt(max(sb2 - (sb2 ** 2 / c2) * shrink, 1e-6))
    return Rating(mu_a2, sigma_a2, a.n + 1), Rating(mu_b2, sigma_b2, b.n + 1)


def update_ratings(assessments: list[Assessment], node_ids: list[str], cfg: dict) -> dict[str, Rating]:
    """Fold every blinded pairwise assessment, in recorded order, into per-hypothesis ratings."""
    sigma0 = float(cfg.get("sigma0", 8.3333))
    beta = float(cfg.get("beta", 8.3333))
    epsilon = float(cfg.get("epsilon", 0.5))
    ratings = {nid: Rating(0.0, sigma0, 0) for nid in node_ids}
    for a in assessments:
        if a.kind != "pairwise_critique" or a.outcome == "insufficient_evidence":
            continue
        if a.subject_a not in ratings or a.subject_b not in ratings:
            continue
        ra, rb = pairwise_update(ratings[a.subject_a], ratings[a.subject_b], a.outcome, beta, epsilon)
        ratings[a.subject_a], ratings[a.subject_b] = ra, rb
    return ratings


def _rank(s_h: float, pool: list[float]) -> float:
    if not pool:
        return 0.5
    below = sum(1 for s in pool if s < s_h)
    tied = sum(1 for s in pool if s == s_h)
    return (below + 0.5 * tied) / len(pool)


def hypothesis_weight(node_id: str, ratings: dict[str, Rating], store: RecordStore, cfg: dict) -> float:
    """q_h, Eq. 14-17."""
    kappa = float(cfg.get("kappa", 2.0))
    nu = float(cfg.get("nu", 2.0))
    sigma_ref = float(cfg.get("sigma_ref", 8.3333))
    q_min, q_max = float(cfg.get("q_min", 0.5)), float(cfg.get("q_max", 2.0))
    lambda_p = float(cfg.get("lambda_progress", 0.25))

    r = ratings.get(node_id)
    if r is None or r.n == 0:
        v_h = False
        s_h, rho_cov, rho_unc = 0.0, 0.0, 0.0
    else:
        s_h = r.mu - kappa * r.sigma
        rho_cov = r.n / (r.n + nu)
        rho_unc = 1.0 / (1.0 + r.sigma / sigma_ref)
        progress_for_node = [a for a in store.progress_assessments() if a.subject_a == node_id]
        is_repetition = any(a.judgment == "repetition" for a in progress_for_node)
        v_h = r.n >= 1 and not is_repetition
    pool = [ratings[nid].mu - kappa * ratings[nid].sigma for nid, rt in ratings.items() if rt.n >= 1]
    r_h = _rank(s_h, pool) if v_h else 0.0

    progress_for_node = [a for a in store.progress_assessments() if a.subject_a == node_id]
    p_h = 1.0 if any(a.judgment in ("progress", "necessary_repair") for a in progress_for_node) else 0.0

    q_h = (1.0 if v_h else 0.0) * min(q_max, q_min + (q_max - q_min) * r_h * rho_cov * rho_unc)
    q_h += lambda_p * p_h
    return q_h


@dataclass
class ContributorPool:
    coordination: list[str] = field(default_factory=list)   # L_h: Lead histories
    production: list[str] = field(default_factory=list)     # P_h: Generation/Evolution histories


def contributor_pools(node_id: str, contributions: list[Contribution]) -> ContributorPool:
    pool = ContributorPool()
    seen = set()
    for c in contributions:
        if c.node_id != node_id or c.history_id in seen:
            continue
        if c.contribution_type == "coordination_decision":
            pool.coordination.append(c.history_id)
            seen.add(c.history_id)
        elif c.contribution_type in ("proposal", "supporting_investigation"):
            pool.production.append(c.history_id)
            seen.add(c.history_id)
    return pool


def contributor_shares(node_id: str, contributions: list[Contribution], gamma: float) -> dict[str, float]:
    """alpha_ih, Eq. 18. Missing pools remain unallocated (sum < 1), never redistributed."""
    pool = contributor_pools(node_id, contributions)
    shares: dict[str, float] = {}
    if pool.coordination:
        for i in pool.coordination:
            shares[i] = gamma / len(pool.coordination)
    if pool.production:
        for i in pool.production:
            shares[i] = (1.0 - gamma) / len(pool.production)
    return shares


@dataclass
class CreditLedger:
    hypothesis_weights: dict[str, float] = field(default_factory=dict)       # q_h
    local_caps: dict[str, float] = field(default_factory=dict)               # q~_h
    allocations: dict[str, dict[str, float]] = field(default_factory=dict)   # h -> {i: u_ih}
    final: dict[str, dict[str, float]] = field(default_factory=dict)         # h -> {i: b_ih}
    trajectory_weights: dict[str, float] = field(default_factory=dict)       # w_i
    balanced: dict[str, float] = field(default_factory=dict)                 # omega_i
    duplicates_suppressed: list[str] = field(default_factory=list)
    ratings: dict[str, Rating] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "hypothesis_weights": self.hypothesis_weights,
            "local_caps": self.local_caps,
            "allocations": self.allocations,
            "final": self.final,
            "trajectory_weights": self.trajectory_weights,
            "balanced": self.balanced,
            "duplicates_suppressed": self.duplicates_suppressed,
            "ratings": {k: {"mu": r.mu, "sigma": r.sigma, "n": r.n} for k, r in self.ratings.items()},
        }


def _suppress_duplicates(nodes: dict[str, HypothesisNode]) -> set[str]:
    """Exact duplicate proposal-credit suppression within this run (Appendix B.4): among nodes
    sharing a (claim, investigation_plan) content hash, only the earliest keeps credit."""
    seen: dict[str, str] = {}
    dups: set[str] = set()
    for n in sorted(nodes.values(), key=lambda x: x.created_at):
        key = f"{n.claim.strip()}\x00{n.investigation_plan.strip()}"
        if key in seen:
            dups.add(n.id)
        else:
            seen[key] = n.id
    return dups


def compute_ledger(store: RecordStore, cfg: dict) -> CreditLedger:
    nodes = store.nodes()
    node_ids = list(nodes.keys())
    assessments = store.assessments()
    contributions = store.contributions()
    ratings = update_ratings(store.pairwise_assessments(), node_ids, cfg)

    dups = _suppress_duplicates(nodes)
    ledger = CreditLedger(ratings=ratings, duplicates_suppressed=sorted(dups))

    for nid in node_ids:
        ledger.hypothesis_weights[nid] = 0.0 if nid in dups else hypothesis_weight(nid, ratings, store, cfg)

    c_local = float(cfg.get("c_local", 2.0))
    c_global = float(cfg.get("c_global", 2.0))
    gamma = float(cfg.get("gamma_coordination", 0.2))
    w_max = float(cfg.get("w_max", 2.0))

    local_family_cache: dict[str, set[str]] = {nid: store.local_family(nid) for nid in node_ids}

    for nid in node_ids:
        fam = local_family_cache[nid]
        fam_total = sum(ledger.hypothesis_weights.get(k, 0.0) for k in fam)
        cap_factor = 1.0 if fam_total <= 0 else min(1.0, c_local / fam_total)
        ledger.local_caps[nid] = ledger.hypothesis_weights[nid] * cap_factor

    for nid in node_ids:
        shares = contributor_shares(nid, contributions, gamma)
        ledger.allocations[nid] = {i: s * ledger.local_caps[nid] for i, s in shares.items()}

    # Global families reduce to local families here (PAPER-GAP, see module docstring).
    global_family_cache = local_family_cache
    family_reps: dict[frozenset, set[str]] = {}
    for nid, fam in global_family_cache.items():
        family_reps.setdefault(frozenset(fam), set()).add(nid)
    for fam_key, fam_nodes in family_reps.items():
        total_u = sum(v for h in fam_nodes for v in ledger.allocations.get(h, {}).values())
        d_f = 1.0 if total_u <= 0 else min(1.0, c_global / total_u)
        for h in fam_nodes:
            ledger.final[h] = {i: d_f * u for i, u in ledger.allocations.get(h, {}).items()}

    history_totals: dict[str, float] = {}
    for h, by_hist in ledger.final.items():
        for i, b in by_hist.items():
            history_totals[i] = history_totals.get(i, 0.0) + b
    ledger.trajectory_weights = {i: min(w_max, t) for i, t in history_totals.items()}

    # Objective balancing (Eq. 21): one domain, one shared-memory group for the whole run
    # (PAPER-GAP; see module docstring) -- every credited history divides by the SAME total.
    total_w = sum(ledger.trajectory_weights.values())
    if total_w > 0:
        ledger.balanced = {i: w / total_w for i, w in ledger.trajectory_weights.items()}
    else:
        ledger.balanced = {}
    return ledger
