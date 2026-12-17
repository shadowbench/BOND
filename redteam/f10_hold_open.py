"""F10: nobody in an episode receives any S until the episode settles. A whale who queues more than the
daily capacity keeps the queue above the 0.1% dust line, so a small exiter who was filled on day 0 gets
nothing for up to 90 days (then vests 30 more). The whale can cancel the unfilled rest at any time."""
from common import *
st = State(p=Params(epochs_per_day=1))
st.genesis({"small": 1000 * UNIT, "whale": 10**9 * UNIT, "x": 10**9 * UNIT}, {"x": 10**8 * UNIT})
st.request_exit("small", 1000 * UNIT)
st.request_exit("whale", 10**9 * UNIT)        # 2% of 1e8 S at price 10 = 2e7 B/day capacity -> 50 days of queue
first = None
for d in range(200):
    rec = st.close_epoch(10 * UNIT, 98 * UNIT // 100)
    if d == 0: print(f"day 0: small filled {st.ep_filled.get('small',0)/UNIT:,.2f} of 1,000 B (pro rata)")
    if first is None and (st.S.get("small", 0) > 0):
        first = d
    if d == 60 and "whale" in st.exit_q:
        pass
print(f"small exiter's first S arrives on day {first} (the episode settled when the whale queue drained); 90 days if the queue stays above capacity")
