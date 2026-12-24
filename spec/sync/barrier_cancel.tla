---------------------------- MODULE barrier_cancel ----------------------------
EXTENDS Naturals, FiniteSets

CONSTANTS Parties, MaxGen, BarrierWakeOne, BarrierPublishGenBeforeReset, CancelSkipRecheck

BThreads == 1..Parties
CWaiters == {1, 2}

VARIABLES mode,
          bPc, bPhase, bMyGen, bStateGen, bArrived, bGen, bWake, bArrivals, bLeaders,
          cState, cWaiters, cWake, cCanceler, cPc

bVars == <<bPc, bPhase, bMyGen, bStateGen, bArrived, bGen, bWake, bArrivals, bLeaders>>
cVars == <<cState, cWaiters, cWake, cCanceler, cPc>>
vars == <<mode, bVars, cVars>>

Init ==
    /\ mode \in {"barrier", "cancel"}
    /\ bPc = [t \in BThreads |-> "idle"]
    /\ bPhase = [t \in BThreads |-> 0]
    /\ bMyGen = [t \in BThreads |-> 0]
    /\ bStateGen = 0
    /\ bArrived = 0
    /\ bGen = 0
    /\ bWake = 0
    /\ bArrivals = [g \in 0..(MaxGen - 1) |-> 0]
    /\ bLeaders = [g \in 0..(MaxGen - 1) |-> 0]
    /\ cState = 0
    /\ cWaiters = 0
    /\ cWake = FALSE
    /\ cCanceler = "idle"
    /\ cPc = [w \in CWaiters |-> "idle"]

BarrierArrive(t) ==
    /\ mode = "barrier"
    /\ bPc[t] = "idle"
    /\ bPhase[t] < MaxGen
    /\ bGen < MaxGen
    /\ (BarrierPublishGenBeforeReset \/ bStateGen = bGen)
    /\ LET g == bGen
           nextArrived == bArrived + 1
       IN /\ bArrivals' = [bArrivals EXCEPT ![g] = @ + 1]
          /\ bMyGen' = [bMyGen EXCEPT ![t] = g]
          /\ IF BarrierPublishGenBeforeReset
             THEN IF nextArrived >= Parties
                  THEN /\ bArrived' = IF nextArrived > Parties THEN Parties ELSE nextArrived
                       /\ bLeaders' = [bLeaders EXCEPT ![g] = @ + 1]
                       /\ bPc' = [bPc EXCEPT ![t] = "publish_gen"]
                       /\ UNCHANGED bStateGen
                  ELSE /\ bArrived' = nextArrived
                       /\ bPc' = [bPc EXCEPT ![t] = "arrived_wait"]
                       /\ UNCHANGED <<bStateGen, bLeaders>>
             ELSE IF nextArrived = Parties
                  THEN /\ bArrived' = 0
                       /\ bStateGen' = bStateGen + 1
                       /\ bLeaders' = [bLeaders EXCEPT ![g] = @ + 1]
                       /\ bPc' = [bPc EXCEPT ![t] = "publish_gen"]
                  ELSE /\ bArrived' = nextArrived
                       /\ bPc' = [bPc EXCEPT ![t] = "arrived_wait"]
                       /\ UNCHANGED <<bStateGen, bLeaders>>
    /\ UNCHANGED <<mode, bPhase, bGen, bWake, cVars>>

BarrierPublishGen(t) ==
    /\ mode = "barrier"
    /\ bPc[t] = "publish_gen"
    /\ bGen < MaxGen
    /\ bGen' = bGen + 1
    /\ bWake' = bWake + 1
    /\ IF BarrierPublishGenBeforeReset
       THEN /\ bStateGen' = IF bStateGen < MaxGen THEN bStateGen + 1 ELSE bStateGen
            /\ bPc' = [bPc EXCEPT ![t] = "reset_arrived"]
            /\ UNCHANGED bPhase
       ELSE /\ bPhase' = [bPhase EXCEPT ![t] = @ + 1]
            /\ bPc' = [bPc EXCEPT ![t] = IF bPhase[t] + 1 = MaxGen THEN "done" ELSE "idle"]
            /\ UNCHANGED bStateGen
    /\ UNCHANGED <<mode, bMyGen, bArrived, bArrivals, bLeaders, cVars>>

BarrierResetArrived(t) ==
    /\ mode = "barrier"
    /\ bPc[t] = "reset_arrived"
    /\ bArrived' = 0
    /\ bPhase' = [bPhase EXCEPT ![t] = @ + 1]
    /\ bPc' = [bPc EXCEPT ![t] = IF bPhase[t] + 1 = MaxGen THEN "done" ELSE "idle"]
    /\ UNCHANGED <<mode, bMyGen, bStateGen, bGen, bWake, bArrivals, bLeaders, cVars>>

