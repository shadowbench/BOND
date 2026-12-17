"""F3: the episode pool pays every B exited in an episode the SAME S, whatever price S had when
that B was filled. After S recovers, joining the still-open episode buys into S minted at the
crash price: a late exiter takes value from early exiters. It is a free option (join if the pool
is rich, wait for settlement if it is poor)."""
from common import *
st = State(p=Params(epochs_per_day=1, vest_days=1))
st.genesis({"early": 30 * 10**6 * UNIT, "late": 10 * 10**6 * UNIT, "x": 10**9 * UNIT}, {"x": 10**8 * UNIT})
st.request_exit("early", 30 * 10**6 * UNIT)
prices = [2, 2, 2, 2, 2, 10, 10, 10, 10]
for e, p in enumerate(prices):
    if e == 5:
        st.request_exit("late", 10 * 10**6 * UNIT)
    rec = st.close_epoch(p * UNIT, 95 * UNIT // 100)
    print(f"epoch {e}: S price {p:3d}  filled {rec.get('exit_filled_B',0)/UNIT:12,.0f} B  minted {rec['s_minted']/UNIT:11,.0f} S"
          + ("  SETTLED" if "episode_settled" in rec else ""))
    if "episode_settled" in rec: break
for _ in range(2): st.close_epoch(10 * UNIT, UNIT)
for who, b in [("early", 30e6), ("late", 10e6)]:
    s = st.S.get(who, 0) / UNIT
    print(f"{who:5s}: exited {b:12,.0f} B, got {s:12,.0f} S = {s/b:.4f} S/B; at S=10 worth {s*10:14,.0f} B ({s*10/b:.2f} B per B)")
print("a fresh-episode exit at S=10 would pay 0.1000 S/B (1.00 B per B)")
# counterfactual: same run without the late joiner
st2 = State(p=Params(epochs_per_day=1, vest_days=1))
st2.genesis({"early": 30 * 10**6 * UNIT, "x": 10**9 * UNIT}, {"x": 10**8 * UNIT})
st2.request_exit("early", 30 * 10**6 * UNIT)
for p in prices:
    if "episode_settled" in st2.close_epoch(p * UNIT, 95 * UNIT // 100): break
for _ in range(2): st2.close_epoch(10 * UNIT, UNIT)
s2 = st2.S["early"] / UNIT
print(f"without the late joiner, early gets {s2:,.0f} S ({s2/30e6:.4f} S/B); the late joiner took {s2 - st.S['early']/UNIT:,.0f} S"
      f" = {(s2 - st.S['early']/UNIT)*10:,.0f} B of value from early exiters")
