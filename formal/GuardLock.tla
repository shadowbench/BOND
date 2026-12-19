---------------------------- MODULE GuardLock ----------------------------
(* Bond's index guard, abstracted. Each epoch the true (honest) level may
   change; an adversary may replace the observed level with a false one, but
   in at most ADV of any 5 consecutive epochs (holding a false price costs it
   money every block). A level equal to the last accepted one passes at once;
   any other level is accepted once it has been seen in 3 of the last 5 epochs
   (worst case: every honest change is treated as non-broad).
   Checked:  NoLock  - after the honest level has held for 5 epochs, the
                        accepted level equals it;
             NoFake  - the accepted level is always a level that was honest
                        within the last 5 epochs.                          *)
EXTENDS Naturals, Sequences, FiniteSets
CONSTANTS Levels, ADV
VARIABLES prev, recent, honest, hist, adv, stable

Last5(s) == IF Len(s) > 5 THEN SubSeq(s, Len(s) - 4, Len(s)) ELSE s
Count(s, x) == Cardinality({i \in 1..Len(s) : s[i] = x})
Ones(s) == Cardinality({i \in 1..Len(s) : s[i]})
InSeq(s, x) == \E i \in 1..Len(s) : s[i] = x

Init == /\ honest \in Levels
        /\ prev = honest
        /\ recent = <<honest>>
        /\ hist = <<honest>>
        /\ adv = <<>>
        /\ stable = 0

Next == \E h \in Levels, m \in BOOLEAN, f \in Levels :
          LET adv2 == Last5(Append(adv, m))
              raw  == IF m THEN f ELSE h
              rec2 == Last5(Append(recent, raw))
              acc  == raw = prev \/ Count(rec2, raw) >= 3
          IN /\ Ones(adv2) <= ADV
             /\ (m => f # h)
             /\ honest' = h
             /\ hist' = Last5(Append(hist, h))
             /\ stable' = IF h = honest THEN IF stable < 6 THEN stable + 1 ELSE 6 ELSE 0
             /\ adv' = adv2
             /\ recent' = rec2
             /\ prev' = IF acc THEN raw ELSE prev

NoLock == stable >= 5 => prev = honest
NoFake == InSeq(hist, prev)

Spec == Init /\ [][Next]_<<prev, recent, honest, hist, adv, stable>>
=============================================================================