BarrierWaitOrPark(t) ==
    /\ mode = "barrier"
    /\ bPc[t] = "arrived_wait"
    /\ IF bGen # bMyGen[t]
       THEN /\ bPhase' = [bPhase EXCEPT ![t] = @ + 1]
            /\ bPc' = [bPc EXCEPT ![t] = IF bPhase[t] + 1 = MaxGen THEN "done" ELSE "idle"]
       ELSE /\ bPc' = [bPc EXCEPT ![t] = "parked"]
            /\ UNCHANGED bPhase
    /\ UNCHANGED <<mode, bMyGen, bStateGen, bArrived, bGen, bWake, bArrivals, bLeaders, cVars>>

BarrierWakeDeliver ==
    /\ mode = "barrier"
    /\ bWake > 0
    /\ bWake' = bWake - 1
    /\ LET parked == {u \in BThreads : bPc[u] = "parked"}
       IN IF parked = {}
          THEN UNCHANGED bPc
          ELSE IF BarrierWakeOne
               THEN \E u \in parked : bPc' = [bPc EXCEPT ![u] = "arrived_wait"]
               ELSE bPc' = [u \in BThreads |-> IF u \in parked THEN "arrived_wait" ELSE bPc[u]]
    /\ UNCHANGED <<mode, bPhase, bMyGen, bStateGen, bArrived, bGen, bArrivals, bLeaders, cVars>>

BarrierSpurious(t) ==
    /\ mode = "barrier"
    /\ bPc[t] = "parked"
    /\ bPc' = [bPc EXCEPT ![t] = "arrived_wait"]
    /\ UNCHANGED <<mode, bPhase, bMyGen, bStateGen, bArrived, bGen, bWake, bArrivals, bLeaders, cVars>>

BarrierStep ==
    \/ \E t \in BThreads :
        BarrierArrive(t) \/ BarrierPublishGen(t) \/ BarrierResetArrived(t) \/
        BarrierWaitOrPark(t) \/ BarrierSpurious(t)
    \/ BarrierWakeDeliver

CancelFastPath(w) ==
    /\ mode = "cancel"
    /\ cPc[w] = "idle"
    /\ cState = 1
    /\ cPc' = [cPc EXCEPT ![w] = "done_canceled"]
    /\ UNCHANGED <<mode, bVars, cState, cWaiters, cWake, cCanceler>>

CancelRegister(w) ==
    /\ mode = "cancel"
    /\ cPc[w] = "idle"
    /\ cState = 0
    /\ cWaiters' = cWaiters + 1
    /\ cPc' = [cPc EXCEPT ![w] = IF CancelSkipRecheck THEN "checked" ELSE "registered"]
    /\ UNCHANGED <<mode, bVars, cState, cWake, cCanceler>>

CancelRecheck(w) ==
    /\ mode = "cancel"
    /\ cPc[w] = "registered"
    /\ cPc' = [cPc EXCEPT ![w] = IF cState = 1 THEN "unreg_cancel" ELSE "checked"]
    /\ UNCHANGED <<mode, bVars, cState, cWaiters, cWake, cCanceler>>

CancelPark(w) ==
    /\ mode = "cancel"
    /\ cPc[w] = "checked"
    /\ IF CancelSkipRecheck
       THEN cPc' = [cPc EXCEPT ![w] = "parked"]
       ELSE IF cState = 0
            THEN cPc' = [cPc EXCEPT ![w] = "parked"]
            ELSE cPc' = [cPc EXCEPT ![w] = "registered"]
    /\ UNCHANGED <<mode, bVars, cState, cWaiters, cWake, cCanceler>>

CancelTimeout(w) ==
    /\ mode = "cancel"
    /\ cPc[w] \in {"checked", "parked"}
    /\ cPc' = [cPc EXCEPT ![w] = IF cState = 1 THEN "unreg_cancel" ELSE "unreg_timeout"]
    /\ UNCHANGED <<mode, bVars, cState, cWaiters, cWake, cCanceler>>

CancelSpurious(w) ==
    /\ mode = "cancel"
    /\ cPc[w] = "parked"
    /\ cPc' = [cPc EXCEPT ![w] = "registered"]
    /\ UNCHANGED <<mode, bVars, cState, cWaiters, cWake, cCanceler>>

CancelUnregister(w) ==
    /\ mode = "cancel"
    /\ cPc[w] \in {"unreg_cancel", "unreg_timeout"}
    /\ cWaiters' = cWaiters - 1
    /\ cPc' = [cPc EXCEPT ![w] = IF cPc[w] = "unreg_cancel" THEN "done_canceled" ELSE "done_timeout"]
    /\ UNCHANGED <<mode, bVars, cState, cWake, cCanceler>>

