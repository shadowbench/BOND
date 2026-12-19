"""The anchor: the price of B in the reference unit (REF, e.g. one dollar),
read from proven markets instead of reported by anyone.

No blockchain can verify an off-chain fact by itself; "what a dollar is" is
one. Centaura shrinks that trust as far as it goes:

  * Sources are markets where B trades against a dollar token, each on some
    public chain. Each reading arrives with a proof (a light-client or storage
    proof of the market's time-weighted price). A reading whose proof does
    not verify is dropped. Nobody can submit a number; only prove a state.
  * Sources differ in chain and in dollar issuer, so no single chain, issuer
    or market decides.
  * The anchor is a median of medians: within each dollar issuer, the median
    across chains; then the median across issuers, one vote each. While most
    issuers keep their peg, and within each issuer most chains are honest,
    the anchor lies between honest readings, whatever the rest report.
  * Safe mode: with fewer than QUORUM issuers with verified readings, or when no
    majority of issuers lies within MAX_SPREAD of the median, there is no anchor that
    epoch and the protocol mints nothing.

What this does not remove: trust that a majority of the chosen chains keep
consensus, and that a majority of the dollar issuers keep their own peg.
"""
from __future__ import annotations
from dataclasses import dataclass
from fractions import Fraction

QUORUM = 3
MAX_SPREAD = Fraction(2, 100)     # a majority of issuers must lie within 2% of the median


@dataclass(frozen=True)
class Reading:
    source: str        # e.g. "ethereum:B/USDC" -- chain and dollar issuer
    issuer: str        # the dollar token's issuer, e.g. "USDC"
    chain: str
    price: Fraction    # B in REF, time-weighted over the epoch
    proof_ok: bool     # did its light-client / storage proof verify?


def _median(xs):
    """Lower median: with an even count, one of the values, never a midpoint,
    so two readings (one honest, one lying) cannot land halfway (finding 9)."""
    xs = sorted(xs)
    return xs[(len(xs) - 1) // 2]


def anchor_price(readings, quorum=QUORUM, max_spread=MAX_SPREAD):
    """Return (price, reason). price is None in safe mode.

    Two levels, so that neither one chain nor one issuer can decide:
    within each dollar issuer, the median across chains; then the median
    across issuers, one vote each. A broken chain is outvoted inside every
    issuer it hosts; a broken issuer is one vote among several."""
    per_src = {}
    for r in readings:
        if not r.proof_ok or r.price <= 0:
            continue                     # unproven
        per_src.setdefault((r.chain, r.issuer), []).append(Fraction(r.price))
    per_issuer = {}
    for (chain, issuer), ps in per_src.items():
        # several readings for one (chain, issuer): their median, not whichever
        # arrived first, so a thin pool submitted early cannot replace a deep one
        per_issuer.setdefault(issuer, []).append(_median(ps))
    votes = []
    for ps in per_issuer.values():
        m = _median(ps)
        # within an issuer, a majority of its chains must agree with its median
        if 2 * sum(1 for x in ps if abs(x - m) <= max_spread * m) > len(ps):
            votes.append(m)
    votes = sorted(votes)
    if len(votes) < quorum:
        return None, f"safe mode: {len(votes)} issuers with verified readings < quorum {quorum}"

    med = _median(votes)
    agree = sum(1 for v in votes if abs(v - med) <= max_spread * med)
    if 2 * agree <= len(votes):          # no majority of issuers agrees with the median
        return None, f"safe mode: only {agree} of {len(votes)} issuers within {float(max_spread):.0%} of the median"
    return med, "ok"
