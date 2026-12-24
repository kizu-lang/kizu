---------------------------- MODULE poller_waker ----------------------------
EXTENDS Naturals, FiniteSets

CONSTANTS MaxRounds, MaxWakes, SkipLockOnWake, ClearPendingAfterReturn, EarlyFreeOnPollerClose

Wakers == {1, 2}
PollerId == 3

VARIABLES pollerPc, wakerPc, lock, closed, pending, osArmed, fdOpen,
          refs, freed, wakeAfterClose, unseenWake, waitRounds, wakesStarted,
          sawCoalesced, sawParkedWake, sawClosedWake, pollerFreedBlock, wakerFreedBlock

vars == <<pollerPc, wakerPc, lock, closed, pending, osArmed, fdOpen,
          refs, freed, wakeAfterClose, unseenWake, waitRounds, wakesStarted,
          sawCoalesced, sawParkedWake, sawClosedWake, pollerFreedBlock, wakerFreedBlock>>

Init ==
    /\ pollerPc = "idle"
    /\ wakerPc = [w \in Wakers |-> IF w = 1 THEN "ready" ELSE "absent"]
    /\ lock = 0
    /\ closed = FALSE
    /\ pending = FALSE
    /\ osArmed = FALSE
    /\ fdOpen = TRUE
    /\ refs = 2
    /\ freed = 0
    /\ wakeAfterClose = FALSE
    /\ unseenWake = FALSE
    /\ waitRounds = 0
    /\ wakesStarted = 0
    /\ sawCoalesced = FALSE
    /\ sawParkedWake = FALSE
    /\ sawClosedWake = FALSE
    /\ pollerFreedBlock = FALSE
    /\ wakerFreedBlock = FALSE

PollerWaitEnter ==
    /\ pollerPc = "idle"
    /\ waitRounds < MaxRounds
    /\ IF osArmed
       THEN /\ osArmed' = FALSE
            /\ pollerPc' = "woken"
       ELSE /\ pollerPc' = "parked"
            /\ UNCHANGED osArmed
    /\ UNCHANGED <<wakerPc, lock, closed, pending, fdOpen, refs, freed,
                   wakeAfterClose, unseenWake, waitRounds, wakesStarted,
                   sawCoalesced, sawParkedWake, sawClosedWake, pollerFreedBlock, wakerFreedBlock>>

PollerUnpark ==
    /\ pollerPc = "parked"
    /\ osArmed
    /\ osArmed' = FALSE
    /\ pollerPc' = "woken"
    /\ sawParkedWake' = TRUE
    /\ UNCHANGED <<wakerPc, lock, closed, pending, fdOpen, refs, freed,
                   wakeAfterClose, unseenWake, waitRounds, wakesStarted,
                   sawCoalesced, sawClosedWake, pollerFreedBlock, wakerFreedBlock>>

PollerAckLock ==
    /\ ~ClearPendingAfterReturn
    /\ pollerPc = "woken"
    /\ lock = 0
    /\ lock' = PollerId
    /\ pollerPc' = "draining"
    /\ UNCHANGED <<wakerPc, closed, pending, osArmed, fdOpen, refs, freed,
                   wakeAfterClose, unseenWake, waitRounds, wakesStarted,
                   sawCoalesced, sawParkedWake, sawClosedWake, pollerFreedBlock, wakerFreedBlock>>

PollerAckDone ==
    /\ pollerPc = "draining"
    /\ lock = PollerId
    /\ pending' = FALSE
    /\ unseenWake' = FALSE
    /\ lock' = 0
    /\ waitRounds' = waitRounds + 1
    /\ pollerPc' = "idle"
    /\ UNCHANGED <<wakerPc, closed, osArmed, fdOpen, refs, freed, wakeAfterClose, wakesStarted,
                   sawCoalesced, sawParkedWake, sawClosedWake, pollerFreedBlock, wakerFreedBlock>>

PollerDeliverBeforeClear ==
    /\ ClearPendingAfterReturn
    /\ pollerPc = "woken"
    /\ unseenWake' = FALSE
    /\ waitRounds' = waitRounds + 1
    /\ pollerPc' = "stale_clear"
    /\ UNCHANGED <<wakerPc, lock, closed, pending, osArmed, fdOpen, refs, freed,
                   wakeAfterClose, wakesStarted, sawCoalesced, sawParkedWake, sawClosedWake,
                   pollerFreedBlock, wakerFreedBlock>>

