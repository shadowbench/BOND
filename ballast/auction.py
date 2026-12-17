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


def clear(buys, sells, anchor):
    """buys: list of (who, q, limit); sells: list of (who, s, limit).
    anchor: tie-break price (the protocol's reference price).
    Returns (price or None, fills) with fills[who] = (dB, dS): what the trade
    adds to the account (escrow is returned separately by the caller)."""
    from bisect import bisect_left, bisect_right
    last_price = anchor
    bl = sorted((Fr(l), q) for _, q, l in buys)
    sl = sorted((Fr(l), s) for _, s, l in sells)
    b_lim = [l for l, _ in bl]
    s_lim = [l for l, _ in sl]
    b_suf = [0] * (len(bl) + 1)                 # b_suf[i] = sum q of bl[i:]
    for i in range(len(bl) - 1, -1, -1):
        b_suf[i] = b_suf[i + 1] + bl[i][1]
    s_pre = [0] * (len(sl) + 1)                 # s_pre[i] = sum s of sl[:i]
    for i, (_, x) in enumerate(sl):
        s_pre[i + 1] = s_pre[i] + x
    cands = sorted(set(b_lim) | set(s_lim))
    best = None
    for pi in cands:
        if pi <= 0:
            continue
        dem = b_suf[bisect_left(b_lim, pi)]     # buyers with limit >= pi
        sup = s_pre[bisect_right(s_lim, pi)]    # sellers with limit <= pi
        vol = min(dem, sup)
        if vol <= 0:
            continue
        dist = abs(pi - last_price) if last_price else Fr(0)
        key = (vol, -dist, -abs(dem - sup), -pi)
        if best is None or key > best[0]:
            best = (key, pi, dem, sup)
    if best is None:
        return None, {}
    _, pi, dem, sup = best
    vol = min(dem, sup)
    fills = {}

    def add(who, db, ds):
        a, b = fills.get(who, (0, 0))
        fills[who] = (a + db, b + ds)

    T_S = T_B = 0
    for who, q, l in buys:                     # buyers receive S, pay pi each
        if l >= pi:
            s_i = q * vol // dem               # floor
            if s_i:
                b_i = _ceil(s_i * pi)
                add(who, -b_i, s_i)
                T_S += s_i
                T_B += b_i
    elig = [(who, s) for who, s, l in sells if l <= pi]
    zi = sum(s for _, s in elig)
    given = [(who, min(s, _ceil(Fr(s) * T_S / zi)) if T_S else 0) for who, s in elig]
    G = sum(x for _, x in given)
    for who, s_j in given:                     # sellers give S pro rata (rounded up)
        if s_j:                                # and get pi each, rounded down
            add(who, min(T_B * s_j // G, int(s_j * pi)), -s_j)
    return pi, fills
