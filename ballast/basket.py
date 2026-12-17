"""Basket reader: the price of Bond's unit, read from proven on-chain markets.

The unit is a basket of currencies and commodities. Each component is quoted
by several independent issuers of tokenized versions, on several chains.

  1. Per component: median across chains within each issuer, then median
     across issuers (one vote per issuer). Quorum of QUORUM issuers, and a
     majority of issuers must agree within AGREE of the median; otherwise the
     component is dropped for this epoch.
  2. Weights: target weights, capped at CAP per component, renormalised over
     the live components. If live target weight < MIN_LIVE -> safe mode.
  3. Index: weighted trimmed mean of log price relatives (TRIM of the weight
     cut from each tail), so a crash or a manipulated market in any set of
     components holding less than TRIM of the weight is discarded, not averaged.
  4. Depth: each live component reports the market depth of the agreeing
     issuers, used by action_scale to slow the stabilizer when the reference
     is too thin to be expensive to fake.

Index > 1 means the basket costs more B than at genesis: B is weak.
"""
from __future__ import annotations
from dataclasses import dataclass
from math import log, exp
from statistics import median

QUORUM = 3
AGREE = 0.02
CAP = 0.20
TRIM = 0.25
MIN_LIVE = 0.60


@dataclass(frozen=True)
class Quote:
    component: str
    issuer: str
    chain: str
    price: float      # B per unit of the component (time-weighted over the epoch)
    depth: float      # pool value in B of this market
    proof_ok: bool = True


@dataclass(frozen=True)
class Component:
    name: str
    weight: float     # target weight
    base: float       # B per unit at genesis


def component_price(quotes):
    """(price, agreeing_depth, n_issuers) or None."""
    by_issuer = {}
    for q in quotes:
        if q.proof_ok and q.price > 0:
            by_issuer.setdefault(q.issuer, []).append(q)
    if len(by_issuer) < QUORUM:
        return None
    iss = {i: (median(q.price for q in qs), sum(q.depth for q in qs)) for i, qs in by_issuer.items()}
    m = median(p for p, _ in iss.values())
    agree = [(p, d) for p, d in iss.values() if abs(p / m - 1) <= AGREE]
    if 2 * len(agree) <= len(iss):
        return None
    return m, sum(d for _, d in agree), len(iss)


def capped(weights: dict) -> dict:
    """Renormalise to 1, then cap each at CAP and redistribute (water-filling)."""
    w = {k: v for k, v in weights.items() if v > 0}
    tot = sum(w.values())
    w = {k: v / tot for k, v in w.items()}
    if CAP * len(w) < 1:          # too few components to respect the cap: equal weights
        return {k: 1 / len(w) for k in w}
    fixed = {}
    while True:
        free = {k: v for k, v in w.items() if k not in fixed}
        room = 1 - CAP * len(fixed)
        s = sum(free.values())
        over = [k for k, v in free.items() if v / s * room > CAP + 1e-12]
        if not over:
            out = {k: v / s * room for k, v in free.items()}
            out.update({k: CAP for k in fixed})
            return out
        for k in over:
            fixed[k] = True


def trimmed_mean(xs, ws, trim=TRIM):
    pairs = sorted(zip(xs, ws))
    tot = sum(ws)
    lo, hi = trim * tot, (1 - trim) * tot
    acc = num = den = 0.0
    for x, w in pairs:
        a, b = acc, acc + w
        keep = max(0.0, min(b, hi) - max(a, lo))
        num += keep * x
        den += keep
        acc = b
    return num / den


def basket_index(components, quotes):
    """(index, info) or (None, info) in safe mode."""
    byc = {}
    for q in quotes:
        byc.setdefault(q.component, []).append(q)
    live = {}
    for c in components:
        r = component_price(byc.get(c.name, []))
        if r is not None:
            live[c.name] = (c, r)
    target = capped({c.name: c.weight for c in components})
    live_w = sum(target[k] for k in live)
    info = {"live": sorted(live), "live_weight": live_w}
    if live_w < MIN_LIVE:
        return None, info
    w = capped({k: target[k] for k in live})
    rel = [log(r[0] / c.base) for c, r in live.values()]
    idx = exp(trimmed_mean(rel, [w[k] for k in live]))
    info["weights"] = w
    info["depth"] = {k: r[1] for k, (c, r) in live.items()}
    return idx, info


JUMP = 0.01      # max index move per epoch before safe mode


def guarded_index(prev, idx):
    """Safe mode (None) if the index jumps more than JUMP in one epoch.
    An honest trimmed index of a broad basket moves far less than this in a day."""
    if idx is None or prev is None:
        return idx
    return None if abs(idx / prev - 1) > JUMP else idx


def action_scale(info, exits_cap_value, blocks_per_epoch=7200, max_profit_share=0.001):
    """Fraction of the stabilizer's normal daily capacity it may use this epoch.

    Cheapest manipulation: push the components just above TRIM of the weight,
    each by d/(w-share), in the agreeing majority of its issuers' pools, every block.
    For a constant-product pool of value V, holding the price displaced by x for one
    block costs about V*x^2/8. Cost(D) = a*D^2; gain(D) <= D*E. Max profit = E^2/(4a).
    Require E^2/(4a) <= max_profit_share * E  ->  E <= 4 * a * max_profit_share.
    """
    if not info.get("depth"):
        return 0.0
    w, dep = info["weights"], info["depth"]
    # attacker's cheapest set: least depth per unit weight until > TRIM of weight
    order = sorted(w, key=lambda k: dep[k] / w[k])
    a, got = 0.0, 0.0
    for k in order:
        # majority of agreeing depth must be moved: assume half the agreeing depth
        # to move the index by D using components of total weight W>TRIM, each moves by D/W
        a_k = blocks_per_epoch * (dep[k] / 2) / 8
        a += a_k
        got += w[k]
        if got > TRIM:
            break
    a /= got ** 2
    allowed = 4 * a * max_profit_share
    return min(1.0, allowed / exits_cap_value) if exits_cap_value > 0 else 1.0
