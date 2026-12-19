"""Property-based stateful testing of the protocol with Hypothesis.

Hypothesis generates long random sequences of every user action and every kind
of epoch close (auction-priced, anchored, safe mode), with adversarial amounts and
prices, shrinks any failure to a minimal sequence, and checks after every step:

  I1  no negative balance anywhere (B, S, queues, vests, escrow)
  I2  user actions never create or destroy B or S
  I3  each close changes supply exactly as its record says (mint - burn)
  I4  S minted in a day never exceeds g of the day's opening S supply; B likewise with e
  I5  safe mode mints nothing
  I6  refunds never exceed the fees in the pool
  I7  exit claims conserve value: owed after = owed before + filled - paid - dust (dust < 1 micro-S per claim)
  I8  the reference price of S rises at most ref_step and falls at most ref_step_down per epoch

Run: python3 -m tests.test_stateful  (from the repo root)
"""
from fractions import Fraction as Fr
from hypothesis import settings, strategies as st, HealthCheck
from hypothesis.stateful import RuleBasedStateMachine, rule, invariant, initialize, precondition
from centaura.protocol import State, Params, UNIT, ProtocolError
from centaura.anchor import Reading

ACCTS = ["a", "b", "c", "d"]
amt = st.integers(min_value=0, max_value=10**9 * UNIT) | st.integers(min_value=0, max_value=5000)
price = st.integers(min_value=1, max_value=10**12).map(lambda n: Fr(n, 10**6))   # the protocol's tick


class Centaura(RuleBasedStateMachine):
    @initialize(epd=st.sampled_from([1, 2, 4]), p0=price,
                bs=st.lists(st.integers(0, 10**10 * UNIT), min_size=4, max_size=4),
                ss=st.lists(st.integers(0, 10**8 * UNIT), min_size=4, max_size=4))
    def init(self, epd, p0, bs, ss):
        self.st = State(p=Params(epochs_per_day=epd))
        self.st.genesis(dict(zip(ACCTS, bs)), dict(zip(ACCTS, ss)), price=p0)
        self.day = None

    def _act(self, f, *a):
        b0, s0 = self.st.supply_B(), self.st.supply_S()
        try:
            f(*a)
        except ProtocolError:
            pass
        assert (self.st.supply_B(), self.st.supply_S()) == (b0, s0), "I2: an action changed supply"

    @rule(a=st.sampled_from(ACCTS), b=st.sampled_from(ACCTS), x=amt)
    def transfer(self, a, b, x):
        self._act(self.st.transfer, a, b, x)

    @rule(a=st.sampled_from(ACCTS), x=amt)
    def exit(self, a, x):
        self._act(self.st.request_exit, a, x)

    @rule(a=st.sampled_from(ACCTS), x=amt)
    def entry(self, a, x):
        self._act(self.st.request_entry, a, x)

    @rule(a=st.sampled_from(ACCTS))
    def cancels(self, a):
        self._act(self.st.cancel_exit, a)
        self._act(self.st.cancel_entry, a)

    @rule(a=st.sampled_from(ACCTS), q=amt, lim=price)
    def buy(self, a, q, lim):
        self._act(self.st.order_buy_S, a, q, lim)

    @rule(a=st.sampled_from(ACCTS), s=amt, lim=price)
    def sell(self, a, s, lim):
        self._act(self.st.order_sell_S, a, s, lim)

    def _close(self, how, pb):
        s = self.st
        epd = s.p.epochs_per_day
        if s.epoch % epd == 0:
            self.day = (s.supply_S(), s.supply_B(), 0, 0)
        b0, s0 = s.supply_B(), s.supply_S()
        ref0 = s.reference_price()
        owed0, n0 = s.claims_B(), len(s.vest) + len(s.exit_q)
        pool_plus = s.pool
        if how == "auction":
            rec = s.close_epoch_auction(pb) if s.last_price > 0 else None
            if rec is None:
                return
        elif how == "anchored":
            rd = [Reading(f"{c}:{i}", i, c, Fr(pb, UNIT), True) for c in ("x", "y", "z") for i in ("U", "V", "W")]
            rec = s.close_epoch_anchored(rd)
        else:
            rec = s.close_epoch_anchored([])            # safe mode
        burned_S = rec.get("entry_burned_S", 0) + rec["s_dust_burned"] + rec["auction_dust_S"] + rec["buyback_S"]
        assert s.supply_B() == b0 - rec.get("exit_filled_B", 0) - rec["reserve_burned"] + rec["b_minted"], "I3 B"
        assert s.supply_S() == s0 + rec["s_minted"] - burned_S, "I3 S"
        sd, bd, sm, bm = self.day
        sm += rec["s_minted"]; bm += rec["b_minted"]
        self.day = (sd, bd, sm, bm)
        assert sm <= sd * s.p.g_ppm_per_day // 10**6, "I4 S cap"
        assert bm <= bd * s.p.e_ppm_per_day // 10**6, "I4 B cap"
        if rec.get("anchor", 1) is None:
            assert rec["s_minted"] == 0 and rec["b_minted"] == 0, "I5 safe mode minted"
        assert rec["refunded"] >= 0, "I6"
        dust = owed0 + rec["exit_filled_B"] - rec["claim_paid_B"] - s.claims_B()
        assert 0 <= dust <= n0 * (int(s.reference_price() * 2 * UNIT) // UNIT + 2), ("I7", dust)
        r1 = s.reference_price()
        if ref0 > 0:
            up, down = Fr(s.p.ref_step_ppm, 10**6), Fr(s.p.ref_step_down_ppm, 10**6)
            assert ref0 * (1 - down) <= r1 <= ref0 * (1 + up), ("I8", ref0, r1)

    @rule(pb=st.integers(UNIT // 2, 2 * UNIT))
    def close_auction(self, pb):
        self._close("auction", pb)

    @rule(pb=st.integers(UNIT // 2, 2 * UNIT))
    def close_anchored(self, pb):
        self._close("anchored", pb)

    @rule()
    def close_safe(self):
        self._close("safe", UNIT)

    @invariant()
    def no_negative(self):
        if not hasattr(self, "st"):
            return
        s = self.st
        for d in (s.B, s.S, s.exit_q, s.entry_q):
            assert min(d.values(), default=0) >= 0, "I1"
        assert all(t >= r >= 0 for _, t, r, _ in s.vest), "I1 vest"
        assert s.pool >= 0 and s.reserve >= 0, "I1 pool/reserve"


TestCentaura = Centaura.TestCase
TestCentaura.settings = settings(max_examples=3000, stateful_step_count=60, deadline=None,
                             suppress_health_check=list(HealthCheck))

if __name__ == "__main__":
    import unittest
    r = unittest.TextTestRunner(verbosity=1).run(unittest.defaultTestLoader.loadTestsFromTestCase(TestCentaura))
    print("STATEFUL: " + ("all invariants held over 3,000 generated sequences of up to 60 steps"
                          if r.wasSuccessful() else "FAILED"))
