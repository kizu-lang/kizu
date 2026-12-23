---------------------------- MODULE channel_mpmc ----------------------------
EXTENDS Naturals, FiniteSets, Sequences

CONSTANTS Capacity, WakeOneOnClose, EarlyRingFree, ForwardWakeOnTimeout
Tx == {1, 2}
Rx == {3, 4}
Threads == Tx \cup Rx
Messages == {1, 2, 3, 4}
Side(t) == IF t \in Tx THEN "tx" ELSE "rx"
Sides == {"tx", "rx"}

VARIABLES pc, lock, ring, head, tail, count, history, delivered, pending, refs, closed,
          seq, observed, waiters, freed

vars == <<pc, lock, ring, head, tail, count, history, delivered, pending, refs, closed,
          seq, observed, waiters, freed>>
Waiting == {"registered", "parked", "woken"}
Slots == 0..(Capacity - 1)
Queue == [i \in 1..count |-> ring[(head + i - 1) % Capacity]]
CanProceed(t) ==
    IF t \in Tx THEN closed["rx"] \/ count < Capacity
    ELSE closed["tx"] \/ count # 0

Init ==
    /\ pc = [t \in Threads |-> IF t \in {1, 3} THEN "ready" ELSE "absent"]
    /\ lock = 0
    /\ ring = [i \in Slots |-> 0]
    /\ head = 0
    /\ tail = 0
    /\ count = 0
    /\ history = <<>>
    /\ delivered = <<>>
    /\ pending = [t \in Tx |-> 2]
    /\ refs = [s \in Sides |-> 1]
    /\ closed = [s \in Sides |-> FALSE]
    /\ seq = [s \in Sides |-> 0]
    /\ observed = [t \in Threads |-> 0]
    /\ waiters = [s \in Sides |-> 0]
    /\ freed = FALSE

\* The lock is modeled at its ownership boundary. mutex_futex verifies the
\* implementation of acquisition, including the contended state and wakeup.
Acquire(t) ==
    /\ lock = 0
    /\ pc[t] \in {"ready", "retry"}
    /\ lock' = t
    /\ UNCHANGED <<pc, ring, head, tail, count, history, delivered, pending, refs, closed,
                   seq, observed, waiters, freed>>

Signal(side, all, stages) ==
    LET parked == {t \in Threads : Side(t) = side /\ stages[t] = "parked"}
    IN /\ seq' = [seq EXCEPT ![side] = (@ + 1) % 2]
       /\ IF all \/ parked = {}
          THEN pc' = [t \in Threads |-> IF t \in parked THEN "woken" ELSE stages[t]]
          ELSE \E t \in parked : pc' = [stages EXCEPT ![t] = "woken"]

Register(t) ==
    /\ lock = t
    /\ ~CanProceed(t)
    /\ IF t \in Tx THEN pending[t] > 0 ELSE TRUE
    /\ pc' = [pc EXCEPT ![t] = "registered"]
    /\ observed' = [observed EXCEPT ![t] = seq[Side(t)]]
    /\ waiters' = [waiters EXCEPT ![Side(t)] = @ + 1]
    /\ lock' = 0
    /\ UNCHANGED <<ring, head, tail, count, history, delivered, pending, refs, closed, seq, freed>>

EnterFutex(t) ==
    /\ pc[t] = "registered"
    /\ pc' = [pc EXCEPT ![t] = IF observed[t] = seq[Side(t)] /\ ~CanProceed(t) THEN "parked" ELSE "woken"]
    /\ UNCHANGED <<lock, ring, head, tail, count, history, delivered, pending, refs, closed,
                   seq, observed, waiters, freed>>

ReturnFromFutex(t) ==
    /\ pc[t] \in {"parked", "woken"}
    /\ pc' = [pc EXCEPT ![t] = "retry"]
    /\ waiters' = [waiters EXCEPT ![Side(t)] = @ - 1]
    /\ UNCHANGED <<lock, ring, head, tail, count, history, delivered, pending, refs, closed, seq, observed, freed>>

Timeout(t) ==
    /\ pc[t] \in Waiting
    /\ waiters' = [waiters EXCEPT ![Side(t)] = @ - 1]
    /\ LET stages == [pc EXCEPT ![t] = "ready"]
           parked == {u \in Threads : Side(u) = Side(t) /\ stages[u] = "parked"}
       IN IF ForwardWakeOnTimeout /\ waiters[Side(t)] > 1 /\ parked # {}
          THEN \E u \in parked : pc' = [stages EXCEPT ![u] = "woken"]
          ELSE pc' = stages
    /\ UNCHANGED <<lock, ring, head, tail, count, history, delivered, pending, refs, closed,
                   seq, observed, freed>>

Send(t) ==
    /\ lock = t
    /\ pending[t] > 0
    /\ CanProceed(t)
    /\ pending' = [pending EXCEPT ![t] = @ - 1]
    /\ IF closed["rx"]
          THEN /\ pc' = [pc EXCEPT ![t] = "ready"]
               /\ UNCHANGED <<ring, tail, count, history, seq>>
          ELSE LET item == 2 * (t - 1) + pending[t]
               IN /\ ring' = [ring EXCEPT ![tail] = item]
                  /\ tail' = (tail + 1) % Capacity
                  /\ count' = count + 1
                  /\ history' = Append(history, item)
                  /\ Signal("rx", FALSE, [pc EXCEPT ![t] = "ready"])
    /\ lock' = 0
    /\ UNCHANGED <<head, delivered, refs, closed, observed, waiters, freed>>

