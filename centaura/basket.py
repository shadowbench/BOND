"""Basket reader: the price of Centaura's unit, read from proven on-chain markets.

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

def median(xs):
    """Lower median: with an even count, an actual value, never a midpoint
    (red-team finding 4: one lying chain of two moved every issuer halfway)."""
    xs = sorted(xs)
    return xs[(len(xs) - 1) // 2]

QUORUM = 3
CHAINS = 3       # chains each issuer is configured on; a majority must agree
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


def issuer_prices(quotes, chains=CHAINS):
    """Per issuer: (lower median over its agreeing chains, their depths), for issuers
    whose configured-chain majority quotes and agrees; others are absent."""
    need = chains // 2 + 1
    by_issuer = {}
    for q in quotes:
        if q.proof_ok and q.price > 0:
            by_issuer.setdefault(q.issuer, {}).setdefault(q.chain, []).append(q)
    iss = {}
    for i, chs in by_issuer.items():
        # v0.9.1 (reader review 1): one market per (issuer, chain), the deepest
        # one, and its price and depth come from the same pool. v0.8 took the
        # median over however many pools were submitted and the depth of the
        # largest, so two thin pools (or one thin reading sent twice) outvoted a
        # deep pool whose depth still made the attack look expensive.
        per_chain = {}
        for c, qs in chs.items():
            q = max(qs, key=lambda q: (q.depth, -q.price))
            per_chain[c] = (q.price, q.depth)
        # (reader review 5a) more chains than configured is malformed: the
        # median would run over extra chains an attacker added
        if len(per_chain) < need or len(per_chain) > chains:
            continue
        m_i = median([p for p, _ in per_chain.values()])
        ok = [(p, d) for p, d in per_chain.values() if abs(p / m_i - 1) <= AGREE]
        if len(ok) < need:
            continue
        iss[i] = (m_i, [d for _, d in ok])
    return iss


def component_price(quotes, chains=CHAINS, groups=None, exclude=frozenset()):
    """(price, agreeing_depth, n_groups, group_chain_depths) or None.

    Within each issuer, a majority of its *configured* chains must quote and
    agree within AGREE of the issuer's (lower) median, else the issuer is out.
    Quarantined issuers (`exclude`) are left out. Issuers in the same custody
    group (`groups`: issuer -> group; default, each its own) vote as one: the
    group's price is the lower median of its issuers. Across groups: quorum,
    lower median, majority agreement."""
    iss = {i: v for i, v in issuer_prices(quotes, chains).items() if i not in exclude}
    if groups:
        g = {}
        for i, (p, ds) in iss.items():
            g.setdefault(groups.get(i, i), []).append((p, ds))
        iss = {k: (median([p for p, _ in v]), [d for _, ds in v for d in ds]) for k, v in g.items()}
    if len(iss) < QUORUM:
        return None
    m = median([p for p, _ in iss.values()])
    agree = {i: v for i, v in iss.items() if abs(v[0] / m - 1) <= AGREE}
    # v0.9: all but one custody group must agree. When custodians split, the
    # member is left unpriced rather than priced by whichever side is larger:
    # three failed custodians out of five, failing in every member at once,
    # otherwise looked like a broad move of B itself and moved the index 50%.
    if len(agree) < max(QUORUM, len(iss) - 1):
        return None
    depth = sum(sum(ds) for _, ds in agree.values())
    return m, depth, len(iss), {i: ds for i, (_, ds) in agree.items()}


def _component_price_v08(quotes, chains=CHAINS):
    """v0.8 version, kept for comparison in tests."""
    need = chains // 2 + 1
    by_issuer = {}
    for q in quotes:
        if q.proof_ok and q.price > 0:
            by_issuer.setdefault(q.issuer, {}).setdefault(q.chain, []).append(q)
    iss = {}
    for i, chs in by_issuer.items():
        per_chain = {c: (median([q.price for q in qs]), max(q.depth for q in qs)) for c, qs in chs.items()}
        if len(per_chain) < need:
            continue
        m_i = median([p for p, _ in per_chain.values()])
        ok = [(p, d) for p, d in per_chain.values() if abs(p / m_i - 1) <= AGREE]
        if len(ok) < need:
            continue
        iss[i] = (m_i, [d for _, d in ok])
    if len(iss) < QUORUM:
        return None
    m = median([p for p, _ in iss.values()])
    agree = {i: v for i, v in iss.items() if abs(v[0] / m - 1) <= AGREE}
    if 2 * len(agree) <= len(iss):
        return None
    depth = sum(sum(ds) for _, ds in agree.values())
    return m, depth, len(iss), {i: ds for i, (_, ds) in agree.items()}


def capped(weights: dict, cap: float = None) -> dict:
    """Renormalise to 1, then cap each at `cap` (default CAP) and redistribute (water-filling)."""
    CAPv = CAP if cap is None else cap
    w = {k: v for k, v in weights.items() if v > 0}
    tot = sum(w.values())
    w = {k: v / tot for k, v in w.items()}
    if CAPv * len(w) < 1:          # too few components to respect the cap: equal weights
        return {k: 1 / len(w) for k in w}
    fixed = {}
    while True:
        free = {k: v for k, v in w.items() if k not in fixed}
        room = 1 - CAPv * len(fixed)
        s = sum(free.values())
        over = [k for k, v in free.items() if v / s * room > CAPv + 1e-12]
        if not over:
            out = {k: v / s * room for k, v in free.items()}
            out.update({k: CAPv for k in fixed})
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


def basket_index(components, quotes, weights=None, cap=None, groups=None, exclude=None):
    """(index, info) or (None, info) in safe mode. `weights`/`cap` override the
    target weights and the per-member cap (used by the Bridge)."""
    byc = {}
    for q in quotes:
        byc.setdefault(q.component, []).append(q)
    live = {}
    for c in components:
        r = component_price(byc.get(c.name, []), groups=groups, exclude=(exclude or {}).get(c.name, frozenset()))
        if r is not None:
            live[c.name] = (c, r)
    tw = weights if weights is not None else {c.name: c.weight for c in components}
    target = capped(tw, cap)
    live = {k: v for k, v in live.items() if target.get(k, 0) > 0}   # zero-weight members carry no vote (code review 6)
    live_w = sum(target[k] for k in live)
    info = {"live": sorted(live), "live_weight": live_w}
    if live_w < MIN_LIVE or not live:
        return None, info
    w = capped({k: target[k] for k in live}, cap)
    rel = [log(r[0] / c.base) for c, r in live.values()]
    idx = exp(trimmed_mean(rel, [w[k] for k in live]))
    info["weights"] = w
    info["depth"] = {k: r[1] for k, (c, r) in live.items()}
    info["cheapest"] = {k: cheapest_majority_cost(r[3]) for k, (c, r) in live.items()}
    info["rel"] = {k: r[0] / c.base for k, (c, r) in live.items()}
    info["price"] = {k: r[0] for k, (c, r) in live.items()}
    return idx, info


def cheapest_majority_cost(issuer_chain_depths, chains=CHAINS):
    """Depth an attacker must move to control a component's median, counted
    the way the medians count: the shallowest majority of chains within each
    of the shallowest majority of issuers (finding 8: depth-weighted halves
    overstated the cost up to 833x)."""
    need_c = chains // 2 + 1
    costs = sorted(sum(sorted(ds)[:need_c]) for ds in issuer_chain_depths.values())
    n_iss = len(costs)
    return sum(costs[:n_iss // 2 + 1])


SAFETY = 2.0     # margin on action_scale's cost estimate (see tests)
JUMP = 0.01      # index move per epoch above which the move must be broad
BROAD = 0.75     # share of weight that must move with a large jump
MAXMOVE = 0.03   # a larger index move in one epoch is refused even when broad (then M-of-N confirms)


def guarded_index(prev, idx, prev_info=None, info=None):
    """Safe mode (None) on a large jump that is not broad.

    When B itself gains or loses value, every component's price in B moves
    together; manipulating or crashing a few components moves only those. So a
    jump above JUMP stands only if components holding BROAD of the weight moved
    the same way by at least half as much. Otherwise the epoch is safe mode."""
    if idx is None or prev is None:
        return idx
    D = log(idx / prev)
    if abs(D) <= JUMP:
        return idx
    if not prev_info or not info or "rel" not in prev_info:
        return None
    if abs(D) > MAXMOVE:      # v0.9.1 (reader review 7): broad or not, too big for one epoch
        return None
    w = info["weights"]
    imputed = set(info.get("imputed", ()))   # imputed members move with the rest by construction
    with_it = sum(w[k] for k in info["rel"] if k in prev_info["rel"] and k not in imputed
                  and log(info["rel"][k] / prev_info["rel"][k]) * D > 0
                  and abs(log(info["rel"][k] / prev_info["rel"][k])) >= abs(D) / 2)
    return idx if with_it >= BROAD else None


class Guard:
    """Jump guard with confirmation, so it cannot lock up.

    A large non-broad move is refused (safe mode). If the same new level then
    holds for CONFIRM consecutive epochs, it is accepted: without this, a
    released manipulation or a real lasting shift would keep the protocol in
    safe mode forever. Holding a manipulated level for CONFIRM epochs earns
    nothing (safe mode mints nothing) and costs the attacker every block.
    """
    CONFIRM = 3     # M: epochs, among the last N, at this level
    WINDOW = 5      # N
    TOL = 0.01

    def __init__(self):
        self.recent = []

    def check(self, prev_idx, idx, prev_info, info):
        """M of N, not M in a row: an attacker who nudges the index once every
        few epochs can no longer keep resetting the count (finding 6). To keep
        the protocol in safe mode he must hold false levels in most epochs."""
        if idx is None:
            return None
        self.recent = (self.recent + [idx])[-self.WINDOW:]
        if guarded_index(prev_idx, idx, prev_info, info) is not None:
            return idx
        if sum(1 for x in self.recent if abs(x / idx - 1) <= self.TOL) >= self.CONFIRM:
            return idx
        return None


class LevelsReader:
    """The levels index with periodic rebasing (red-team finding 5).

    The trimmed mean protects only while honest members sit close together
    relative to their bases; over years they drift apart, and a crash or a
    manipulation in less than a quarter of the weight could then move the
    index by several percent. Every REBASE epochs each member's base is reset
    to the median, over the last WINDOW live epochs, of its price divided by
    the index, so members start again close together and the level carries
    on. A rebase takes medians over many epochs, so a short manipulation does
    not enter it, and a member whose base was inflated by a long one sits in
    the trimmed tail once released, without moving the index.
    """
    REBASE = 0      # 0 = never. Rebasing (tested at 10) cut a one-epoch push on 18% of
                    # the weight to a 0.40% median move, but locked in a slow creep: 8% of
                    # the drift stayed 200 epochs after release. A locked-in drift costs the
                    # attacker nothing to keep, so Centaura does not rebase (open problem).
    WINDOW = 10
    CARRY = 3       # unused since v0.9.1: missing members are imputed, with no age limit
    Q_IN = 2        # an issuer off its member's price for this many epochs is quarantined
    Q_OUT = 5       # ... and readmitted after this many consecutive epochs back on it

    def __init__(self, components, groups=None):
        self.components = list(components)
        self.bases = {c.name: c.base for c in components}
        self.hist = []          # (prices, index) of accepted epochs
        self.n = 0
        self._cand = None
        self.last = {}          # name -> (price, level of the other members when last seen)
        self.level = 1.0        # chained median move of members live in consecutive commits
        self._lvl = 1.0
        self.groups = groups    # issuer -> custody group (None: each issuer its own group)
        self.quarantine = {}    # (component, issuer) -> True while quarantined
        self.streak = {}        # (component, issuer) -> (bad epochs, good epochs) in a row

    CONTINUITY = 0.05   # the majority must sit within 5% of the member's last accepted price

    def _track_custodians(self, byc):
        """Runs every epoch, accepted or not. An issuer is counted 'off' only
        while a strict majority of the member's issuers agree with each other
        AND that majority sits where the member last was: a custodian that
        breaks away is quarantined after Q_IN epochs, but a majority that
        suddenly jumped (several custodians failing together) can never push
        the honest minority out. Readmitted after Q_OUT epochs back on."""
        for c in self.components:
            k = c.name
            if k not in self.last:
                continue
            ip = issuer_prices(byc.get(k, []))
            if not ip:
                continue
            m = median([p for p, _ in ip.values()])
            maj = [p for p, _ in ip.values() if abs(p / m - 1) <= AGREE]
            steady = 2 * len(maj) > len(ip) and abs(median(maj) / self.last[k][0] - 1) <= self.CONTINUITY
            for i, (m_i, _) in ip.items():
                bad, good = self.streak.get((k, i), (0, 0))
                off = abs(m_i / m - 1) > AGREE
                if off and steady:
                    bad, good = bad + 1, 0
                elif not off:
                    bad, good = 0, good + 1
                self.streak[(k, i)] = (bad, good)
                if not self.quarantine.get((k, i)) and bad >= self.Q_IN:
                    self.quarantine[(k, i)] = True
                elif self.quarantine.get((k, i)) and good >= self.Q_OUT:
                    self.quarantine[(k, i)] = False

    def _excluded(self):
        out = {}
        for (c, i), q in self.quarantine.items():
            if q:
                out.setdefault(c, set()).add(i)
        return out

    def step(self, quotes):
        """v0.9.1 (reader reviews 2 and 3). A member that is missing is never
        dropped and the weights are never renormalised: it is imputed at its
        last accepted price times the median move of the members live now and
        then, with no age limit, so knocking members out cannot shift which
        members the trim keeps. Imputed members carry zero depth (action_scale
        counts them as attacker-controlled). Safe mode unless members genuinely
        priced this epoch hold MIN_LIVE of the weight: carried prices alone can
        no longer feed the protocol a frozen index."""
        comps = [Component(c.name, c.weight, self.bases[c.name]) for c in self.components]
        live = set()
        byc = {}
        for q in quotes:
            byc.setdefault(q.component, []).append(q)
        self._track_custodians(byc)
        excl = self._excluded()
        now = {}
        for c in self.components:
            r = component_price(byc.get(c.name, []), groups=self.groups,
                                exclude=excl.get(c.name, frozenset()))
            if r is not None:
                live.add(c.name)
                now[c.name] = r[0]
        target = capped({c.name: c.weight for c in self.components})
        live_w = sum(target[k] for k in live)
        self._live, self._byc = live, byc
        if live_w < MIN_LIVE:
            self._cand = None
            return None, {"live": sorted(live), "live_weight": live_w}
        # the level of 'everything else': chained through members live at the
        # last commit and now, so a member missing for many epochs is moved by
        # all the drift since it was last seen, not by one epoch's
        moves = [now[k] / self.last[k][0] for k in live if k in self.last and self.last[k][1] == self.level]
        lvl = self.level * (median(moves) if moves else 1.0)
        self._lvl = lvl
        extra, imputed = [], []
        for c in self.components:
            if c.name not in live and c.name in self.last:
                p = self.last[c.name][0] * lvl / self.last[c.name][1]
                extra += [Quote(c.name, f"~impute{i}", f"~impute{ch}", p, 0.0) for i in range(QUORUM) for ch in range(CHAINS)]
                imputed.append(c.name)
        qs = [q for q in quotes if q.component in live] + extra
        idx, info = basket_index(comps, qs, groups=self.groups, exclude=excl)
        if idx is not None:
            info["imputed"] = imputed
            info["live_weight"] = live_w
            # a member never seen and missing now cannot be imputed: it must not
            # silently leave the weights either
            if any(c.name not in live and c.name not in self.last for c in self.components) and self.last:
                self._cand = None
                return None, info
        self._cand = (idx, dict(info.get("price", {}))) if idx is not None else None
        return idx, info

    def commit(self):
        if not self._cand:
            return
        idx, prices = self._cand
        self.level = self._lvl
        for k, p in prices.items():
            if k in self._live:          # only genuinely priced members update their last price
                self.last[k] = (p, self.level)   # (price, level of the rest when seen)

        self.hist = (self.hist + [(prices, idx)])[-self.WINDOW:]
        self.n += 1
        if self.REBASE and self.n % self.REBASE == 0 and len(self.hist) >= self.WINDOW:
            for c in self.components:
                xs = [p[c.name] / i for p, i in self.hist if c.name in p]
                if len(xs) * 2 > self.WINDOW:
                    self.bases[c.name] = median(xs)


class ChainedReader:
    """REJECTED after the creep-and-release attack: kept for the record.

    A chain-linked trimmed index has memory: an attacker who pushes components
    up slowly (counted) and releases them in one jump (trimmed) leaves part of
    the drift in the index for good. Centaura steers on the levels reader instead.""

    Each epoch's change is the weighted trimmed mean of the components' own
    price changes since the last live epoch, over components live in both.
    A member that drifts for years (a chronic depreciator) or jumps for a day
    falls in the trimmed tails each day, instead of being judged against a
    genesis level. step() proposes; commit() accepts once the guard passes.
    """

    def __init__(self, components):
        self.components = components
        self.idx = 1.0
        self.prices = None
        self._cand = None

    def step(self, quotes):
        byc = {}
        for q in quotes:
            byc.setdefault(q.component, []).append(q)
        live = {}
        for c in self.components:
            r = component_price(byc.get(c.name, []))
            if r is not None:
                live[c.name] = r
        target = capped({c.name: c.weight for c in self.components})
        info = {"live": sorted(live), "live_weight": sum(target[k] for k in live)}
        if info["live_weight"] < MIN_LIVE:
            self._cand = None
            return None, info
        prices = {k: r[0] for k, r in live.items()}
        info["depth"] = {k: r[1] for k, r in live.items()}
        if self.prices is None:
            self._cand = (1.0, prices)
            info["weights"] = capped({k: target[k] for k in live})
            info["rel"] = dict(prices)
            return self.idx, info
        common = [k for k in prices if k in self.prices]
        if sum(target[k] for k in common) < MIN_LIVE:
            self._cand = None
            return None, info
        w = capped({k: target[k] for k in common})
        d = trimmed_mean([log(prices[k] / self.prices[k]) for k in common], [w[k] for k in common])
        new = self.idx * exp(d)
        merged = dict(self.prices); merged.update(prices)
        self._cand = (new, merged)
        info["weights"] = w
        info["rel"] = {k: prices[k] for k in common}
        info["prev_rel"] = {k: self.prices[k] for k in common}
        return new, info

    def commit(self):
        if self._cand:
            self.idx, self.prices = self._cand


def close_epoch_basket(st, components, quotes, prev, exits_cap_value=None, reader=None, guard=None):
    """Close one Centaura epoch with the basket as the unit.

    Quotes are B per unit of each component, so B's price in basket units is
    1 / index. Safe mode (no quorum, jump, stale auction) mints nothing, exactly
    as in close_epoch_anchored. When exits_cap_value is given, the stabilizer's
    daily caps are scaled by action_scale. `prev` is the (index, info) of the
    last live epoch, or None. Returns (record, (index, info) or None).
    """
    from centaura.protocol import UNIT
    if reader is not None:
        idx, info = reader.step(quotes)
        pinfo = {"rel": info.get("prev_rel", {})} if isinstance(reader, ChainedReader) and prev else (prev[1] if prev else None)
        if not isinstance(reader, ChainedReader) and prev and "price" in prev[1]:
            # compare like with like: the guard reads price ratios, which do not depend on bases
            pinfo = {"rel": prev[1]["price"]}
            info = dict(info); info["rel"] = info.get("price", {})
    else:
        idx, info = basket_index(components, quotes)
        pinfo = prev[1] if prev else None
    if guard is not None:
        idx = guard.check(prev[0] if prev else None, idx, pinfo, info)
    else:
        idx = guarded_index(prev[0] if prev else None, idx, pinfo, info)
    import math
    if idx is not None and not (math.isfinite(idx) and 1e-9 < idx < 1e9):
        idx = None                           # validated before anything changes (code review 6)
    if exits_cap_value is None:
        # v0.9.1 (reader review 6): scaling is on by default, sized to the
        # stabilizer's own daily S-mint capacity at the reference price
        ref = st.reference_price()
        # (in whole B, the unit of Quote.depth)
        exits_cap_value = float(st.s_day_start * st.p.g_ppm_per_day // 10**6 * ref) / UNIT if ref > 0 else 0.0
    pi = st.run_auction()                    # first: this epoch's trade (or not) counts
    if idx is None or st.epochs_since_trade >= st.p.stale_epochs:
        rec = st._close_safe(pi, "safe mode")
        rec["basket"] = None
        return rec, None
    scale = action_scale(info, exits_cap_value) if exits_cap_value else 1.0
    if not exits_cap_value:
        scale = 1.0
    saved = (st.p.g_ppm_per_day, st.p.e_ppm_per_day)
    object.__setattr__(st.p, "g_ppm_per_day", int(saved[0] * scale))
    object.__setattr__(st.p, "e_ppm_per_day", int(saved[1] * scale))
    try:
        from fractions import Fraction
        rec = st._close_live(pi, Fraction(UNIT) / Fraction(idx))
    finally:
        object.__setattr__(st.p, "g_ppm_per_day", saved[0])
        object.__setattr__(st.p, "e_ppm_per_day", saved[1])
    rec.update(basket=idx, anchor=idx, action_scale=scale)
    if reader is not None:
        reader.commit()
    return rec, (idx, info)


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
        a_k = blocks_per_epoch * info.get("cheapest", {}).get(k, dep[k] / 2) / 8
        a += a_k
        got += w[k]
        if got > TRIM:
            break
    a /= got ** 2
    # v0.9.1 (reader review 6): the broad push. Moving members that hold
    # 1 - TRIM of the weight by D each moves the trimmed mean by D, and the
    # guard accepts it at once as a move of B itself. Its cost is the sum of
    # those members' costs at D; the attacker takes whichever is cheaper.
    order_b = sorted(w, key=lambda k: info.get("cheapest", {}).get(k, dep[k] / 2) / max(w[k], 1e-12))
    a_b, got_b = 0.0, 0.0
    for k in order_b:
        a_b += blocks_per_epoch * info.get("cheapest", {}).get(k, dep[k] / 2) / 8
        got_b += w[k]
        if got_b >= 1 - TRIM:
            break
    a = min(a, a_b)
    a /= SAFETY          # calibrated by simulation: the closed form overstates the attacker's cost ~1.5x
    allowed = 4 * a * max_profit_share
    return min(1.0, allowed / exits_cap_value) if exits_cap_value > 0 else 1.0


class Bridge:
    """From a reference currency to the full basket, with no vote and no jump.

    Each member's weight is its final weight times its eligibility, the share of
    the required depth its agreeing markets reach (capped at 1). The deepest
    member takes the remaining weight and is exempt from the cap until others
    are deep enough. Weights move at most STEP per epoch, and the index is
    chain-linked: when weights change, a multiplier keeps its level continuous.
    """
    STEP = 0.001

    def __init__(self, components, d_req):
        self.components, self.d_req = components, d_req
        self.final = {c.name: c.weight for c in components}
        self.w = None
        self.k = 1.0
        self.last = None
        self.last_quotes = None

    def _target(self, depths):
        deepest = max(depths, key=depths.get)
        t = {k: self.final[k] * min(1.0, depths.get(k, 0.0) / self.d_req)
             for k in self.final if k != deepest}
        t[deepest] = 1.0 - sum(t.values())
        return t

    def index(self, quotes):
        byc = {}
        for q in quotes:
            byc.setdefault(q.component, []).append(q)
        depths = {}
        for c in self.components:
            r = component_price(byc.get(c.name, []))
            depths[c.name] = r[1] if r else 0.0
        t = self._target(depths)
        if self.w is None:
            new = t
        else:
            new = {k: self.w[k] + max(-self.STEP, min(self.STEP, t[k] - self.w[k])) for k in t}
            s = sum(new.values()); new = {k: v / s for k, v in new.items()}
        cap = max(CAP, max(new.values()))
        if self.w is not None and new != self.w and self.last is not None:
            raw_prev, _ = basket_index(self.components, self.last_quotes, new, cap)
            if raw_prev:
                self.k = self.last / raw_prev        # chain-link at the change
        raw, info = basket_index(self.components, quotes, new, cap)
        self.w = new
        if raw is None:
            return None, info
        idx = self.k * raw
        self.last, self.last_quotes = idx, quotes
        info["bridge_weights"] = new
        return idx, info
