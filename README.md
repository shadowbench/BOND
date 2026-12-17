# Bond

Money with no issuer and no collateral that cannot die of panic.

- `ballast/anchor.py`: the anchor (v0.5): median of issuer medians over proven market readings, with safe mode.
- `ballast/auction.py`: uniform-price batch auction that prices S inside the protocol (v0.3).
- `ballast/protocol.py`: reference state machine, v0.3 (two tokens, daily epochs, episode settlement with vesting,
  pro-rata exits, S mint capped at 2%/day, fee refunds capped at fees paid).
- `tests/test_guarantees.py`: property tests of the eight guarantees on 100-300 random
  adversarial runs each. Results in `results_guarantees.txt`.
- `terra_vs_windows.png`: stylized Terra-sized shock, Terra rules vs ours.

Run the tests: `python3 -m tests.test_guarantees`

Tests: `python3 -m tests.test_guarantees` , `python3 -m tests.test_auction`, `python3 -m tests.test_anchor` and `python3 -m tests.test_soak` (whole system, 12,000 random epochs).

Status: research prototype. Only the price of B against the reference unit still comes from outside.
