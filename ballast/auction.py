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
  min(D, Z); of those, the one closest to the last price, then the one with
  the smallest imbalance, then the lower. Everyone trades at that price; the
  long side is filled pro rata. Arrival order plays no part. Anchoring ties
  to the last price stops a large order at an absurd limit from dragging the
  price across an interval where volume does not change.

Exact rational arithmetic; credits round down; dust goes to the protocol.
"""
from __future__ import annotations
from fractions import Fraction as Fr


def _ceil(x: Fr) -> int:
    return -(-x.numerator // x.denominator)


def clear(buys, sells, last_price):
    """buys: list of (who, q, limit); sells: list of (who, s, limit).
    Returns (price or None, fills) with fills[who] = (dB, dS): what the trade
    adds to the account (escrow is returned separately by the caller)."""
    cands = sorted({Fr(l) for _, _, l in buys} | {Fr(l) for _, _, l in sells})
    best = None
    for pi in cands:
        if pi <= 0:
            continue
        dem = sum(q for _, q, l in buys if l >= pi)
        sup = sum(s for _, s, l in sells if l <= pi)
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
