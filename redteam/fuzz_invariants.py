"""Fuzz: conservation, non-negativity, daily caps and safe-mode minting, through the auction path,
with self-crossing orders, absurd limits, entries/exits/cancels, and alternating safe mode."""
import random
from common import *
viol = []
for seed in range(150):
    rng = random.Random(seed)
    st = State(p=Params(epochs_per_day=rng.choice([1, 4])))
    acc = [f"a{i}" for i in range(6)]
    st.genesis({a: rng.randint(1, 10**7) * UNIT for a in acc}, {a: rng.randint(1, 10**6) * UNIT for a in acc}, price=Fr(rng.randint(1, 50)))
    for e in range(60):
        if st.epoch % st.p.epochs_per_day == 0:
            day_S, day_B, mS, mB = st.supply_S(), st.supply_B(), 0, 0
        for _ in range(rng.randint(0, 25)):
            a, b = rng.sample(acc, 2); r = rng.random()
            try:
                if r < .2: st.transfer(a, b, rng.randint(1, max(1, st.B.get(a,0)//3)))
                elif r < .35: st.request_exit(a, rng.randint(1, max(1, st.B.get(a,0)//2)))
                elif r < .5: st.request_entry(a, rng.randint(1, max(1, st.S.get(a,0)//2)))
                elif r < .55: st.cancel_exit(a)
                elif r < .6: st.cancel_entry(a)
                elif r < .8:
                    lim = Fr(rng.randint(1, 10**6), rng.randint(1, 10**4))
                    st.order_buy_S(a, rng.randint(1, max(1, int(st.B.get(a,0)/lim)//3)), lim)
                else:
                    st.order_sell_S(a, rng.randint(1, max(1, st.S.get(a,0)//3)), Fr(rng.randint(1, 10**6), rng.randint(1, 10**4)))
            except (ProtocolError, ZeroDivisionError): pass
        b0, s0 = st.supply_B(), st.supply_S()
        safe = rng.random() < .3
        if safe: rec = st.close_epoch_anchored([])
        else: rec = st.close_epoch_auction(rng.randint(UNIT // 2, 3 * UNIT // 2))
        mS += rec["s_minted"]; mB += rec["b_minted"]
        okB = st.supply_B() == b0 - rec.get("exit_filled_B", 0) - rec["reserve_burned"] + rec["b_minted"]
        okS = st.supply_S() == s0 + rec["s_minted"] - rec.get("entry_burned_S", 0) - rec["s_dust_burned"] - rec["auction_dust_S"] - rec["buyback_S"]
        neg = min(list(st.B.values()) + list(st.S.values()) + [0]) < 0
        if not (okB and okS) or neg: viol.append((seed, e, "conservation/neg", okB, okS, neg))
        if safe and (rec["s_minted"] or rec["b_minted"]): viol.append((seed, e, "safe mint"))
        if mS > day_S * st.p.g_ppm_per_day // 10**6: viol.append((seed, e, "S cap", mS, day_S))
        if mB > day_B * st.p.e_ppm_per_day // 10**6: viol.append((seed, e, "B cap", mB, day_B))
print(f"violations: {len(viol)}", viol[:5])
