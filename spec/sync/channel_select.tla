---------------------------- MODULE channel_select ----------------------------
EXTENDS Naturals, FiniteSets

CONSTANTS SkipPostAttachCheck, SkipDetachOnWake, IgnoreCloseWake

Channels == {1, 2}
\* Actor IDs: 1 = producer on ch1, 2 = consumer on ch2, 3 = canceler, 4 = Select
P1 == 1
C2 == 2
Canceler == 3
Sel == 4
Actors == {P1, C2, Canceler, Sel}

VARIABLES
    \* Channel 1 (watched for recv: starts empty, ready when count = 1 or closed)
    \* Channel 2 (watched for send: starts full, ready when count = 0 or closed)
    count, closed, chLock, chNode,
    \* Cancel state (inline Cancel with Dekker SeqCst select_waiters + select_lock)
    cancelState, cancelWaiters, cancelLock, cancelNode, cancelPc,
    \* Concurrent producers/consumers PCs
    p1Pc, c2Pc,
    \* Select state
    selPc, selSignal, selResult,
    \* Witness flags
    sawParkedReadyWake, sawCloseWake, sawCancelWake, sawTimeout, sawMultiReady

vars == <<count, closed, chLock, chNode,
          cancelState, cancelWaiters, cancelLock, cancelNode, cancelPc,
          p1Pc, c2Pc,
          selPc, selSignal, selResult,
          sawParkedReadyWake, sawCloseWake, sawCancelWake, sawTimeout, sawMultiReady>>

Ready(c) ==
    IF c = 1 THEN count[1] > 0 \/ closed[1]
    ELSE count[2] < 1 \/ closed[2]

LocksHeldBy(a) ==
    (IF chLock[1] = a THEN 1 ELSE 0) +
    (IF chLock[2] = a THEN 1 ELSE 0) +
    (IF cancelLock = a THEN 1 ELSE 0)

Init ==
    /\ count = [c \in Channels |-> IF c = 1 THEN 0 ELSE 1]
    /\ closed = [c \in Channels |-> FALSE]
    /\ chLock = [c \in Channels |-> 0]
    /\ chNode = [c \in Channels |-> FALSE]
    /\ cancelState = 0
    /\ cancelWaiters = 0
    /\ cancelLock = 0
    /\ cancelNode = FALSE
    /\ cancelPc = "idle"
    /\ p1Pc = "idle"
    /\ c2Pc = "idle"
    /\ selPc = "idle"
    /\ selSignal = 0
    /\ selResult = "none"
    /\ sawParkedReadyWake = FALSE
    /\ sawCloseWake = FALSE
    /\ sawCancelWake = FALSE
    /\ sawTimeout = FALSE
    /\ sawMultiReady = FALSE

\* ---- Channel 1 producer (send or close) ----
P1Lock ==
    /\ p1Pc = "idle"
    /\ chLock[1] = 0
    /\ chLock' = [chLock EXCEPT ![1] = P1]
    /\ p1Pc' = "locked"
    /\ UNCHANGED <<count, closed, chNode,
                   cancelState, cancelWaiters, cancelLock, cancelNode, cancelPc,
                   c2Pc, selPc, selSignal, selResult,
                   sawParkedReadyWake, sawCloseWake, sawCancelWake, sawTimeout, sawMultiReady>>

P1Send ==
    /\ p1Pc = "locked"
    /\ chLock[1] = P1
    /\ count[1] = 0
    /\ ~closed[1]
    /\ count' = [count EXCEPT ![1] = 1]
    /\ selSignal' = IF chNode[1] THEN 1 ELSE selSignal
    /\ chLock' = [chLock EXCEPT ![1] = 0]
    /\ p1Pc' = "done"
    /\ sawParkedReadyWake' = (sawParkedReadyWake \/ (chNode[1] /\ selPc = "parked"))
    /\ sawMultiReady' = (sawMultiReady \/ Ready(2))
    /\ UNCHANGED <<closed, chNode,
                   cancelState, cancelWaiters, cancelLock, cancelNode, cancelPc,
                   c2Pc, selPc, selResult, sawCloseWake, sawCancelWake, sawTimeout>>

