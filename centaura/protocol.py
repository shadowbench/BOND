"""Centaura reference protocol, v0.9 (after two red-team reviews).

A deterministic state machine for money with no issuer and no collateral.

Two tokens
  B  the stable unit, meant to trade at REF (one reference unit, e.g. $1)
  S  the share token that absorbs volatility

Three rules
  1. Exits are batched by epoch and filled pro rata. All S minted during a
     contraction episode is pooled and settled at its end, the same amount
     per B exited, then vested linearly: when inside an episode you asked to
     leave does not matter.
  2. Minting of S (contraction) is capped per day at a fraction G of the S
     supply, so S cannot hyperinflate.
  3. Transfer fees go into a pool. Each fee's refund right is split between
     payer and payee, so both sides of real commerce are rewarded; no payment
     earns back more than its own fee, so paying yourself never profits.
     Surplus buys back and burns S.

All amounts are integers in micro-units (1 unit = 10**6). Prices come from a
price feed as integers in micro-reference-units per whole token. The feed is
the protocol's one external input (the anchor problem, section 5).
Rounding dust always goes to the reserve, never to an account.
"""
from __future__ import annotations
from dataclasses import dataclass, field
from fractions import Fraction
from .auction import clear
from .anchor import anchor_price

UNIT = 10**6


@dataclass(frozen=True)
class Params:
    epochs_per_day: int = 1          # epoch length: 1 = daily windows
    g_ppm_per_day: int = 20_000      # S mint cap: 2% of S supply per day
    e_ppm_per_day: int = 20_000      # B expansion cap: 2% of B supply per day
    fee_ppm: int = 1_000             # transfer fee: 0.1%
    rho_ppm: int = 100_000           # share of expansion seigniorage to the fee pool
    episode_max_days: int = 90       # backstop: settle an episode after this long
    episode_dust_ppm: int = 1_000    # settle once the queue left is below 0.1% of what was filled
    payee_share_ppm: int = 500_000   # half of each fee's refund right goes to the payee
    stale_epochs: int = 5            # no auction trade for this long -> safe mode
    vest_days: int = 30              # settled S unlocks linearly over this long
    price_window: int = 5            # the reference price of S is the median of the last K auction prices
    exit_price_rule: str = "ref"     # only "ref" (v0.9 removed v0.7's unsafe "max")
    ref_step_ppm: int = 50_000       # the reference price of S rises at most 5% per epoch ...
    ref_step_down_ppm: int = 50_000  # ... and falls at most 5%. A faster fall (10-20%) paid crash exits
                                     # nearer their value (-8%/-4% instead of -14%) but let a walk-down
                                     # pay against very thin honest bids (+11% of the exit); kept at 5%.
    min_order: int = 1_000           # smallest auction order (micro-S): no free junk orders
    # --- v0.9 (second red-team round)
    min_exit: int = 1_000_000        # smallest exit request (micro-B): no dust that never fills
    exit_lock_epochs: int = 3        # an exit request cannot be cancelled for this long (no free option)
    min_trade_B: int = 1_000_000     # a trade counts as a price only above this notional (micro-B) ...
    min_trade_ppm: int = 1_000       # ... and above this share of S's market value (0.1%)
    min_cover_ppm: int = 100_000     # expansion only while S's market value covers 10% of B supply
    max_amount: int = 10**18         # largest amount in any order or request (micro-units)
    max_limit_micro: int = 10**18    # limits are integers in micro-B per whole S, at most this
    entry_window: int = 30           # entries also capped by the median of the last 30 counted prices


class ProtocolError(Exception):
    pass