Recv(t) ==
    /\ lock = t
    /\ CanProceed(t)
    /\ IF count = 0
          THEN /\ pc' = [pc EXCEPT ![t] = "ready"]
               /\ UNCHANGED <<ring, head, count, delivered, seq>>
          ELSE /\ ring' = [ring EXCEPT ![head] = 0]
               /\ head' = (head + 1) % Capacity
               /\ count' = count - 1
               /\ delivered' = Append(delivered, ring[head])
               /\ Signal("tx", FALSE, [pc EXCEPT ![t] = "ready"])
    /\ lock' = 0
    /\ UNCHANGED <<tail, history, pending, refs, closed, observed, waiters, freed>>

Unlock(t) ==
    /\ lock = t
    /\ pc[t] = "ready"
    /\ lock' = 0
    /\ UNCHANGED <<pc, ring, head, tail, count, history, delivered, pending, refs, closed,
                   seq, observed, waiters, freed>>

Clone(t) ==
    /\ lock = t
    /\ pc[t] = "ready"
    /\ t \in {1, 3}
    /\ pc[t + 1] = "absent"
    /\ pc' = [pc EXCEPT ![t + 1] = "ready"]
    /\ refs' = [refs EXCEPT ![Side(t)] = @ + 1]
    /\ lock' = 0
    /\ UNCHANGED <<ring, head, tail, count, history, delivered, pending, closed, seq, observed, waiters, freed>>

Disconnect(t) ==
    /\ lock = t
    /\ pc[t] = "ready"
    /\ ~closed["rx"]
    /\ closed' = [closed EXCEPT !["rx"] = TRUE]
    /\ Signal("tx", TRUE, pc)
    /\ lock' = 0
    /\ UNCHANGED <<ring, head, tail, count, history, delivered, pending, refs, observed, waiters, freed>>

Close(t) ==
    /\ lock = t
    /\ pc[t] = "ready"
    /\ refs' = [refs EXCEPT ![Side(t)] = @ - 1]
    /\ LET stages == [pc EXCEPT ![t] = "closing"]
       IN IF refs'[Side(t)] = 0 /\ ~closed[Side(t)]
          THEN /\ closed' = [closed EXCEPT ![Side(t)] = TRUE]
               /\ Signal(IF t \in Tx THEN "rx" ELSE "tx", ~WakeOneOnClose, stages)
          ELSE /\ pc' = stages
               /\ UNCHANGED <<closed, seq>>
    /\ lock' = 0
    /\ UNCHANGED <<ring, head, tail, count, history, delivered, pending, observed, waiters, freed>>

Release(t) ==
    /\ pc[t] = "closing"
    /\ pc' = [pc EXCEPT ![t] = "done"]
    /\ freed' = (IF EarlyRingFree THEN refs["rx"] = 0 ELSE
                  \A u \in Threads : pc'[u] \in {"absent", "done"})
    /\ UNCHANGED <<lock, ring, head, tail, count, history, delivered, pending, refs, closed,
                   seq, observed, waiters>>

Next ==
    \E t \in Threads :
        Acquire(t) \/ Register(t) \/ EnterFutex(t) \/ ReturnFromFutex(t) \/ Timeout(t) \/
        Unlock(t) \/ Clone(t) \/ Close(t) \/ Release(t) \/
        (IF t \in Tx THEN Send(t) ELSE Recv(t) \/ Disconnect(t))

Spec == Init /\ [][Next]_vars

TypeOK ==
    /\ pc \in [Threads -> {"ready", "retry", "absent", "registered", "parked", "woken", "closing", "done"}]
    /\ lock \in Threads \cup {0}
    /\ pending \in [Tx -> 0..2]
    /\ history \in UNION {[1..i -> Messages] : i \in 0..4}
    /\ delivered \in UNION {[1..i -> Messages] : i \in 0..4}
    /\ ring \in [Slots -> Messages \cup {0}]
    /\ head \in Slots
    /\ tail \in Slots
    /\ count \in Nat
    /\ tail = (head + count) % Capacity
    /\ closed \in [Sides -> BOOLEAN]
    /\ seq \in [Sides -> Nat]
    /\ observed \in [Threads -> Nat]
    /\ refs = [s \in Sides |-> Cardinality({t \in Threads :
                      Side(t) = s /\ pc[t] \notin {"absent", "closing", "done"}})]
    /\ waiters = [s \in Sides |-> Cardinality({t \in Threads :
                      Side(t) = s /\ pc[t] \in Waiting})]

CapacityBound == count <= Capacity
FIFOAndConservation == history = delivered \o Queue
NoParkedAfterClose ==
    \A t \in Threads : pc[t] = "parked" =>
        IF t \in Tx THEN ~closed["rx"] ELSE ~closed["tx"]
NoStrandedWaiter ==
    \A t \in Threads :
        (pc[t] = "parked" /\ CanProceed(t)) =>
            \E u \in Threads :
                Side(u) = Side(t) /\ pc[u] \in {"ready", "registered", "woken", "retry"}
NoLostSignalOnTimeout ==
    \A t \in Threads :
        (pc[t] = "parked" /\ CanProceed(t)) =>
            \E u \in Threads :
                Side(u) = Side(t) /\ pc[u] \in {"registered", "woken", "retry"}
NoUseAfterFree == freed <=> (\A t \in Threads : pc[t] \in {"absent", "done"})

NotReachedFull == count < Capacity
NotReachedTwoParked ==
    ~((\A t \in Rx : pc[t] = "parked") /\ refs["tx"] = 2)
NotReachedFreed == ~freed
NotReachedFullClose == ~(refs["rx"] = 0 /\ count = Capacity)
=============================================================================
