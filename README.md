# Ballast

Money with no issuer and no collateral that cannot die of panic.

- `ballast/protocol.py`: reference state machine, v0.2 (two tokens, daily epochs, episode settlement with vesting,
  pro-rata exits, S mint capped at 2%/day, fee refunds capped at fees paid).
- `tests/test_guarantees.py`: property tests of the eight guarantees on 100-300 random
  adversarial runs each. Results in `results_guarantees.txt`.
- `terra_vs_windows.png`: stylized Terra-sized shock, Terra rules vs ours.

Run the tests: `python3 -m tests.test_guarantees`

Status: research prototype. The price feed (anchor) is still an external input.
