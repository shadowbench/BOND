# Centaura

A peer-to-peer global unit of account: money with no issuer, no collateral and no
national reference, held stable by a stabilizer that gives no one an advantage for
running first.

One B is worth one basket of many currencies and commodities, with no member above
20% of the weight. The basket's price is read only from proven on-chain markets, where
a false price is an offer anyone can take. A share token, S, absorbs gains and losses.

**Status:** research prototype, version 0.9. Not audited, not deployed. Reviewed by two
rounds of independent adversarial review (one reviewer on v0.7, four on v0.8); every
finding was fixed or is stated as open.

## Code

| Path | What it is |
| --- | --- |
| `centaura/protocol.py` | Reference state machine: two tokens, daily epochs; exits are claims paid in 30 daily tranches at each day's price; S minting and B expansion capped at 2% a day; entries capped by the epoch's own price and a 30-price median; a counted-trade floor; fee refunds split between payer and payee; an organic-first buyback; safe mode |
| `centaura/auction.py` | Uniform-price batch auction: largest volume, smallest imbalance, then nearest the reference; exact largest-remainder fills; O(n log n) |
| `centaura/basket.py` | Basket reader: one market per issuer and chain, custody groups voting once, all-but-one agreement, 20% cap, imputation of missing members (never renormalised), trimmed mean, guard with a 3% move cap and M-of-N confirmation, thin-market scaling on by default; the bridge is experimental and not used by the stabilizer |
| `centaura/anchor.py` | Older single-currency anchor (median of issuer medians), kept for the dollar-anchored mode |
| `tests/` | Property tests, a Hypothesis state machine, soak tests, custody tests, regression tests for both reviews, a parameter sweep and the differential test against the Rust port |
| `formal/` | TLA+ model of the guard's confirmation rule, checked with TLC |
| `redteam/` | The first review's exploit scripts (`f*.py`, against v0.7) and their reruns on v0.8 (`v8_*.py`) |

## Run

```
python3 -m tests.test_guarantees   # conservation, caps, fairness, no wash profit, own-price tranches
python3 -m tests.test_auction      # auction limits, order independence, manipulation, walk-down
python3 -m tests.test_anchor       # dollar anchor, quorum, safe mode, stale auction
python3 -m tests.test_soak         # whole system, 12,000 random adversarial epochs
python3 -m tests.test_basket       # basket reader in the protocol: soak and a bank run in a crisis
python3 -m tests.test_custody      # custodians failing together
python3 -m tests.test_redteam2     # the second review's attacks, each in its smallest form
python3 -m tests.test_stateful     # 3,000 generated action sequences, eight invariants
python3 -m tests.sweep_params      # sensitivity of every guarantee to the thresholds
```

Results of the last run are in `results_*.txt`. The Rust port, running on the Proxima
testnet, is checked against this reference with `tests/difftest.py`: 30,000 epoch closes
over 250 random worlds, identical.

## Open problems

- Custody: every tokenized basket member depends on custodians; tokenized gold sits with two.
- Depth: non-dollar on-chain markets are under 1% of stablecoins today, so the bridge would start in dollars.
- Centaura needs S to trade at least 0.1% of its value per epoch; below that it pauses.
- Walking the price of S up to enter at it still pays when honest asks are very thin (0.05% of S per epoch).
- In a sudden crash early exit tranches are paid below fair value while the reference catches up.
- Dispersion against memory: Centaura does not reset bases, so honest members drift apart over years.
- Purchasing power: a basket of currencies inherits its members' inflation; gold helps but does not
  guarantee it.

No warranty. Research code only.