P1Close ==
    /\ p1Pc = "locked"
    /\ chLock[1] = P1
    /\ ~closed[1]
    /\ closed' = [closed EXCEPT ![1] = TRUE]
    /\ selSignal' = IF (~IgnoreCloseWake /\ chNode[1]) THEN 1 ELSE selSignal
    /\ chLock' = [chLock EXCEPT ![1] = 0]
    /\ p1Pc' = "done"
    /\ sawCloseWake' = (sawCloseWake \/ (~IgnoreCloseWake /\ chNode[1] /\ selPc = "parked"))
    /\ sawMultiReady' = (sawMultiReady \/ Ready(2))
    /\ UNCHANGED <<count, chNode,
                   cancelState, cancelWaiters, cancelLock, cancelNode, cancelPc,
                   c2Pc, selPc, selResult, sawParkedReadyWake, sawCancelWake, sawTimeout>>

\* ---- Channel 2 consumer (recv or close) ----
C2Lock ==
    /\ c2Pc = "idle"
    /\ chLock[2] = 0
    /\ chLock' = [chLock EXCEPT ![2] = C2]
    /\ c2Pc' = "locked"
    /\ UNCHANGED <<count, closed, chNode,
                   cancelState, cancelWaiters, cancelLock, cancelNode, cancelPc,
                   p1Pc, selPc, selSignal, selResult,
                   sawParkedReadyWake, sawCloseWake, sawCancelWake, sawTimeout, sawMultiReady>>

C2Recv ==
    /\ c2Pc = "locked"
    /\ chLock[2] = C2
    /\ count[2] = 1
    /\ ~closed[2]
    /\ count' = [count EXCEPT ![2] = 0]
    /\ selSignal' = IF chNode[2] THEN 1 ELSE selSignal
    /\ chLock' = [chLock EXCEPT ![2] = 0]
    /\ c2Pc' = "done"
    /\ sawParkedReadyWake' = (sawParkedReadyWake \/ (chNode[2] /\ selPc = "parked"))
    /\ sawMultiReady' = (sawMultiReady \/ Ready(1))
    /\ UNCHANGED <<closed, chNode,
                   cancelState, cancelWaiters, cancelLock, cancelNode, cancelPc,
                   p1Pc, selPc, selResult, sawCloseWake, sawCancelWake, sawTimeout>>

C2Close ==
    /\ c2Pc = "locked"
    /\ chLock[2] = C2
    /\ ~closed[2]
    /\ closed' = [closed EXCEPT ![2] = TRUE]
    /\ selSignal' = IF (~IgnoreCloseWake /\ chNode[2]) THEN 1 ELSE selSignal
    /\ chLock' = [chLock EXCEPT ![2] = 0]
    /\ c2Pc' = "done"
    /\ sawCloseWake' = (sawCloseWake \/ (~IgnoreCloseWake /\ chNode[2] /\ selPc = "parked"))
    /\ sawMultiReady' = (sawMultiReady \/ Ready(1))
    /\ UNCHANGED <<count, chNode,
                   cancelState, cancelWaiters, cancelLock, cancelNode, cancelPc,
                   p1Pc, selPc, selResult, sawParkedReadyWake, sawCancelWake, sawTimeout>>

\* ---- Cancel actor (matches Cancel.cancel() SeqCst Dekker + select_lock) ----
CancelStore ==
    /\ cancelPc = "idle"
    /\ cancelState' = 1
    /\ cancelPc' = "stored"
    /\ UNCHANGED <<count, closed, chLock, chNode,
                   cancelWaiters, cancelLock, cancelNode,
                   p1Pc, c2Pc, selPc, selSignal, selResult,
                   sawParkedReadyWake, sawCloseWake, sawCancelWake, sawTimeout, sawMultiReady>>

CancelCheckAndLock ==
    /\ cancelPc = "stored"
    /\ IF cancelWaiters = 0
       THEN /\ cancelPc' = "done"
            /\ UNCHANGED cancelLock
       ELSE /\ cancelLock = 0
            /\ cancelLock' = Canceler
            /\ cancelPc' = "waking"
    /\ UNCHANGED <<count, closed, chLock, chNode,
                   cancelState, cancelWaiters, cancelNode,
                   p1Pc, c2Pc, selPc, selSignal, selResult,
                   sawParkedReadyWake, sawCloseWake, sawCancelWake, sawTimeout, sawMultiReady>>

