"""F8: anchor.py. (a) duplicates per (chain, issuer) are dropped by ARRIVAL ORDER, ignoring `source`:
a thin, manipulated pool on the same chain/issuer submitted first replaces the deep one. (b) Like F4, the
per-issuer median over an even number of chains is a midpoint with no agreement check."""
from common import *
from centaura.anchor import Reading, anchor_price
F = Fr
def R(src, iss, ch, p): return Reading(src, iss, ch, F(p), True)
honest = [R(f"{c}:B/{i}", i, c, 1) for i in ("USDC", "USDT", "DAI") for c in ("eth", "arb", "sol")]
print("honest:", anchor_price(honest))
# (a) attacker's thin pools on two chains of every issuer, submitted first
thin = [R(f"{c}:B/{i}-thinpool", i, c, F(130, 100)) for i in ("USDC", "USDT", "DAI") for c in ("eth", "arb")]
print("thin pools on 2 of 3 chains submitted first:", anchor_price(thin + honest))
print("same readings, honest first:              ", anchor_price(honest + thin))
# (b) one chain down, one thin pool per issuer
down = [r for r in honest if r.chain != "sol"]
thin1 = [R(f"eth:B/{i}-thinpool", i, "eth", F(150, 100)) for i in ("USDC", "USDT", "DAI")]
print("sol down + thin pool first on eth:          ", anchor_price(thin1 + down))
