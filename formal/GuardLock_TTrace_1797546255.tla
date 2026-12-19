---- MODULE GuardLock_TTrace_1797546255 ----
EXTENDS Sequences, TLCExt, Toolbox, Naturals, TLC, GuardLock

_expression ==
    LET GuardLock_TEExpression == INSTANCE GuardLock_TEExpression
    IN GuardLock_TEExpression!expression
----

_trace ==
    LET GuardLock_TETrace == INSTANCE GuardLock_TETrace
    IN GuardLock_TETrace!trace
----

_inv ==
    ~(
        TLCGet("level") = Len(_TETrace)
        /\
        hist = (<<1, 2, 1, 2, 1>>)
        /\
        adv = (<<FALSE, FALSE, FALSE, FALSE, TRUE>>)
        /\
        stable = (0)
        /\
        prev = (0)
        /\
        honest = (1)
        /\
        recent = (<<1, 2, 1, 2, 0>>)
    )
----

_init ==
    /\ honest = _TETrace[1].honest
    /\ recent = _TETrace[1].recent
    /\ stable = _TETrace[1].stable
    /\ prev = _TETrace[1].prev
    /\ hist = _TETrace[1].hist
    /\ adv = _TETrace[1].adv
----

_next ==
    /\ \E i,j \in DOMAIN _TETrace:
        /\ \/ /\ j = i + 1
              /\ i = TLCGet("level")
        /\ honest  = _TETrace[i].honest
        /\ honest' = _TETrace[j].honest
        /\ recent  = _TETrace[i].recent
        /\ recent' = _TETrace[j].recent
        /\ stable  = _TETrace[i].stable
        /\ stable' = _TETrace[j].stable
        /\ prev  = _TETrace[i].prev
        /\ prev' = _TETrace[j].prev
        /\ hist  = _TETrace[i].hist
        /\ hist' = _TETrace[j].hist
        /\ adv  = _TETrace[i].adv
        /\ adv' = _TETrace[j].adv

\* Uncomment the ASSUME below to write the states of the error trace
\* to the given file in Json format. Note that you can pass any tuple
\* to `JsonSerialize`. For example, a sub-sequence of _TETrace.
    \* ASSUME
    \*     LET J == INSTANCE Json
    \*         IN J!JsonSerialize("GuardLock_TTrace_1797546255.json", _TETrace)

=============================================================================

 Note that you can extract this module `GuardLock_TEExpression`
  to a dedicated file to reuse `expression` (the module in the 
  dedicated `GuardLock_TEExpression.tla` file takes precedence 
  over the module `GuardLock_TEExpression` below).

---- MODULE GuardLock_TEExpression ----
EXTENDS Sequences, TLCExt, Toolbox, Naturals, TLC, GuardLock

expression == 
    [
        \* To hide variables of the `GuardLock` spec from the error trace,
        \* remove the variables below.  The trace will be written in the order
        \* of the fields of this record.
        honest |-> honest
        ,recent |-> recent
        ,stable |-> stable
        ,prev |-> prev
        ,hist |-> hist
        ,adv |-> adv
        
        \* Put additional constant-, state-, and action-level expressions here:
        \* ,_stateNumber |-> _TEPosition
        \* ,_honestUnchanged |-> honest = honest'
        
        \* Format the `honest` variable as Json value.
        \* ,_honestJson |->
        \*     LET J == INSTANCE Json
        \*     IN J!ToJson(honest)
        
        \* Lastly, you may build expressions over arbitrary sets of states by
        \* leveraging the _TETrace operator.  For example, this is how to
        \* count the number of times a spec variable changed up to the current
        \* state in the trace.
        \* ,_honestModCount |->
        \*     LET F[s \in DOMAIN _TETrace] ==
        \*         IF s = 1 THEN 0
        \*         ELSE IF _TETrace[s].honest # _TETrace[s-1].honest
        \*             THEN 1 + F[s-1] ELSE F[s-1]
        \*     IN F[_TEPosition - 1]
    ]

=============================================================================



Parsing and semantic processing can take forever if the trace below is long.
 In this case, it is advised to uncomment the module below to deserialize the
 trace from a generated binary file.

\*
\*---- MODULE GuardLock_TETrace ----
\*EXTENDS IOUtils, TLC, GuardLock
\*
\*trace == IODeserialize("GuardLock_TTrace_1797546255.bin", TRUE)
\*
\*=============================================================================
\*

---- MODULE GuardLock_TETrace ----
EXTENDS TLC, GuardLock

trace == 
    <<
    ([hist |-> <<0>>,adv |-> <<>>,stable |-> 0,prev |-> 0,honest |-> 0,recent |-> <<0>>]),
    ([hist |-> <<0, 1>>,adv |-> <<FALSE>>,stable |-> 0,prev |-> 0,honest |-> 1,recent |-> <<0, 1>>]),
    ([hist |-> <<0, 1, 2>>,adv |-> <<FALSE, FALSE>>,stable |-> 0,prev |-> 0,honest |-> 2,recent |-> <<0, 1, 2>>]),
    ([hist |-> <<0, 1, 2, 1>>,adv |-> <<FALSE, FALSE, FALSE>>,stable |-> 0,prev |-> 0,honest |-> 1,recent |-> <<0, 1, 2, 1>>]),
    ([hist |-> <<0, 1, 2, 1, 2>>,adv |-> <<FALSE, FALSE, FALSE, FALSE>>,stable |-> 0,prev |-> 0,honest |-> 2,recent |-> <<0, 1, 2, 1, 2>>]),
    ([hist |-> <<1, 2, 1, 2, 1>>,adv |-> <<FALSE, FALSE, FALSE, FALSE, TRUE>>,stable |-> 0,prev |-> 0,honest |-> 1,recent |-> <<1, 2, 1, 2, 0>>])
    >>
----


=============================================================================

---- CONFIG GuardLock_TTrace_1797546255 ----
CONSTANTS
    Levels = { 0 , 1 , 2 }
    ADV = 2

INVARIANT
    _inv

CHECK_DEADLOCK
    \* CHECK_DEADLOCK off because of PROPERTY or INVARIANT above.
    FALSE

INIT
    _init

NEXT
    _next

CONSTANT
    _TETrace <- _trace

ALIAS
    _expression
=============================================================================
\* Generated on Thu Dec 17 23:24:18 CET 2026