CancelWakeAndUnlock ==
    /\ cancelPc = "waking"
    /\ cancelLock = Canceler
    /\ selSignal' = IF cancelNode THEN 1 ELSE selSignal
    /\ sawCancelWake' = (sawCancelWake \/ (cancelNode /\ selPc = "parked"))
    /\ cancelLock' = 0
    /\ cancelPc' = "done"
    /\ UNCHANGED <<count, closed, chLock, chNode,
                   cancelState, cancelWaiters, cancelNode,
                   p1Pc, c2Pc, selPc, selResult,
                   sawParkedReadyWake, sawCloseWake, sawTimeout, sawMultiReady>>

\* ---- Select thread ----
SelStart ==
    /\ selPc = "idle"
    /\ selSignal' = 0
    /\ selPc' = "lock_cancel"
    /\ UNCHANGED <<count, closed, chLock, chNode,
                   cancelState, cancelWaiters, cancelLock, cancelNode, cancelPc,
                   p1Pc, c2Pc, selResult,
                   sawParkedReadyWake, sawCloseWake, sawCancelWake, sawTimeout, sawMultiReady>>

SelLockCancel ==
    /\ selPc = "lock_cancel"
    /\ cancelLock = 0
    /\ cancelLock' = Sel
    /\ cancelWaiters' = cancelWaiters + 1
    /\ selPc' = "attach_cancel"
    /\ UNCHANGED <<count, closed, chLock, chNode,
                   cancelState, cancelNode, cancelPc,
                   p1Pc, c2Pc, selSignal, selResult,
                   sawParkedReadyWake, sawCloseWake, sawCancelWake, sawTimeout, sawMultiReady>>

SelAttachCancel ==
    /\ selPc = "attach_cancel"
    /\ cancelLock = Sel
    /\ IF (~SkipPostAttachCheck /\ cancelState = 1)
       THEN /\ cancelWaiters' = cancelWaiters - 1
            /\ cancelLock' = 0
            /\ selResult' = "ready_cancel"
            /\ selPc' = "done"
            /\ UNCHANGED cancelNode
       ELSE /\ cancelNode' = TRUE
            /\ cancelLock' = 0
            /\ selPc' = "lock_ch1"
            /\ UNCHANGED <<cancelWaiters, selResult>>
    /\ UNCHANGED <<count, closed, chLock, chNode,
                   cancelState, cancelPc,
                   p1Pc, c2Pc, selSignal,
                   sawParkedReadyWake, sawCloseWake, sawCancelWake, sawTimeout, sawMultiReady>>

SelLockCh1 ==
    /\ selPc = "lock_ch1"
    /\ chLock[1] = 0
    /\ chLock' = [chLock EXCEPT ![1] = Sel]
    /\ selPc' = "attach_ch1"
    /\ UNCHANGED <<count, closed, chNode,
                   cancelState, cancelWaiters, cancelLock, cancelNode, cancelPc,
                   p1Pc, c2Pc, selSignal, selResult,
                   sawParkedReadyWake, sawCloseWake, sawCancelWake, sawTimeout, sawMultiReady>>

SelAttachCh1 ==
    /\ selPc = "attach_ch1"
    /\ chLock[1] = Sel
    /\ IF (~SkipPostAttachCheck /\ Ready(1))
       THEN /\ chLock' = [chLock EXCEPT ![1] = 0]
            /\ selResult' = "ready_ch1"
            /\ selPc' = "detach_ch1"
            /\ UNCHANGED chNode
       ELSE /\ chNode' = [chNode EXCEPT ![1] = TRUE]
            /\ chLock' = [chLock EXCEPT ![1] = 0]
            /\ selPc' = "lock_ch2"
            /\ UNCHANGED selResult
    /\ UNCHANGED <<count, closed,
                   cancelState, cancelWaiters, cancelLock, cancelNode, cancelPc,
                   p1Pc, c2Pc, selSignal,
                   sawParkedReadyWake, sawCloseWake, sawCancelWake, sawTimeout, sawMultiReady>>