@dataclass
class State:
    p: Params = field(default_factory=Params)
    B: dict = field(default_factory=dict)      # account -> B balance
    S: dict = field(default_factory=dict)      # account -> S balance
    exit_q: dict = field(default_factory=dict)  # account -> B escrowed to exit
    entry_q: dict = field(default_factory=dict) # account -> S escrowed to enter
    fees_paid: dict = field(default_factory=dict)  # this epoch
    credits: dict = field(default_factory=dict)    # refund rights this epoch (payer and payee)
    epochs_since_trade: int = 0
    pool: int = 0          # B held for fee refunds
    reserve: int = 0       # B dust and unrefunded pool, burned in contraction
    epoch: int = 0
    s_day_start: int = 0   # S supply at start of current day (for the cap)
    b_day_start: int = 0
    s_minted_today: int = 0
    b_minted_today: int = 0
    ep_pool: int = 0       # S minted in the current episode, held in escrow
    ep_filled: dict = field(default_factory=dict)  # account -> B filled this episode
    ep_start: int = -1     # epoch the current episode began (-1: none)
    vest: list = field(default_factory=list)  # v0.9 exit claims: [account, B value, B value paid, start_epoch]
    exit_t: dict = field(default_factory=dict)  # account -> epoch of its last exit request (lock)
    buys: list = field(default_factory=list)  # (who, S wanted, max B per S, B escrowed)
    sells: list = field(default_factory=list) # (who, S escrowed, min B per S)
    last_price: Fraction = Fraction(0)        # last auction price, B per S
    ref: Fraction = Fraction(0)               # reference price of S: step-limited median of the window
    prices: list = field(default_factory=list) # recent auction prices (window)
    long_prices: list = field(default_factory=list)  # longer window of counted prices (entry cap)
    log: list = field(default_factory=list)

    # ---------------- supplies ----------------
    def supply_B(self) -> int:
        return (sum(self.B.values()) + sum(self.exit_q.values()) + self.pool + self.reserve
                + sum(e for _, _, _, e in self.buys))

    def supply_S(self) -> int:
        # exit claims are B value owed, not S: S is minted only as each tranche is paid
        return (sum(self.S.values()) + sum(self.entry_q.values()) + self.ep_pool
                + sum(x for _, x, _ in self.sells))

    def claims_B(self) -> int:
        """B value still owed to exiters (paid in S over vest_days, at each day's price)."""
        return sum(t - r for _, t, r, _ in self.vest)

    # ---------------- genesis ----------------
    def genesis(self, B: dict, S: dict, price=None):
        if self.supply_B() or self.supply_S():
            raise ProtocolError("genesis twice")
        self.B = {k: int(v) for k, v in B.items() if v}
        self.S = {k: int(v) for k, v in S.items() if v}
        self.s_day_start, self.b_day_start = self.supply_S(), self.supply_B()
        if price is not None:
            self.last_price = Fraction(price)   # opening reference, B per S
            self.prices = [self.last_price] * self.p.price_window   # seed the window
            self.ref = self.last_price
            self.long_prices = [self.last_price] * self.p.entry_window

    # ---------------- user actions ----------------
    def transfer(self, frm: str, to: str, amount: int):
        amount = int(amount)
        if amount <= 0 or amount > self.p.max_amount:
            raise ProtocolError("insufficient B")
        fee = -(-amount * self.p.fee_ppm // 10**6)    # rounded up: no free transfers (finding 10)
        if self.B.get(frm, 0) < amount + fee:
            raise ProtocolError("insufficient B")
        self.B[frm] -= amount + fee
        self.B[to] = self.B.get(to, 0) + amount
        self.pool += fee
        self.fees_paid[frm] = self.fees_paid.get(frm, 0) + fee
        # the refund right of this fee is split between payer and payee:
        # merchants earn from customers, but no payment ever earns more back
        # than its own fee, so paying yourself never profits
        to_payee = fee * self.p.payee_share_ppm // 10**6
        self.credits[frm] = self.credits.get(frm, 0) + fee - to_payee
        self.credits[to] = self.credits.get(to, 0) + to_payee

    PROT = "__protocol__"

    def _who(self, who):
        if not isinstance(who, str) or who == self.PROT:
            raise ProtocolError("reserved account")
        return who

    def _amt(self, x):
        x = int(x)
        if x <= 0 or x > self.p.max_amount:
            raise ProtocolError("bad amount")
        return x

    def _limit(self, lim):
        """Limits are integer micro-B per whole S (the same domain as the Rust
        node): no 300,000-bit fractions (code review 5)."""
        lim = Fraction(lim)
        m = lim * UNIT
        if m.denominator != 1 or not 0 < m <= self.p.max_limit_micro:
            raise ProtocolError("bad limit")
        return lim

    def request_exit(self, who: str, amount: int):
        who = self._who(who); amount = self._amt(amount)
        if amount < self.p.min_exit or self.B.get(who, 0) < amount:
            raise ProtocolError("insufficient B")
        self.B[who] -= amount
        self.exit_q[who] = self.exit_q.get(who, 0) + amount
        self.exit_t[who] = self.epoch

    def cancel_exit(self, who: str):
        """v0.9: a request is locked for exit_lock_epochs. Queueing and
        cancelling for free let a large holder crowd the pro-rata queue at no
        cost (econ review 8)."""
        if who in self.exit_q and self.epoch - self.exit_t.get(who, -10**9) < self.p.exit_lock_epochs:
            raise ProtocolError("exit locked")
        amt = self.exit_q.pop(who, 0)
        self.exit_t.pop(who, None)
        if amt:
            self.B[who] = self.B.get(who, 0) + amt

    def request_entry(self, who: str, amount_S: int):
        who = self._who(who); amount_S = self._amt(amount_S)
        if self.S.get(who, 0) < amount_S:
            raise ProtocolError("insufficient S")
        self.S[who] -= amount_S
        self.entry_q[who] = self.entry_q.get(who, 0) + amount_S

    def cancel_entry(self, who: str):
        amt = self.entry_q.pop(who, 0)
        if amt:
            self.S[who] = self.S.get(who, 0) + amt

    def order_buy_S(self, who: str, q: int, max_price):
        try:
            who = self._who(who); q = self._amt(q); lim = self._limit(max_price)
        except (ProtocolError, ValueError, TypeError, ZeroDivisionError):
            raise ProtocolError("bad buy order")
        if q < max(1, self.p.min_order):
            raise ProtocolError("bad buy order")
        esc = -(-(q * lim.numerator) // lim.denominator)
        if self.B.get(who, 0) < esc:
            raise ProtocolError("bad buy order")
        self.B[who] -= esc
        self.buys.append((who, q, lim, esc))

    def order_sell_S(self, who: str, s: int, min_price):
        try:
            who = self._who(who); s = self._amt(s); lim = self._limit(min_price)
        except (ProtocolError, ValueError, TypeError, ZeroDivisionError):
            raise ProtocolError("bad sell order")
        if s < max(1, self.p.min_order) or self.S.get(who, 0) < s:
            raise ProtocolError("bad sell order")
        self.S[who] -= s
        self.sells.append((who, s, lim))

    def run_auction(self):
        """Clear the epoch's batch auction; unfilled escrow goes back.
        Returns the price (B per S) or None if nothing crossed.

        v0.9 (second red-team round):
        - The market sets the price alone. The buyback no longer bids into the
          book: it buys only after the organic clear, at the organic price, from
          sellers left unfilled at or below it, and only when that price is at or
          below the reference. It can neither set the price nor pin it to a stale
          reference during a fall (auction review 1).
        - A trade counts as a price (window, staleness) only above a notional
          floor: max(min_trade_B, min_trade_ppm of S's market value). An epoch
          with no counted trade adds nothing to the window and counts toward
          safe mode; v0.8 repeated the last price, so a 0.001-S self-cross kept
          a stale price alive for free (auction review 3).
        - The reference moves toward the median of counted prices by at most
          ref_step_ppm per epoch."""
        self.buyback_S = 0
        ref = self.reference_price()
        buys = [(w, q, l) for w, q, l, _ in self.buys]
        pi, fills, given = clear(buys, self.sells, ref if ref > 0 else self.last_price, detail=True)
        for who, _, _, esc in self.buys:
            self.B[who] = self.B.get(who, 0) + esc
        for who, x, _ in self.sells:                 # all escrow back; fills apply the trade
            self.S[who] = self.S.get(who, 0) + x
        db_tot = ds_tot = 0
        for who, (db, ds) in fills.items():
            self.B[who] = self.B.get(who, 0) + db
            self.S[who] = self.S.get(who, 0) + ds
            db_tot += db; ds_tot += ds
        self.reserve += -db_tot          # B dust: paid by buyers, not received by sellers
        self.auction_dust_S = -ds_tot    # zero since v0.9: sellers give exactly what buyers get
        notional = int(sum(given) * pi) if pi is not None else 0   # B that changed hands
        # buyback: from what sellers at or below pi still offer, at pi itself
        left = [(k, x - given[k]) for k, (_, x, l) in enumerate(self.sells)
                if pi is not None and l <= pi and x - given[k] > 0]
        if pi is not None and left and self.reserve > 0 and ref > 0 and pi <= ref:
            from .auction import _alloc
            T = min(sum(r for _, r in left), int(Fraction(self.reserve) / pi))
            for (k, r), part in zip(left, _alloc(T, [r for _, r in left])):
                if part:
                    paid = int(part * pi)
                    self.S[self.sells[k][0]] -= part
                    self.B[self.sells[k][0]] = self.B.get(self.sells[k][0], 0) + paid
                    self.reserve -= paid
                    given[k] += part
                    self.buyback_S += part         # bought S is burned
        self.buys, self.sells = [], []
        floor_B = self.p.min_trade_B
        if pi is not None:
            # S's market value at this epoch's own price, not the reference: a
            # stale high reference must not make a real fall harder to register
            floor_B = max(floor_B, int(self.supply_S() * pi) * self.p.min_trade_ppm // 10**6)
        counted = pi is not None and notional >= floor_B
        self.epochs_since_trade = 0 if counted else self.epochs_since_trade + 1
        self.counted_trade = counted
        self.epoch_price = pi            # any clearing, counted or not: entries may only use it downward
        if counted:
            self.last_price = pi
            self.prices = (self.prices + [pi])[-max(1, self.p.price_window):]
            self.long_prices = (self.long_prices + [pi])[-max(1, self.p.entry_window):]
            xs = sorted(self.prices)
            target = xs[(len(xs) - 1) // 2]
            if self.ref <= 0:
                self.ref = target
            else:
                up = Fraction(self.p.ref_step_ppm, 10**6)
                down = Fraction(self.p.ref_step_down_ppm, 10**6)
                lo, hi = self.ref * (1 - down), self.ref * (1 + up)
                r = min(max(target, lo), hi)
                # bounded size (code review 10): round to 1e-12 B, staying inside the band
                q = Fraction(int(r * 10**12), 10**12)
                if q < lo:
                    q += Fraction(1, 10**12)
                self.ref = q if lo <= q <= hi and q > 0 else r
        return pi

    def reference_price(self):
        """Price of S for exits: the step-limited median of counted prices."""
        if self.p.exit_price_rule != "ref":
            raise ProtocolError("exit_price_rule must be 'ref' (v0.9)")
        return self.ref if self.ref > 0 else self.last_price

    def entry_price(self):
        """Price of S for entries: the lower of the reference and the last
        counted trade. A pump must lift the reference itself, which takes many
        epochs, and a real fall lowers the entry price at once. v0.8 took the
        window minimum, so one low print blocked expansion for five epochs
        (econ review 6). This epoch's clearing price, even one too small to
        count, also caps it: using a price only downward can cost liveness
        (expansion waits) but never pays out B for overpriced S (auction
        review 1, entry loop). Once 30 counted prices exist, their median
        caps it too: walking the price up to enter at it must then hold for
        about 15 epochs while honest sellers fill the attacker's high bids
        (econ review 5)."""
        lp = sorted(self.long_prices)
        long_med = lp[(len(lp) - 1) // 2] if len(lp) >= self.p.entry_window else 0
        xs = [x for x in (self.ref, self.last_price, getattr(self, "epoch_price", None) or 0, long_med) if x > 0]
        return min(xs) if xs else Fraction(0)

    def _close_safe(self, pi, reason):
        """Safe mode: the auction has run; settle refunds, mint nothing.
        Exit claims wait: no tranche is paid at a price nobody can check."""
        saved = (self.p.g_ppm_per_day, self.p.e_ppm_per_day)
        object.__setattr__(self.p, "g_ppm_per_day", 0)
        object.__setattr__(self.p, "e_ppm_per_day", 0)
        try:
            rp = self.reference_price()
            rec = self.close_epoch(rp * UNIT if rp > 0 else Fraction(1), UNIT)
        finally:
            object.__setattr__(self.p, "g_ppm_per_day", saved[0])
            object.__setattr__(self.p, "e_ppm_per_day", saved[1])
        rec.update(anchor=None, anchor_reason=reason, auction_price=pi,
                   auction_dust_S=self.auction_dust_S, buyback_S=self.buyback_S)
        return rec

    def _close_live(self, pi, price_B):
        """Live close after the auction has run: exit tranches at the reference
        price, entries at the entry price, both times B's price in REF. Prices
        stay exact fractions (code review 4: integer micro-prices mispriced
        cheap S by up to 98x)."""
        if self.reference_price() <= 0:
            return self._close_safe(pi, "safe mode: no auction price yet")
        price_B = Fraction(price_B)
        rec = self.close_epoch(self.reference_price() * price_B, price_B, self.entry_price() * price_B)
        rec["auction_price"] = pi
        rec["auction_dust_S"] = self.auction_dust_S
        rec["buyback_S"] = self.buyback_S
        return rec

    def close_epoch_anchored(self, readings):
        """v0.5 close: B's price in REF comes from proven market readings.
        In safe mode (no quorum, or sources disagree) the epoch settles the
        auction and refunds but mints nothing: no S for exits, no new B."""
        price, reason = anchor_price(readings)
        pi = self.run_auction()          # first, so this epoch's trade (or not) counts
        if price is not None and self.epochs_since_trade >= self.p.stale_epochs:
            price, reason = None, f"safe mode: no auction trade for {self.epochs_since_trade} epochs"
        if price is None:
            return self._close_safe(pi, reason)
        rec = self._close_live(pi, int(price * UNIT))
        rec.update(anchor=price, anchor_reason=reason)
        return rec

    def close_epoch_auction(self, price_B: int = UNIT):
        """v0.3 close: the S price comes from the protocol's own auction,
        times the one external input, B's price in REF."""
        pi = self.run_auction()
        if self.epochs_since_trade >= self.p.stale_epochs:     # same staleness rule as every close
            return self._close_safe(pi, f"safe mode: no counted trade for {self.epochs_since_trade} epochs")
        return self._close_live(pi, price_B)

    # ---------------- epoch close ----------------
    def close_epoch(self, price_S, price_B=UNIT, price_S_entry=None):
        """Settle one epoch. price_S, price_B: prices in micro-REF per whole
        token (int or exact Fraction).

        v0.9 exits are claims on B value, not on S at one price. Each exit
        filled burns its B and opens a claim paid over vest_days, one tranche
        per epoch, each converted to S at that epoch's price, within the daily
        S mint cap (what the cap cannot pay waits, pro rata). A price held
        wrong for one epoch moves one tranche, not the whole exit, and a crash
        is averaged over the month instead of locked in on its worst day
        (econ reviews 1-3, auction review 2). Exits are filled only while B
        trades at or below REF: above it, selling B in the market pays more.
        """
        p = self.p
        price_S = Fraction(price_S); price_B = Fraction(price_B)
        if price_S <= 0 or price_B <= 0:
            raise ProtocolError("bad price")
        pe = price_S if price_S_entry is None else Fraction(price_S_entry)
        if pe <= 0:
            raise ProtocolError("bad price")
        epd = max(1, p.epochs_per_day)
        if self.epoch % epd == 0:      # new day: reset the daily caps
            self.s_day_start, self.b_day_start = self.supply_S(), self.supply_B()
            self.s_minted_today = self.b_minted_today = 0
        rec = {"epoch": self.epoch}

        # --- 1. burn the reserve first: it shrinks B supply for free
        rec["reserve_burned"] = self.reserve
        self.reserve = 0

        cap_day = self.s_day_start * p.g_ppm_per_day // 10**6
        cap_epoch = max(0, min(cap_day - self.s_minted_today,
                               cap_day // epd if epd > 1 else cap_day))
        span = max(1, p.vest_days * epd)

        # --- 2a. pay the tranches due on open claims, at this epoch's price
        due = []
        for v in self.vest:
            who, total, paid, start = v
            sched = total * min(span, max(0, self.epoch + 1 - start)) // span
            due.append(max(0, sched - paid))
        D = sum(due)
        cap_value = cap_epoch * price_S / UNIT           # B value the cap can pay now
        payable = min(D, int(cap_value))
        minted = paid_B = 0
        if D and payable:
            from .auction import _alloc
            parts = _alloc(payable, due)
            for v, part in zip(self.vest, parts):
                if not part:
                    continue
                s_i = int(part * UNIT / price_S)              # S for this tranche, rounded down
                used = -(-(s_i * price_S).numerator // ((s_i * price_S).denominator * UNIT)) if s_i else 0
                used = min(used, part)
                if s_i:
                    self.S[v[0]] = self.S.get(v[0], 0) + s_i
                    v[2] += used
                    minted += s_i
                    paid_B += used
        # claims whose rest is worth under one micro-S are settled (dust)
        dust_unit = price_S / UNIT
        keep = []
        for v in self.vest:
            if v[1] - v[2] > 0 and (v[1] - v[2]) >= dust_unit:
                keep.append(v)
        self.vest = keep
        rec.update(claim_due_B=D, claim_paid_B=paid_B, claims_open_B=self.claims_B())

        # --- 2b. fill new exits (B at or below REF), pro rata, as new claims;
        #         admitted only while the open claims' per-epoch payments fit the cap
        Q = sum(self.exit_q.values())
        filled = 0
        if Q and price_B <= UNIT:
            rate = sum(-(-(t - r) // max(1, span - max(0, self.epoch - st))) for _, t, r, st in self.vest)
            headroom = max(0, int(cap_value) - rate) * span
            F = min(Q, headroom)
            if F:
                from .auction import _alloc
                accts = sorted(self.exit_q)
                parts = _alloc(F, [self.exit_q[a] for a in accts])
                new_q = {}
                for a, f in zip(accts, parts):
                    if f:
                        self.vest.append([a, f, 0, self.epoch + 1])
                        filled += f
                    if self.exit_q[a] - f:
                        new_q[a] = self.exit_q[a] - f
                    else:
                        self.exit_t.pop(a, None)
                self.exit_q = new_q
        rec["exit_filled_B"] = filled              # filled B is burned
        self.s_minted_today += minted
        rec.update(exit_queued_B=Q, s_minted=minted)
        rec["s_dust_burned"] = 0

        # --- 3. expansion: only when B trades above REF, and only while S's
        #        market value covers min_cover of B supply (econ review 7)
        E = sum(self.entry_q.values())
        b_minted = 0
        cover_ok = self.supply_S() * price_S / UNIT * 10**6 >= Fraction(p.min_cover_ppm) * self.supply_B() * price_B / UNIT
        if price_B > UNIT and E and cover_ok:
            cap_b_day = self.b_day_start * p.e_ppm_per_day // 10**6
            cap_b = max(0, min(cap_b_day - self.b_minted_today,
                               cap_b_day // epd if epd > 1 else cap_b_day))
            want = int(E * pe / UNIT)             # B value of queued S, at the entry price
            G = min(want, cap_b)
            new_e = {}
            burned_S = 0
            # v0.9: the fee pool's share is a share of the premium only
            # (B's price over REF), so entering stays worth it down to the
            # peg and the upper band is narrow (econ review 4)
            prem = (price_B - UNIT) / price_B
            from .auction import _alloc
            accts = sorted(self.entry_q)
            for who, g in zip(accts, _alloc(G, [self.entry_q[a] for a in accts])):
                e = self.entry_q[who]
                s_used = -(-(g * UNIT * pe.denominator) // pe.numerator) if g else 0   # S burned, rounded up
                if s_used > e:
                    s_used = e
                    g = int(e * pe / UNIT)
                fee = int(g * p.rho_ppm * prem / 10**6)
                self.B[who] = self.B.get(who, 0) + g - fee
                self.pool += fee
                b_minted += g
                burned_S += s_used
                if e - s_used:
                    new_e[who] = e - s_used
            self.entry_q = new_e
            self.b_minted_today += b_minted
            rec.update(entry_burned_S=burned_S)
        rec["b_minted"] = b_minted

        # --- 4. fee refunds: by refund rights; total refunds never exceed fees
        T = sum(self.credits.values())
        refunded = 0
        rec["refund_by"] = {}
        if T:
            budget = min(self.pool, T)
            for who, c in self.credits.items():
                r = c * budget // T
                self.B[who] = self.B.get(who, 0) + r
                refunded += r
                rec["refund_by"][who] = (r, c, self.fees_paid.get(who, 0))
        self.reserve += self.pool - refunded   # surplus buys back S next epoch
        self.pool = 0
        self.fees_paid = {}
        self.credits = {}
        rec["refunded"] = refunded

        self.epoch += 1
        if len(self.log) >= 10_000:            # bounded memory (code review, info)
            self.log = self.log[-5_000:]
        self.log.append(rec)
        return rec
