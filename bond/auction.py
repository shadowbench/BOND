"""Uniform-price batch auction between B and S, run once per epoch.

It replaces the external S price feed: the protocol reads the price of S
from trades that actually happened inside it. Only B's price against REF
still comes from outside.

Orders (escrowed when submitted)
  buy  S: up to q S, paying at most `limit` B per S (escrow ceil(q*limit) B)
  sell S: up to s S, receiving at least `limit` B per S

Clearing
  Demand D(pi) = sum q over buyers with limit >= pi (falls as pi rises);
  supply  Z(pi) = sum s over sellers with limit <= pi (rises with pi).
  Among candidate prices (every limit), take those with the largest volume
  min(D, Z); of those, the one closest to the anchor, then the one with the
  smallest imbalance, then the lower. Everyone trades at that price; the
  long side is filled pro rata. Arrival order plays no part. The anchor is
  the protocol's smoothed reference price, not the last trade: anchoring ties
  to the last trade let one self-cross at an absurd price set the next
  epoch's tie-break and hold itself in place (red-team finding 2).

  Demand and supply at every candidate come from sorted cumulative sums, so
  clearing takes O(n log n) and junk orders cannot stall it (finding 10).

Exact rational arithmetic; credits round down; dust goes to the protocol.
"""
from __future__ import annotations
from fractions import Fraction as Fr


def _ceil(x: Fr) -> int:
    return -(-x.numerator // x.denominator)


def _alloc(total, weights):
    """Split integer `total` in proportion to integer `weights`: floor, then the
    largest remainders get one more, so the parts sum to `total` exactly."""
    W = sum(weights)
    if not W or not total:
        return [0] * len(weights)
    base = [total * w // W for w in weights]
    rem = sorted(range(len(weights)), key=lambda k: (-(total * weights[k] % W), k))
    for k in rem[: total - sum(base)]:
        base[k] += 1
    return base


def clear(buys, sells, anchor, detail=False):
    """buys: list of (who, q, limit); sells: list of (who, s, limit).
    anchor: the protocol's reference price.
    Returns (price or None, fills) with fills[who] = (dB, dS): what the trade
    adds to the account (escrow is returned separately by the caller); with
    detail=True also the S each sell order gave, in order (0 if not eligible).

    v0.9 price choice: the largest volume; then the smallest imbalance; then
    the remaining price closest to the anchor (the anchor clamped into the
    range, as call auctions on exchanges do). v0.8 broke ties toward the
    anchor before imbalance, so with marketable orders the auction echoed a
    lagging reference. A median of the range was tried and rejected: one
    absurd limit becomes an end of the range and drags the median (an
    attacker's 0.001x sell order then set the price). Sellers give exactly what buyers receive (largest remainder)
    and are paid the clearing price per S, rounded down: nobody trades beyond
    their limit."""
    from bisect import bisect_left, bisect_right
    bl = sorted((Fr(l), q) for _, q, l in buys)
    sl = sorted((Fr(l), s) for _, s, l in sells)
    b_lim = [l for l, _ in bl]
    s_lim = [l for l, _ in sl]
    b_suf = [0] * (len(bl) + 1)
    for i in range(len(bl) - 1, -1, -1):
        b_suf[i] = b_suf[i + 1] + bl[i][1]
    s_pre = [0] * (len(sl) + 1)
    for i, (_, x) in enumerate(sl):
        s_pre[i + 1] = s_pre[i] + x
    cands = sorted(set(b_lim) | set(s_lim))
    scored = []
    for pi in cands:
        if pi <= 0:
            continue
        dem = b_suf[bisect_left(b_lim, pi)]
        sup = s_pre[bisect_right(s_lim, pi)]
        vol = min(dem, sup)
        if vol > 0:
            scored.append((vol, abs(dem - sup), pi, dem, sup))
    if not scored:
        return (None, {}, [0] * len(sells)) if detail else (None, {})
    vmax = max(x[0] for x in scored)
    top = [x for x in scored if x[0] == vmax]
    imin = min(x[1] for x in top)
    top = sorted([x for x in top if x[1] == imin], key=lambda x: x[2])
    if anchor:
        _, _, pi, dem, sup = min(top, key=lambda x: (abs(x[2] - anchor), x[2]))
    else:
        _, _, pi, dem, sup = top[(len(top) - 1) // 2]
    vol = min(dem, sup)
    fills = {}

    def add(who, db, ds):
        a, b = fills.get(who, (0, 0))
        fills[who] = (a + db, b + ds)

    T_S = 0
    for who, q, l in buys:                     # buyers receive S, pay pi each (rounded up)
        if l >= pi:
            s_i = q * vol // dem
            if s_i and _ceil(s_i * pi) > s_i * Fr(l):      # never pay above the limit (code review 9):
                s_i -= s_i % pi.denominator               # whole micro-B: s_i * pi is then exact
            if s_i:
                add(who, -_ceil(s_i * pi), s_i)
                T_S += s_i
    if not T_S:                                # nothing actually changes hands (code review 3)
        return (None, {}, [0] * len(sells)) if detail else (None, {})
    idx = [k for k, (_, s, l) in enumerate(sells) if l <= pi]
    parts = _alloc(T_S, [sells[k][1] for k in idx])
    given = [0] * len(sells)
    for k, s_j in zip(idx, parts):             # sellers give exactly T_S in total
        if s_j:
            who = sells[k][0]
            add(who, int(s_j * pi), -s_j)      # paid pi per S, rounded down
            given[k] = s_j
    return (pi, fills, given) if detail else (pi, fills)
