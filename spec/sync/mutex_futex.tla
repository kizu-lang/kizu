---- MODULE mutex_futex ----
EXTENDS Naturals, FiniteSets

CONSTANTS WakeAcquireState1, NonAtomicWaitCheck
VARIABLES word, pc, wake

Threads == 1..3
vars == <<word, pc, wake>>

Init ==
    /\ word = 0
    /\ pc = [t \in Threads |-> "idle"]
    /\ wake = {}

TypeOK ==
    /\ word \in 0..2
    /\ pc \in [Threads -> {"idle", "mark", "check", "parked", "held"}]
    /\ wake \subseteq Threads

Acquire(t) ==
    /\ pc[t] = "idle"
    /\ word' = IF word = 0 THEN 1 ELSE word
    /\ pc' = [pc EXCEPT ![t] = IF word = 0 THEN "held" ELSE "mark"]
    /\ UNCHANGED wake

Mark(t) ==
    /\ pc[t] = "mark"
    /\ word' = IF word = 0 /\ WakeAcquireState1 THEN 1 ELSE 2
    /\ pc' = [pc EXCEPT ![t] = IF word = 0 THEN "held" ELSE "check"]
    /\ UNCHANGED wake

Park(t) ==
    /\ pc[t] = "check"
    /\ pc' = [pc EXCEPT ![t] = IF word = 2 \/ NonAtomicWaitCheck THEN "parked" ELSE "mark"]
    /\ UNCHANGED <<word, wake>>

Unlock(t) ==
    /\ pc[t] = "held"
    /\ word' = 0
    /\ pc' = [pc EXCEPT ![t] = "idle"]
    /\ wake' = IF word = 2 THEN wake \cup {t} ELSE wake

Deliver(t) ==
    /\ t \in wake
    /\ wake' = wake \ {t}
    /\ LET parked == {u \in Threads : pc[u] = "parked"}
       IN IF parked = {} THEN pc' = pc
          ELSE \E u \in parked : pc' = [pc EXCEPT ![u] = "mark"]
    /\ UNCHANGED word

Spurious(t) ==
    /\ pc[t] = "parked"
    /\ pc' = [pc EXCEPT ![t] = "mark"]
    /\ UNCHANGED <<word, wake>>

Next == \E t \in Threads :
    Acquire(t) \/ Mark(t) \/ Park(t) \/ Unlock(t) \/ Deliver(t) \/ Spurious(t)

Spec == Init /\ [][Next]_vars

MutualExclusion == Cardinality({t \in Threads : pc[t] = "held"}) <= 1
NoLostWakeup ==
    (word = 0 /\ wake = {} /\ \E t \in Threads : pc[t] = "parked")
        => \E t \in Threads : pc[t] \in {"mark", "check"}
NotReachedContended == ~\E t, u \in Threads : t # u /\ pc[t] = "parked" /\ pc[u] = "parked"
====