PollerStaleClear ==
    /\ ClearPendingAfterReturn
    /\ pollerPc = "stale_clear"
    /\ lock = 0
    /\ pending' = FALSE
    /\ pollerPc' = "idle"
    /\ UNCHANGED <<wakerPc, lock, closed, osArmed, fdOpen, refs, freed, wakeAfterClose,
                   unseenWake, waitRounds, wakesStarted, sawCoalesced, sawParkedWake,
                   sawClosedWake, pollerFreedBlock, wakerFreedBlock>>

PollerCloseLock ==
    /\ pollerPc = "idle"
    /\ lock = 0
    /\ lock' = PollerId
    /\ closed' = TRUE
    /\ pollerPc' = "closing_fd"
    /\ UNCHANGED <<wakerPc, pending, osArmed, fdOpen, refs, freed, wakeAfterClose,
                   unseenWake, waitRounds, wakesStarted, sawCoalesced, sawParkedWake,
                   sawClosedWake, pollerFreedBlock, wakerFreedBlock>>

PollerCloseFd ==
    /\ pollerPc = "closing_fd"
    /\ lock = PollerId
    /\ lock' = 0
    /\ fdOpen' = FALSE
    /\ osArmed' = FALSE
    /\ pollerPc' = "releasing"
    /\ UNCHANGED <<wakerPc, closed, pending, refs, freed, wakeAfterClose, unseenWake,
                   waitRounds, wakesStarted, sawCoalesced, sawParkedWake, sawClosedWake,
                   pollerFreedBlock, wakerFreedBlock>>

PollerRelease ==
    /\ pollerPc = "releasing"
    /\ refs' = refs - 1
    /\ pollerPc' = "done"
    /\ IF EarlyFreeOnPollerClose \/ refs = 1
       THEN /\ freed' = freed + 1
            /\ pollerFreedBlock' = TRUE
       ELSE /\ UNCHANGED <<freed, pollerFreedBlock>>
    /\ UNCHANGED <<wakerPc, lock, closed, pending, osArmed, fdOpen, wakeAfterClose,
                   unseenWake, waitRounds, wakesStarted, sawCoalesced, sawParkedWake,
                   sawClosedWake, wakerFreedBlock>>

WakeAcquire(w) ==
    /\ wakerPc[w] = "ready"
    /\ wakesStarted < MaxWakes
    /\ (SkipLockOnWake \/ lock = 0)
    /\ lock' = IF SkipLockOnWake THEN lock ELSE w
    /\ wakerPc' = [wakerPc EXCEPT ![w] = "wake_locked"]
    /\ wakesStarted' = wakesStarted + 1
    /\ UNCHANGED <<pollerPc, closed, pending, osArmed, fdOpen, refs, freed, wakeAfterClose,
                   unseenWake, waitRounds, sawCoalesced, sawParkedWake, sawClosedWake,
                   pollerFreedBlock, wakerFreedBlock>>

WakeDecide(w) ==
    /\ wakerPc[w] = "wake_locked"
    /\ (SkipLockOnWake \/ lock = w)
    /\ IF closed
       THEN /\ lock' = IF lock = w THEN 0 ELSE lock
            /\ wakerPc' = [wakerPc EXCEPT ![w] = "ready"]
            /\ sawClosedWake' = TRUE
            /\ UNCHANGED <<pending, unseenWake, sawCoalesced>>
       ELSE IF pending
            THEN /\ lock' = IF lock = w THEN 0 ELSE lock
                 /\ wakerPc' = [wakerPc EXCEPT ![w] = "ready"]
                 /\ unseenWake' = TRUE
                 /\ sawCoalesced' = TRUE
                 /\ UNCHANGED <<pending, sawClosedWake>>
            ELSE /\ pending' = TRUE
                 /\ wakerPc' = [wakerPc EXCEPT ![w] = "wake_syscall"]
                 /\ UNCHANGED <<lock, unseenWake, sawCoalesced, sawClosedWake>>
    /\ UNCHANGED <<pollerPc, closed, osArmed, fdOpen, refs, freed, wakeAfterClose,
                   waitRounds, wakesStarted, sawParkedWake, pollerFreedBlock, wakerFreedBlock>>