SelLockCh2 ==
    /\ selPc = "lock_ch2"
    /\ chLock[2] = 0
    /\ chLock' = [chLock EXCEPT ![2] = Sel]
    /\ selPc' = "attach_ch2"
    /\ UNCHANGED <<count, closed, chNode,
                   cancelState, cancelWaiters, cancelLock, cancelNode, cancelPc,
                   p1Pc, c2Pc, selSignal, selResult,
                   sawParkedReadyWake, sawCloseWake, sawCancelWake, sawTimeout, sawMultiReady>>

SelAttachCh2 ==
    /\ selPc = "attach_ch2"
    /\ chLock[2] = Sel
    /\ IF (~SkipPostAttachCheck /\ Ready(2))
       THEN /\ chLock' = [chLock EXCEPT ![2] = 0]
            /\ selResult' = "ready_ch2"
            /\ selPc' = "detach_ch1"
            /\ UNCHANGED chNode
       ELSE /\ chNode' = [chNode EXCEPT ![2] = TRUE]
            /\ chLock' = [chLock EXCEPT ![2] = 0]
            /\ selPc' = "enter_park"
            /\ UNCHANGED selResult
    /\ UNCHANGED <<count, closed,
                   cancelState, cancelWaiters, cancelLock, cancelNode, cancelPc,
                   p1Pc, c2Pc, selSignal,
                   sawParkedReadyWake, sawCloseWake, sawCancelWake, sawTimeout, sawMultiReady>>

SelEnterPark ==
    /\ selPc = "enter_park"
    /\ IF selSignal = 1
       THEN /\ selResult' = "woken"
            /\ selPc' = "detach_ch1"
       ELSE /\ selPc' = "parked"
            /\ UNCHANGED selResult
    /\ UNCHANGED <<count, closed, chLock, chNode,
                   cancelState, cancelWaiters, cancelLock, cancelNode, cancelPc,
                   p1Pc, c2Pc, selSignal,
                   sawParkedReadyWake, sawCloseWake, sawCancelWake, sawTimeout, sawMultiReady>>

SelUnpark ==
    /\ selPc = "parked"
    /\ selSignal = 1
    /\ selResult' = "woken"
    /\ selPc' = "detach_ch1"
    /\ UNCHANGED <<count, closed, chLock, chNode,
                   cancelState, cancelWaiters, cancelLock, cancelNode, cancelPc,
                   p1Pc, c2Pc, selSignal,
                   sawParkedReadyWake, sawCloseWake, sawCancelWake, sawTimeout, sawMultiReady>>

SelTimeout ==
    /\ selPc = "parked"
    /\ selResult' = "timeout"
    /\ sawTimeout' = TRUE
    /\ selPc' = "detach_ch1"
    /\ UNCHANGED <<count, closed, chLock, chNode,
                   cancelState, cancelWaiters, cancelLock, cancelNode, cancelPc,
                   p1Pc, c2Pc, selSignal,
                   sawParkedReadyWake, sawCloseWake, sawCancelWake, sawMultiReady>>

SelDetachCh1 ==
    /\ selPc = "detach_ch1"
    /\ IF SkipDetachOnWake /\ selResult = "ready_ch2"
       THEN /\ selPc' = "detach_ch2"
            /\ UNCHANGED <<chLock, chNode>>
       ELSE IF chNode[1]
            THEN /\ chLock[1] = 0
                 /\ chNode' = [chNode EXCEPT ![1] = FALSE]
                 /\ selPc' = "detach_ch2"
                 /\ UNCHANGED chLock
            ELSE /\ selPc' = "detach_ch2"
                 /\ UNCHANGED <<chLock, chNode>>
    /\ UNCHANGED <<count, closed,
                   cancelState, cancelWaiters, cancelLock, cancelNode, cancelPc,
                   p1Pc, c2Pc, selSignal, selResult,
                   sawParkedReadyWake, sawCloseWake, sawCancelWake, sawTimeout, sawMultiReady>>

SelDetachCh2 ==
    /\ selPc = "detach_ch2"
    /\ IF chNode[2]
       THEN /\ chLock[2] = 0
            /\ chNode' = [chNode EXCEPT ![2] = FALSE]
            /\ selPc' = "detach_cancel"
            /\ UNCHANGED chLock
       ELSE /\ selPc' = "detach_cancel"
            /\ UNCHANGED <<chLock, chNode>>
    /\ UNCHANGED <<count, closed,
                   cancelState, cancelWaiters, cancelLock, cancelNode, cancelPc,
                   p1Pc, c2Pc, selSignal, selResult,
                   sawParkedReadyWake, sawCloseWake, sawCancelWake, sawTimeout, sawMultiReady>>