CancelTrigger ==
    /\ mode = "cancel"
    /\ cCanceler = "idle"
    /\ cState' = 1
    /\ cCanceler' = "stored"
    /\ UNCHANGED <<mode, bVars, cWaiters, cWake, cPc>>

CancelCheckWaiters ==
    /\ mode = "cancel"
    /\ cCanceler = "stored"
    /\ cCanceler' = "done"
    /\ cWake' = (cWaiters > 0)
    /\ UNCHANGED <<mode, bVars, cState, cWaiters, cPc>>

CancelDeliverWake ==
    /\ mode = "cancel"
    /\ cWake
    /\ cWake' = FALSE
    /\ cPc' = [w \in CWaiters |-> IF cPc[w] = "parked" THEN "registered" ELSE cPc[w]]
    /\ UNCHANGED <<mode, bVars, cState, cWaiters, cCanceler>>

CancelIdempotent ==
    /\ mode = "cancel"
    /\ cCanceler = "done"
    /\ cState = 1
    /\ UNCHANGED vars

CancelStep ==
    \/ \E w \in CWaiters :
        CancelFastPath(w) \/ CancelRegister(w) \/ CancelRecheck(w) \/
        CancelPark(w) \/ CancelTimeout(w) \/ CancelSpurious(w) \/ CancelUnregister(w)
    \/ CancelTrigger \/ CancelCheckWaiters \/ CancelDeliverWake \/ CancelIdempotent

Next == BarrierStep \/ CancelStep

Spec == Init /\ [][Next]_vars

TypeOK ==
    /\ mode \in {"barrier", "cancel"}
    /\ bPc \in [BThreads -> {"idle", "arrived_wait", "parked", "publish_gen", "reset_arrived", "done"}]
    /\ bPhase \in [BThreads -> 0..MaxGen]
    /\ bMyGen \in [BThreads -> 0..MaxGen]
    /\ bStateGen \in 0..MaxGen
    /\ bArrived \in 0..Parties
    /\ bGen \in 0..MaxGen
    /\ bWake \in 0..MaxGen
    /\ bArrivals \in [0..(MaxGen - 1) -> 0..(Parties * MaxGen)]
    /\ bLeaders \in [0..(MaxGen - 1) -> 0..(Parties * MaxGen)]
    /\ cState \in 0..1
    /\ cWaiters \in 0..Cardinality(CWaiters)
    /\ cWake \in BOOLEAN
    /\ cCanceler \in {"idle", "stored", "done"}
    /\ cPc \in [CWaiters -> {"idle", "registered", "checked", "parked",
                             "unreg_cancel", "unreg_timeout", "done_canceled", "done_timeout"}]

PhaseSeparation ==
    mode = "barrier" =>
        /\ \A t \in BThreads : \A g \in 0..(MaxGen - 1) :
               bPhase[t] > g => bArrivals[g] = Parties
        /\ \A t, u \in BThreads : bPhase[t] <= bPhase[u] + 1

UniqueLeaderPerGeneration ==
    mode = "barrier" =>
        /\ \A g \in 0..(MaxGen - 1) : bLeaders[g] <= 1
        /\ \A g \in 0..(MaxGen - 1) :
               (\E t \in BThreads : bPhase[t] > g) => bLeaders[g] = 1

NoBarrierLostWakeup ==
    (mode = "barrier" /\ bWake = 0) =>
        \A t \in BThreads : bPc[t] = "parked" => bGen = bMyGen[t]

BarrierArrivalCountExact ==
    mode = "barrier" =>
        bArrived = Cardinality({t \in BThreads :
            bPhase[t] = bStateGen /\ bPc[t] \in {"arrived_wait", "parked"}})

NoParkedAfterCancel ==
    (mode = "cancel" /\ cState = 1 /\ cCanceler = "done" /\ ~cWake) =>
        \A w \in CWaiters : cPc[w] # "parked"

CancelWaitersAccurate ==
    mode = "cancel" =>
        cWaiters = Cardinality({w \in CWaiters :
            cPc[w] \in {"registered", "checked", "parked", "unreg_cancel", "unreg_timeout"}})

NotReachedBarrierTwoPhases ==
    ~(mode = "barrier" /\ \A t \in BThreads : bPhase[t] = MaxGen)

NotReachedBarrierTwoParked ==
    ~(mode = "barrier" /\ Cardinality({t \in BThreads : bPc[t] = "parked"}) = Parties - 1)

NotReachedCancelTwoParkedAndWoken ==
    ~(mode = "cancel" /\ cState = 1 /\ \A w \in CWaiters : cPc[w] = "done_canceled")

NotReachedCancelTimeout ==
    ~(mode = "cancel" /\ \E w \in CWaiters : cPc[w] = "done_timeout")
=============================================================================