WakeSyscall(w) ==
    /\ wakerPc[w] = "wake_syscall"
    /\ (SkipLockOnWake \/ lock = w)
    /\ wakeAfterClose' = (wakeAfterClose \/ ~fdOpen)
    /\ osArmed' = IF fdOpen THEN TRUE ELSE osArmed
    /\ unseenWake' = IF fdOpen THEN TRUE ELSE unseenWake
    /\ lock' = IF lock = w THEN 0 ELSE lock
    /\ wakerPc' = [wakerPc EXCEPT ![w] = "ready"]
    /\ UNCHANGED <<pollerPc, closed, pending, fdOpen, refs, freed, waitRounds, wakesStarted,
                   sawCoalesced, sawParkedWake, sawClosedWake, pollerFreedBlock, wakerFreedBlock>>

WakerClone(w) ==
    /\ wakerPc[w] = "ready"
    /\ w = 1
    /\ wakerPc[2] = "absent"
    /\ refs' = refs + 1
    /\ wakerPc' = [wakerPc EXCEPT ![2] = "ready"]
    /\ UNCHANGED <<pollerPc, lock, closed, pending, osArmed, fdOpen, freed, wakeAfterClose,
                   unseenWake, waitRounds, wakesStarted, sawCoalesced, sawParkedWake,
                   sawClosedWake, pollerFreedBlock, wakerFreedBlock>>

WakerDeinit(w) ==
    /\ wakerPc[w] = "ready"
    /\ refs' = refs - 1
    /\ wakerPc' = [wakerPc EXCEPT ![w] = "done"]
    /\ IF refs = 1
       THEN /\ freed' = freed + 1
            /\ wakerFreedBlock' = TRUE
       ELSE /\ UNCHANGED <<freed, wakerFreedBlock>>
    /\ UNCHANGED <<pollerPc, lock, closed, pending, osArmed, fdOpen, wakeAfterClose,
                   unseenWake, waitRounds, wakesStarted, sawCoalesced, sawParkedWake,
                   sawClosedWake, pollerFreedBlock>>

Next ==
    \/ PollerWaitEnter
    \/ PollerUnpark
    \/ PollerAckLock
    \/ PollerAckDone
    \/ PollerDeliverBeforeClear
    \/ PollerStaleClear
    \/ PollerCloseLock
    \/ PollerCloseFd
    \/ PollerRelease
    \/ \E w \in Wakers :
        WakeAcquire(w) \/ WakeDecide(w) \/ WakeSyscall(w) \/ WakerClone(w) \/ WakerDeinit(w)

Spec == Init /\ [][Next]_vars

LivePoller == IF pollerPc = "done" THEN 0 ELSE 1
LiveWakers == Cardinality({w \in Wakers : wakerPc[w] \notin {"absent", "done"}})

TypeOK ==
    /\ pollerPc \in {"idle", "parked", "woken", "draining", "stale_clear", "closing_fd", "releasing", "done"}
    /\ wakerPc \in [Wakers -> {"absent", "ready", "wake_locked", "wake_syscall", "done"}]
    /\ lock \in ({0, PollerId} \cup Wakers)
    /\ closed \in BOOLEAN
    /\ pending \in BOOLEAN
    /\ osArmed \in BOOLEAN
    /\ fdOpen \in BOOLEAN
    /\ refs = LivePoller + LiveWakers
    /\ freed \in 0..2
    /\ wakeAfterClose \in BOOLEAN
    /\ unseenWake \in BOOLEAN
    /\ waitRounds \in 0..MaxRounds
    /\ wakesStarted \in 0..MaxWakes

NoWakeAfterCloseFd == ~wakeAfterClose

NoLostWakeBeforePark ==
    (pollerPc = "parked" /\ unseenWake /\ ~closed) =>
        (osArmed \/ \E w \in Wakers : wakerPc[w] \in {"wake_locked", "wake_syscall"})

ExactFreeOnce ==
    /\ freed <= 1
    /\ (freed = 1 <=> (pollerPc = "done" /\ \A w \in Wakers : wakerPc[w] \in {"absent", "done"}))
    /\ (freed > 0 => ~(\E w \in Wakers : wakerPc[w] \in {"ready", "wake_locked", "wake_syscall"}))
    /\ (freed > 0 => pollerPc = "done")

NotReachedCoalescedWake == ~sawCoalesced
NotReachedParkedThenWoken == ~sawParkedWake
NotReachedWakeAfterPollerClose == ~sawClosedWake
NotReachedPollerFreesLast == ~(freed = 1 /\ pollerFreedBlock /\ wakerPc[2] = "done")
NotReachedWakerFreesLast == ~(freed = 1 /\ wakerFreedBlock /\ wakerPc[2] = "done")
=============================================================================