SelDetachCancel ==
    /\ selPc = "detach_cancel"
    /\ IF cancelNode
       THEN /\ cancelLock = 0
            /\ cancelNode' = FALSE
            /\ cancelWaiters' = cancelWaiters - 1
            /\ selPc' = "done"
            /\ UNCHANGED cancelLock
       ELSE /\ selPc' = "done"
            /\ UNCHANGED <<cancelLock, cancelNode, cancelWaiters>>
    /\ UNCHANGED <<count, closed, chLock, chNode,
                   cancelState, cancelPc,
                   p1Pc, c2Pc, selSignal, selResult,
                   sawParkedReadyWake, sawCloseWake, sawCancelWake, sawTimeout, sawMultiReady>>

SelStutterDone ==
    /\ selPc = "done"
    /\ UNCHANGED vars

Next ==
    \/ P1Lock \/ P1Send \/ P1Close
    \/ C2Lock \/ C2Recv \/ C2Close
    \/ CancelStore \/ CancelCheckAndLock \/ CancelWakeAndUnlock
    \/ SelStart \/ SelLockCancel \/ SelAttachCancel
    \/ SelLockCh1 \/ SelAttachCh1 \/ SelLockCh2 \/ SelAttachCh2
    \/ SelEnterPark \/ SelUnpark \/ SelTimeout
    \/ SelDetachCh1 \/ SelDetachCh2 \/ SelDetachCancel
    \/ SelStutterDone

Spec == Init /\ [][Next]_vars

TypeOK ==
    /\ count \in [Channels -> 0..1]
    /\ closed \in [Channels -> BOOLEAN]
    /\ chLock \in [Channels -> Actors \cup {0}]
    /\ chNode \in [Channels -> BOOLEAN]
    /\ cancelState \in 0..1
    /\ cancelWaiters \in 0..1
    /\ cancelLock \in Actors \cup {0}
    /\ cancelNode \in BOOLEAN
    /\ cancelPc \in {"idle", "stored", "waking", "done"}
    /\ p1Pc \in {"idle", "locked", "done"}
    /\ c2Pc \in {"idle", "locked", "done"}
    /\ selPc \in {"idle", "lock_cancel", "attach_cancel", "lock_ch1", "attach_ch1",
                  "lock_ch2", "attach_ch2", "enter_park", "parked",
                  "detach_ch1", "detach_ch2", "detach_cancel", "done"}
    /\ selSignal \in 0..1
    /\ selResult \in {"none", "ready_cancel", "ready_ch1", "ready_ch2", "woken", "timeout"}

\* Safety 1: No actor ever holds more than one lock at a time (lock depth <= 1 => no ABBA cycle).
NoDeadlockLockOrder ==
    \A a \in Actors : LocksHeldBy(a) <= 1

\* Safety 2: Once Select finishes (or is idle), zero channels or cancel still point to its waiter node.
NoDanglingSelectNode ==
    selPc \in {"idle", "done"} =>
        /\ ~chNode[1]
        /\ ~chNode[2]
        /\ ~cancelNode
        /\ cancelWaiters = 0

\* Safety 3: Select is never stuck parked with selSignal = 0 when any watched channel is ready/closed
\* or Cancel has completed notification.
WakeIfAnyWatchedReady ==
    (selPc = "parked" /\ selSignal = 0) =>
        /\ (chLock[1] = 0 => ~Ready(1))
        /\ (chLock[2] = 0 => ~Ready(2))
        /\ ((cancelPc = "done" /\ cancelLock = 0) => cancelState = 0)

\* Reachability witnesses (each must be violated under `reaches`)
NotReachedParkedReadyWake == ~sawParkedReadyWake
NotReachedCloseWake == ~sawCloseWake
NotReachedCancelWake == ~sawCancelWake
NotReachedTimeout == ~sawTimeout
NotReachedMultiConcurrentWake == ~sawMultiReady
=============================================================================
