# Bond

A peer-to-peer global unit of account: money with no issuer, no collateral and no
national reference, held stable by a stabilizer that gives no one an advantage for
running first.

One B is worth one basket of many currencies and commodities, with no member above
20% of the weight. The basket's price is read only from proven on-chain markets, where
a false price is an offer anyone can take. A share token, S, absorbs gains and losses.

**Status:** research prototype, version 0.8. Not audited, not deployed. Reviewed by one
independent adversarial pass (`redteam/`); every finding was fixed or is stated as open.

## Code

| Path | What it is |
| --- | --- |
| `bond/protocol.py` | Reference state machine: two tokens, daily epochs, pro-rata exits paid at each epoch's reference price, S minting capped at 2% a day, B expansion capped at 2% a day, fee refunds split between payer and payee, reserve buyback, safe mode |
| `bond/auction.py` | Uniform-price batch auction that prices S inside the protocol; O(n log n) clearing |
| `bond/basket.py` | Basket reader: per-issuer and per-chain lower medians with majority agreement, 20% cap, trimmed mean, broad-move guard with M-of-N confirmation, thin-market scaling, bridge from the dollar |
| `bond/anchor.py` | Older single-currency anchor (median of issuer medians), kept for the dollar-anchored mode |
| `tests/` | Property tests, soak tests and the differential test against the Rust port |
| `redteam/` | The independent review's exploit scripts (`f*.py`, against v0.7) and their reruns on v0.8 (`v8_*.py`) |

## Run

```
python3 -m tests.test_guarantees   # conservation, caps, fairness, no wash profit, payout timing
python3 -m tests.test_auction      # auction limits, order independence, manipulation
python3 -m tests.test_anchor       # dollar anchor, quorum, safe mode, stale auction
python3 -m tests.test_soak         # whole system, 12,000 random adversarial epochs
python3 -m tests.test_basket       # basket reader in the protocol: soak and a bank run in a crisis
python3 redteam/fuzz_invariants.py # the reviewer's invariant fuzzer
```

Results of the last run are in `results_*.txt`. The Rust port, running on the Proxima
testnet, is checked against this reference with `tests/difftest.py`: 30,000 epoch closes
over 100 random worlds, identical.

## Open problems

- Custody: every tokenized basket member depends on custodians.
- Depth: safety needs deep on-chain markets for non-dollar assets, most of which are thin today.
- Dispersion against memory: a trimmed mean protects best when members sit close together, and
  resetting their bases keeps them close but lets a slow manipulation lock in. Bond does not reset.
- A thin market for S can be walked slowly, at a cost that depends on honest depth.
- Purchasing power: a basket of currencies inherits its members' inflation; gold helps but does not
  guarantee it.

No warranty. Research code only.
