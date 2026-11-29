---- MODULE kizu_core_v1 ----
EXTENDS Naturals, Sequences, FiniteSets

CONSTANTS
    MaxScopeDepth,
    MaxLoopDepth,
    DropRegionDepth,
    DropLexicalFreeze,
    DropDisjointCheck,
    DropTryErrDefer,
    AllowResInRegion,
    DropBranchMerge

VARIABLES
    regDepth,
    resConsumed,
    diverged,
    cScopes,
    bufAlive,
    outerStoredDepths,
    resAlive,
    resHandedToRegion,
    returned,
    rScopes,
    faults,
    done

vars == <<
    regDepth, resConsumed, diverged, cScopes,
    bufAlive, outerStoredDepths, resAlive, resHandedToRegion, returned, rScopes, faults,
    done
>>

staticVars == <<regDepth, resConsumed, diverged, cScopes>>
runVars == <<bufAlive, outerStoredDepths, resAlive, resHandedToRegion, returned, rScopes, faults>>

Places == {"LetBuf", "FieldA", "FieldB", "ScratchBuf"}
MutPlaces == {"FieldA", "FieldB", "ScratchBuf"}
Depth1Places == {"LetBuf", "FieldA", "FieldB"}
ScopeKinds == {"Fn", "Reg", "Block", "With", "Loop", "Then", "Else"}

Faults == {
    "UseAfterFree",
    "RegionEscapeFault",
    "DanglingView",
    "AliasedMutationFault",
    "ResourceLeakAtExit",
    "ResourceLeakOnError",
    "DoubleResourceClose",
    "ResourceInRegionFault"
}

CFrameSet == [
    kind          : ScopeKinds,
    frozen        : SUBSET MutPlaces,
    locked        : SUBSET MutPlaces,
    hasDefer      : BOOLEAN,
    hasErrDefer   : BOOLEAN,
    entryConsumed : BOOLEAN,
    entryDiverged : BOOLEAN,
    thenConsumed  : BOOLEAN,
    thenDiverged  : BOOLEAN
]

RFrameSet == [
    active          : BOOLEAN,
    isLoop          : BOOLEAN,
    defers          : 0..2,
    errDefers       : 0..2,
    validViews      : SUBSET Places,
    staleViews      : SUBSET Places,
    locked          : SUBSET MutPlaces,
    takeThen        : BOOLEAN,
    enteredResAlive : BOOLEAN,
    readOuterViews  : SUBSET MutPlaces,
    mutatedPlaces   : SUBSET MutPlaces
]

TypeOK ==
    /\ regDepth \in {1, 2}
    /\ resConsumed \in BOOLEAN
    /\ diverged \in BOOLEAN
    /\ Len(cScopes) \in 1..MaxScopeDepth
    /\ \A i \in 1..Len(cScopes) : cScopes[i] \in CFrameSet
    /\ bufAlive \in [Places -> BOOLEAN]
    /\ outerStoredDepths \subseteq {1, 2}
    /\ resAlive \in BOOLEAN
    /\ resHandedToRegion \in BOOLEAN
    /\ returned \in BOOLEAN
    /\ Len(rScopes) = Len(cScopes)
    /\ \A i \in 1..Len(rScopes) : rScopes[i] \in RFrameSet
    /\ faults \subseteq Faults
    /\ done \in BOOLEAN

Top(s) == s[Len(s)]
Pop(s) == SubSeq(s, 1, Len(s) - 1)
SetTop(s, x) == [s EXCEPT ![Len(s)] = x]

IsImmutable(p) == p = "LetBuf"
AvailPlaces == IF regDepth = 2 THEN Places ELSE Depth1Places
AvailDepths == IF regDepth = 2 THEN {1, 2} ELSE {1}

CFrame(kind, entryC, entryD, thenC, thenD, locked) == [
    kind          |-> kind,
    frozen        |-> {},
    locked        |-> locked,
    hasDefer      |-> FALSE,
    hasErrDefer   |-> FALSE,
    entryConsumed |-> entryC,
    entryDiverged |-> entryD,
    thenConsumed  |-> thenC,
    thenDiverged  |-> thenD
]

RFrame(active, isLoop, locked, takeThen, enteredResAlive) == [
    active          |-> active,
    isLoop          |-> isLoop,
    defers          |-> 0,
    errDefers       |-> 0,
    validViews      |-> {},
    staleViews      |-> {},
    locked          |-> locked,
    takeThen        |-> takeThen,
    enteredResAlive |-> enteredResAlive,
    readOuterViews  |-> {},
    mutatedPlaces   |-> {}
]

IsFrozen(p) == \E i \in 1..Len(cScopes) : p \in cScopes[i].frozen
IsLocked(p) == \E i \in 1..Len(cScopes) : p \in cScopes[i].locked
AnyDefer == \E i \in 1..Len(cScopes) : cScopes[i].hasDefer
AnyErrDefer == \E i \in 1..Len(cScopes) : cScopes[i].hasErrDefer

LoopDepth == Cardinality({i \in 1..Len(cScopes) : cScopes[i].kind = "Loop"})

CheckPlaceWrite(p) ==
    (IF IsImmutable(p) THEN {"MutateImmutable"} ELSE {})
    \cup (IF (~DropLexicalFreeze) /\ IsFrozen(p) THEN {"Frozen"} ELSE {})
    \cup (IF IsLocked(p) THEN {"AliasedMutation"} ELSE {})

CheckPlaceRead(p) ==
    IF IsLocked(p) THEN {"AliasedMutation"} ELSE {}

RunLive == Top(rScopes).active /\ ~returned
RunIsLocked(p) == \E i \in 1..Len(rScopes) : rScopes[i].active /\ (p \in rScopes[i].locked)

OuterMutViews(rs, idx) ==
    UNION {(rs[k].validViews \cup rs[k].staleViews) \cap MutPlaces : k \in 1..(idx - 1)}

RECURSIVE SumDefersRec(_, _)
SumDefersRec(rs, i) ==
    IF i = 0 THEN 0
    ELSE (IF rs[i].active THEN rs[i].defers ELSE 0) + SumDefersRec(rs, i - 1)
TotalDefers(rs) == SumDefersRec(rs, Len(rs))

RECURSIVE SumErrDefersRec(_, _)
SumErrDefersRec(rs, i) ==
    IF i = 0 THEN 0
    ELSE (IF rs[i].active THEN rs[i].errDefers ELSE 0) + SumErrDefersRec(rs, i - 1)
TotalErrDefers(rs) == SumErrDefersRec(rs, Len(rs))

CloseResN(alive, handed, flts, n) ==
    IF n = 0 THEN <<alive, handed, flts>>
    ELSE IF n = 1 /\ alive /\ ~handed THEN <<FALSE, handed, flts>>
    ELSE <<FALSE, handed, flts \cup {"DoubleResourceClose"}>>

CheckOuterSlots(stored, reg2Alive) ==
    IF (2 \in stored) /\ ~reg2Alive
    THEN {"RegionEscapeFault", "UseAfterFree"}
    ELSE {}

InvalidateViews(rs, places) ==
    [i \in 1..Len(rs) |->
        [rs[i] EXCEPT
            !.validViews    = @ \ places,
            !.staleViews    = @ \cup (rs[i].validViews \cap places),
            !.mutatedPlaces = IF rs[i].isLoop /\ rs[i].active
                              THEN @ \cup (places \cap OuterMutViews(rs, i))
                              ELSE @]]

RecordOuterViewRead(rs, p) ==
    [i \in 1..Len(rs) |->
        IF rs[i].isLoop /\ rs[i].active /\ (p \in OuterMutViews(rs, i))
        THEN [rs[i] EXCEPT !.readOuterViews = @ \cup {p}]
        ELSE rs[i]]

Init ==
    /\ regDepth = 1
    /\ resConsumed = FALSE
    /\ diverged = FALSE
    /\ cScopes = <<CFrame("Fn", FALSE, FALSE, FALSE, FALSE, {})>>
    /\ bufAlive = [p \in Places |-> p /= "ScratchBuf"]
    /\ outerStoredDepths = {}
    /\ resAlive = TRUE
    /\ resHandedToRegion = FALSE
    /\ returned = FALSE
    /\ rScopes = <<RFrame(TRUE, FALSE, {}, FALSE, FALSE)>>
    /\ faults = {}
    /\ done = FALSE

RegionBegin ==
    /\ ~done
    /\ ~diverged
    /\ regDepth = 1
    /\ Len(cScopes) < MaxScopeDepth
    /\ regDepth' = 2
    /\ cScopes' = Append(cScopes, CFrame("Reg", FALSE, FALSE, FALSE, FALSE, {}))
    /\ UNCHANGED <<resConsumed, diverged, done>>
    /\ IF RunLive THEN
          /\ bufAlive' = [bufAlive EXCEPT !["ScratchBuf"] = TRUE]
          /\ rScopes' = Append(rScopes, RFrame(TRUE, FALSE, {}, FALSE, FALSE))
       ELSE
          /\ UNCHANGED bufAlive
          /\ rScopes' = Append(rScopes, RFrame(FALSE, FALSE, {}, FALSE, FALSE))
    /\ UNCHANGED <<outerStoredDepths, resAlive, resHandedToRegion, returned, faults>>

RegionEnd ==
    /\ ~done
    /\ Len(cScopes) > 1
    /\ Top(cScopes).kind = "Reg"
    /\ LET top == Top(cScopes)
           live == ~diverged
       IN /\ ~(live /\ top.hasDefer /\ resConsumed)
          /\ regDepth' = 1
          /\ resConsumed' = IF live /\ top.hasDefer THEN TRUE ELSE resConsumed
          /\ cScopes' = Pop(cScopes)
          /\ UNCHANGED <<diverged, done>>
    /\ IF RunLive THEN
          LET res1 == CloseResN(resAlive, resHandedToRegion, faults, Top(rScopes).defers)
              escF == CheckOuterSlots(outerStoredDepths, FALSE)
          IN /\ resAlive' = res1[1]
             /\ resHandedToRegion' = res1[2]
             /\ faults' = res1[3] \cup escF
             /\ bufAlive' = [bufAlive EXCEPT !["ScratchBuf"] = FALSE]
             /\ rScopes' = Pop(rScopes)
       ELSE
          /\ rScopes' = Pop(rScopes)
          /\ UNCHANGED <<bufAlive, resAlive, resHandedToRegion, faults>>
    /\ UNCHANGED <<outerStoredDepths, returned>>

StoreFromRegion(d) ==
    /\ ~done
    /\ ~diverged
    /\ d \in AvailDepths
    /\ DropRegionDepth \/ d <= 1
    /\ UNCHANGED <<staticVars, done>>
    /\ IF RunLive THEN
          LET alive == IF d = 2 THEN bufAlive["ScratchBuf"] ELSE TRUE
              uaf == IF alive THEN {} ELSE {"UseAfterFree"}
          IN /\ outerStoredDepths' = outerStoredDepths \cup {d}
             /\ faults' = faults \cup uaf
       ELSE
          UNCHANGED <<outerStoredDepths, faults>>
    /\ UNCHANGED <<bufAlive, resAlive, resHandedToRegion, returned, rScopes>>

ReturnFromRegion(d) ==
    /\ ~done
    /\ ~diverged
    /\ d \in AvailDepths
    /\ DropRegionDepth \/ d <= 1
    /\ resConsumed \/ AnyDefer
    /\ ~(resConsumed /\ AnyDefer)
    /\ diverged' = TRUE
    /\ UNCHANGED <<regDepth, resConsumed, cScopes, done>>
    /\ IF RunLive THEN
          LET res1 == CloseResN(resAlive, resHandedToRegion, faults, TotalDefers(rScopes))
              escRet == IF d > 1 THEN {"RegionEscapeFault"} ELSE {}
              escOuter == CheckOuterSlots(outerStoredDepths, FALSE)
              leak == IF res1[1] THEN {"ResourceLeakAtExit"} ELSE {}
              rir == IF res1[2] THEN {"ResourceInRegionFault"} ELSE {}
          IN /\ resAlive' = res1[1]
             /\ resHandedToRegion' = res1[2]
             /\ returned' = TRUE
             /\ faults' = res1[3] \cup escRet \cup escOuter \cup leak \cup rir
       ELSE
          UNCHANGED <<resAlive, resHandedToRegion, returned, faults>>
    /\ UNCHANGED <<bufAlive, outerStoredDepths, rScopes>>

TakeView(p) ==
    /\ ~done
    /\ ~diverged
    /\ p \in AvailPlaces
    /\ CheckPlaceRead(p) = {}
    /\ ~IsFrozen(p)
    /\ ~(\E i \in 1..Len(rScopes) : p \in rScopes[i].validViews)
    /\ LET top == Top(cScopes)
           newTop == IF IsImmutable(p) \/ DropLexicalFreeze THEN top
                     ELSE [top EXCEPT !.frozen = @ \cup {p}]
       IN cScopes' = SetTop(cScopes, newTop)
    /\ UNCHANGED <<regDepth, resConsumed, diverged, done>>
    /\ IF RunLive THEN
          LET dead == IF bufAlive[p] THEN {} ELSE {"UseAfterFree"}
              lck == IF RunIsLocked(p) THEN {"AliasedMutationFault"} ELSE {}
              rTop == Top(rScopes)
          IN /\ rScopes' = SetTop(rScopes, [rTop EXCEPT !.validViews = @ \cup {p}])
             /\ faults' = faults \cup dead \cup lck
       ELSE
          UNCHANGED <<rScopes, faults>>
    /\ UNCHANGED <<bufAlive, outerStoredDepths, resAlive, resHandedToRegion, returned>>

ReadView(p) ==
    /\ ~done
    /\ ~diverged
    /\ RunLive
    /\ p \in Places
    /\ \E i \in 1..Len(rScopes) : p \in (rScopes[i].validViews \cup rScopes[i].staleViews)
    /\ UNCHANGED <<staticVars, done>>
    /\ LET isStale == (\E i \in 1..Len(rScopes) : p \in rScopes[i].staleViews) \/ ~bufAlive[p]
           dv == IF isStale THEN {"DanglingView"} ELSE {}
       IN /\ rScopes' = RecordOuterViewRead(rScopes, p)
          /\ faults' = faults \cup dv
    /\ UNCHANGED <<bufAlive, outerStoredDepths, resAlive, resHandedToRegion, returned>>

BlockBegin ==
    /\ ~done
    /\ ~diverged
    /\ Len(cScopes) < MaxScopeDepth
    /\ cScopes' = Append(cScopes, CFrame("Block", FALSE, FALSE, FALSE, FALSE, {}))
    /\ rScopes' = Append(rScopes, RFrame(RunLive, FALSE, {}, FALSE, FALSE))
    /\ UNCHANGED <<regDepth, resConsumed, diverged, bufAlive, outerStoredDepths, resAlive, resHandedToRegion, returned, faults, done>>

BlockEnd ==
    /\ ~done
    /\ Len(cScopes) > 1
    /\ Top(cScopes).kind = "Block"
    /\ LET top == Top(cScopes)
           live == ~diverged
       IN /\ ~(live /\ top.hasDefer /\ resConsumed)
          /\ resConsumed' = IF live /\ top.hasDefer THEN TRUE ELSE resConsumed
          /\ cScopes' = Pop(cScopes)
          /\ UNCHANGED <<regDepth, diverged, done>>
    /\ IF RunLive THEN
          LET res1 == CloseResN(resAlive, resHandedToRegion, faults, Top(rScopes).defers)
          IN /\ resAlive' = res1[1]
             /\ resHandedToRegion' = res1[2]
             /\ faults' = res1[3]
             /\ rScopes' = Pop(rScopes)
       ELSE
          /\ rScopes' = Pop(rScopes)
          /\ UNCHANGED <<resAlive, resHandedToRegion, faults>>
    /\ UNCHANGED <<bufAlive, outerStoredDepths, returned>>

Mutate(p) ==
    /\ ~done
    /\ ~diverged
    /\ p \in AvailPlaces
    /\ CheckPlaceWrite(p) = {}
    /\ UNCHANGED <<staticVars, done>>
    /\ IF RunLive THEN
          LET dead == IF bufAlive[p] THEN {} ELSE {"UseAfterFree"}
              lck == IF RunIsLocked(p) THEN {"AliasedMutationFault"} ELSE {}
          IN /\ rScopes' = InvalidateViews(rScopes, {p})
             /\ faults' = faults \cup dead \cup lck
       ELSE
          UNCHANGED <<rScopes, faults>>
    /\ UNCHANGED <<bufAlive, outerStoredDepths, resAlive, resHandedToRegion, returned>>

CallExcl(p1, p2) ==
    /\ ~done
    /\ ~diverged
    /\ p1 \in AvailPlaces
    /\ p2 \in AvailPlaces
    /\ DropDisjointCheck \/ p1 /= p2
    /\ CheckPlaceWrite(p1) = {}
    /\ CheckPlaceWrite(p2) = {}
    /\ UNCHANGED <<staticVars, done>>
    /\ IF RunLive THEN
          LET alias == IF p1 = p2 THEN {"AliasedMutationFault"} ELSE {}
              dead1 == IF bufAlive[p1] THEN {} ELSE {"UseAfterFree"}
              dead2 == IF bufAlive[p2] THEN {} ELSE {"UseAfterFree"}
              lck1 == IF RunIsLocked(p1) THEN {"AliasedMutationFault"} ELSE {}
              lck2 == IF RunIsLocked(p2) THEN {"AliasedMutationFault"} ELSE {}
          IN /\ rScopes' = InvalidateViews(rScopes, {p1, p2})
             /\ faults' = faults \cup alias \cup dead1 \cup dead2 \cup lck1 \cup lck2
       ELSE
          UNCHANGED <<rScopes, faults>>
    /\ UNCHANGED <<bufAlive, outerStoredDepths, resAlive, resHandedToRegion, returned>>

CallReadMut(p1, p2) ==
    /\ ~done
    /\ ~diverged
    /\ p1 \in AvailPlaces
    /\ p2 \in AvailPlaces
    /\ DropDisjointCheck \/ p1 /= p2
    /\ CheckPlaceRead(p1) = {}
    /\ CheckPlaceWrite(p2) = {}
    /\ UNCHANGED <<staticVars, done>>
    /\ IF RunLive THEN
          LET alias == IF p1 = p2 THEN {"AliasedMutationFault"} ELSE {}
              dead1 == IF bufAlive[p1] THEN {} ELSE {"UseAfterFree"}
              dead2 == IF bufAlive[p2] THEN {} ELSE {"UseAfterFree"}
              lck1 == IF RunIsLocked(p1) THEN {"AliasedMutationFault"} ELSE {}
              lck2 == IF RunIsLocked(p2) THEN {"AliasedMutationFault"} ELSE {}
          IN /\ rScopes' = InvalidateViews(rScopes, {p2})
             /\ faults' = faults \cup alias \cup dead1 \cup dead2 \cup lck1 \cup lck2
       ELSE
          UNCHANGED <<rScopes, faults>>
    /\ UNCHANGED <<bufAlive, outerStoredDepths, resAlive, resHandedToRegion, returned>>

WithMutBegin(p) ==
    /\ ~done
    /\ ~diverged
    /\ p \in AvailPlaces
    /\ Len(cScopes) < MaxScopeDepth
    /\ CheckPlaceWrite(p) = {}
    /\ cScopes' = Append(cScopes, CFrame("With", FALSE, FALSE, FALSE, FALSE, {p}))
    /\ UNCHANGED <<regDepth, resConsumed, diverged, done>>
    /\ IF RunLive THEN
          LET dead == IF bufAlive[p] THEN {} ELSE {"UseAfterFree"}
              lck == IF RunIsLocked(p) THEN {"AliasedMutationFault"} ELSE {}
          IN /\ rScopes' = Append(rScopes, RFrame(TRUE, FALSE, {p}, FALSE, FALSE))
             /\ faults' = faults \cup dead \cup lck
       ELSE
          /\ rScopes' = Append(rScopes, RFrame(FALSE, FALSE, {}, FALSE, FALSE))
          /\ UNCHANGED faults
    /\ UNCHANGED <<bufAlive, outerStoredDepths, resAlive, resHandedToRegion, returned>>

WithMutMutate ==
    /\ ~done
    /\ ~diverged
    /\ Len(cScopes) > 1
    /\ Top(cScopes).kind = "With"
    /\ UNCHANGED <<staticVars, done>>
    /\ IF RunLive THEN
          rScopes' = InvalidateViews(rScopes, Top(rScopes).locked)
       ELSE
          UNCHANGED rScopes
    /\ UNCHANGED <<bufAlive, outerStoredDepths, resAlive, resHandedToRegion, returned, faults>>

WithMutEnd ==
    /\ ~done
    /\ Len(cScopes) > 1
    /\ Top(cScopes).kind = "With"
    /\ LET top == Top(cScopes)
           live == ~diverged
       IN /\ ~(live /\ top.hasDefer /\ resConsumed)
          /\ resConsumed' = IF live /\ top.hasDefer THEN TRUE ELSE resConsumed
          /\ cScopes' = Pop(cScopes)
          /\ UNCHANGED <<regDepth, diverged, done>>
    /\ IF RunLive THEN
          LET res1 == CloseResN(resAlive, resHandedToRegion, faults, Top(rScopes).defers)
          IN /\ resAlive' = res1[1]
             /\ resHandedToRegion' = res1[2]
             /\ faults' = res1[3]
             /\ rScopes' = Pop(rScopes)
       ELSE
          /\ rScopes' = Pop(rScopes)
          /\ UNCHANGED <<resAlive, resHandedToRegion, faults>>
    /\ UNCHANGED <<bufAlive, outerStoredDepths, returned>>

IfBegin ==
    /\ ~done
    /\ ~diverged
    /\ Len(cScopes) < MaxScopeDepth
    /\ cScopes' = Append(cScopes, CFrame("Then", resConsumed, diverged, FALSE, FALSE, {}))
    /\ UNCHANGED <<regDepth, resConsumed, diverged, done>>
    /\ IF RunLive THEN
          \E tt \in BOOLEAN :
              rScopes' = Append(rScopes, RFrame(tt, FALSE, {}, tt, FALSE))
       ELSE
          rScopes' = Append(rScopes, RFrame(FALSE, FALSE, {}, FALSE, FALSE))
    /\ UNCHANGED <<bufAlive, outerStoredDepths, resAlive, resHandedToRegion, returned, faults>>

Else ==
    /\ ~done
    /\ Len(cScopes) > 1
    /\ Top(cScopes).kind = "Then"
    /\ LET top == Top(cScopes)
           live == ~diverged
           thenC == IF live /\ top.hasDefer THEN TRUE ELSE resConsumed
       IN /\ ~(live /\ top.hasDefer /\ resConsumed)
          /\ cScopes' = SetTop(cScopes, CFrame("Else", top.entryConsumed, top.entryDiverged, thenC, diverged, {}))
          /\ resConsumed' = top.entryConsumed
          /\ diverged' = top.entryDiverged
          /\ UNCHANGED <<regDepth, done>>
    /\ LET rTop == Top(rScopes)
           parentActive == rScopes[Len(rScopes) - 1].active
           elseActive == parentActive /\ ~returned /\ ~rTop.takeThen
       IN IF RunLive THEN
             LET res1 == CloseResN(resAlive, resHandedToRegion, faults, rTop.defers)
             IN /\ resAlive' = res1[1]
                /\ resHandedToRegion' = res1[2]
                /\ faults' = res1[3]
                /\ rScopes' = SetTop(rScopes, RFrame(elseActive, FALSE, {}, FALSE, FALSE))
          ELSE
             /\ rScopes' = SetTop(rScopes, RFrame(elseActive, FALSE, {}, FALSE, FALSE))
             /\ UNCHANGED <<resAlive, resHandedToRegion, faults>>
    /\ UNCHANGED <<bufAlive, outerStoredDepths, returned>>

IfEnd ==
    /\ ~done
    /\ Len(cScopes) > 1
    /\ Top(cScopes).kind = "Else"
    /\ LET top == Top(cScopes)
           live == ~diverged
           elseC == IF live /\ top.hasDefer THEN TRUE ELSE resConsumed
           elseD == diverged
           mismatch == (~DropBranchMerge) /\ (~top.thenDiverged) /\ (~elseD) /\ (top.thenConsumed /= elseC)
           mergedD == top.thenDiverged /\ elseD
           mergedC == IF top.thenDiverged /\ ~elseD THEN elseC
                      ELSE IF ~top.thenDiverged /\ elseD THEN top.thenConsumed
                      ELSE elseC
       IN /\ ~(live /\ top.hasDefer /\ resConsumed)
          /\ ~mismatch
          /\ resConsumed' = mergedC
          /\ diverged' = mergedD
          /\ cScopes' = Pop(cScopes)
          /\ UNCHANGED <<regDepth, done>>
    /\ IF RunLive THEN
          LET res1 == CloseResN(resAlive, resHandedToRegion, faults, Top(rScopes).defers)
          IN /\ resAlive' = res1[1]
             /\ resHandedToRegion' = res1[2]
             /\ faults' = res1[3]
             /\ rScopes' = Pop(rScopes)
       ELSE
          /\ rScopes' = Pop(rScopes)
          /\ UNCHANGED <<resAlive, resHandedToRegion, faults>>
    /\ UNCHANGED <<bufAlive, outerStoredDepths, returned>>

LoopBegin ==
    /\ ~done
    /\ ~diverged
    /\ LoopDepth < MaxLoopDepth
    /\ Len(cScopes) < MaxScopeDepth
    /\ cScopes' = Append(cScopes, CFrame("Loop", resConsumed, diverged, FALSE, FALSE, {}))
    /\ UNCHANGED <<regDepth, resConsumed, diverged, done>>
    /\ IF RunLive THEN
          \E enter \in BOOLEAN :
              rScopes' = Append(rScopes, RFrame(enter, TRUE, {}, FALSE, IF enter THEN resAlive ELSE FALSE))
       ELSE
          rScopes' = Append(rScopes, RFrame(FALSE, TRUE, {}, FALSE, FALSE))
    /\ UNCHANGED <<bufAlive, outerStoredDepths, resAlive, resHandedToRegion, returned, faults>>

LoopEnd ==
    /\ ~done
    /\ Len(cScopes) > 1
    /\ Top(cScopes).kind = "Loop"
    /\ LET top == Top(cScopes)
           live == ~diverged
           bodyConsumed == live /\ (resConsumed \/ top.hasDefer) /\ ~top.entryConsumed
       IN /\ ~(live /\ top.hasDefer /\ resConsumed)
          /\ ~bodyConsumed
          /\ resConsumed' = top.entryConsumed
          /\ diverged' = top.entryDiverged
          /\ cScopes' = Pop(cScopes)
          /\ UNCHANGED <<regDepth, done>>
    /\ IF RunLive THEN
          LET rTop == Top(rScopes)
              res1 == CloseResN(resAlive, resHandedToRegion, faults, rTop.defers)
              turn2Res == IF rTop.enteredResAlive /\ (~res1[1] \/ res1[2])
                          THEN {"DoubleResourceClose"} ELSE {}
              turn2View == IF (rTop.readOuterViews \cap rTop.mutatedPlaces) /= {}
                           THEN {"DanglingView"} ELSE {}
          IN /\ resAlive' = res1[1]
             /\ resHandedToRegion' = res1[2]
             /\ faults' = res1[3] \cup turn2Res \cup turn2View
             /\ rScopes' = Pop(rScopes)
       ELSE
          /\ rScopes' = Pop(rScopes)
          /\ UNCHANGED <<resAlive, resHandedToRegion, faults>>
    /\ UNCHANGED <<bufAlive, outerStoredDepths, returned>>

TryOp ==
    /\ ~done
    /\ ~diverged
    /\ DropTryErrDefer \/ resConsumed \/ AnyDefer \/ AnyErrDefer
    /\ ~(resConsumed /\ AnyDefer)
    /\ UNCHANGED <<staticVars, done>>
    /\ IF RunLive THEN
          LET dCount == TotalDefers(rScopes)
              eCount == IF resAlive /\ ~resHandedToRegion THEN TotalErrDefers(rScopes) ELSE 0
              total == dCount + eCount
              errFaults ==
                  IF total = 0 THEN (IF resAlive THEN {"ResourceLeakOnError"} ELSE {})
                  ELSE IF ~resAlive \/ resHandedToRegion \/ total >= 2 THEN {"DoubleResourceClose"}
                  ELSE {}
              escOuter == CheckOuterSlots(outerStoredDepths, FALSE)
          IN faults' = faults \cup errFaults \cup escOuter
       ELSE
          UNCHANGED faults
    /\ UNCHANGED <<bufAlive, outerStoredDepths, resAlive, resHandedToRegion, returned, rScopes>>

UseRes ==
    /\ ~done
    /\ ~diverged
    /\ ~resConsumed
    /\ UNCHANGED <<staticVars, done>>
    /\ IF RunLive THEN
          LET uaf == IF resAlive /\ ~resHandedToRegion THEN {} ELSE {"UseAfterFree"}
          IN faults' = faults \cup uaf
       ELSE
          UNCHANGED faults
    /\ UNCHANGED <<bufAlive, outerStoredDepths, resAlive, resHandedToRegion, returned, rScopes>>

CloseRes ==
    /\ ~done
    /\ ~diverged
    /\ ~resConsumed
    /\ ~AnyDefer
    /\ resConsumed' = TRUE
    /\ UNCHANGED <<regDepth, diverged, cScopes, done>>
    /\ IF RunLive THEN
          LET res1 == CloseResN(resAlive, resHandedToRegion, faults, 1)
          IN /\ resAlive' = res1[1]
             /\ resHandedToRegion' = res1[2]
             /\ faults' = res1[3]
       ELSE
          UNCHANGED <<resAlive, resHandedToRegion, faults>>
    /\ UNCHANGED <<bufAlive, outerStoredDepths, returned, rScopes>>

DeferClose ==
    /\ ~done
    /\ ~diverged
    /\ ~resConsumed
    /\ ~AnyDefer
    /\ ~AnyErrDefer
    /\ cScopes' = SetTop(cScopes, [Top(cScopes) EXCEPT !.hasDefer = TRUE])
    /\ UNCHANGED <<regDepth, resConsumed, diverged, done>>
    /\ IF RunLive THEN
          rScopes' = SetTop(rScopes, [Top(rScopes) EXCEPT !.defers = IF @ < 2 THEN @ + 1 ELSE 2])
       ELSE
          UNCHANGED rScopes
    /\ UNCHANGED <<bufAlive, outerStoredDepths, resAlive, resHandedToRegion, returned, faults>>

ErrDeferClose ==
    /\ ~done
    /\ ~diverged
    /\ ~resConsumed
    /\ ~AnyDefer
    /\ ~AnyErrDefer
    /\ cScopes' = SetTop(cScopes, [Top(cScopes) EXCEPT !.hasErrDefer = TRUE])
    /\ UNCHANGED <<regDepth, resConsumed, diverged, done>>
    /\ IF RunLive THEN
          rScopes' = SetTop(rScopes, [Top(rScopes) EXCEPT !.errDefers = IF @ < 2 THEN @ + 1 ELSE 2])
       ELSE
          UNCHANGED rScopes
    /\ UNCHANGED <<bufAlive, outerStoredDepths, resAlive, resHandedToRegion, returned, faults>>

StoreResInRegion ==
    /\ ~done
    /\ ~diverged
    /\ ~resConsumed
    /\ ~AnyDefer
    /\ AllowResInRegion
    /\ resConsumed' = TRUE
    /\ UNCHANGED <<regDepth, diverged, cScopes, done>>
    /\ IF RunLive THEN
          LET uaf == IF resAlive /\ ~resHandedToRegion THEN {} ELSE {"UseAfterFree"}
          IN /\ resHandedToRegion' = TRUE
             /\ faults' = faults \cup {"ResourceInRegionFault"} \cup uaf
       ELSE
          UNCHANGED <<resHandedToRegion, faults>>
    /\ UNCHANGED <<bufAlive, outerStoredDepths, resAlive, returned, rScopes>>

Finish ==
    /\ ~done
    /\ Len(cScopes) = 1
    /\ diverged \/ (resConsumed /\ ~AnyDefer) \/ (~resConsumed /\ AnyDefer)
    /\ done' = TRUE
    /\ UNCHANGED staticVars
    /\ IF returned THEN
          UNCHANGED runVars
       ELSE
          LET res1 == CloseResN(resAlive, resHandedToRegion, faults, TotalDefers(rScopes))
              escOuter == CheckOuterSlots(outerStoredDepths, FALSE)
              leak == IF res1[1] THEN {"ResourceLeakAtExit"} ELSE {}
              rir == IF res1[2] THEN {"ResourceInRegionFault"} ELSE {}
          IN /\ resAlive' = res1[1]
             /\ resHandedToRegion' = res1[2]
             /\ faults' = res1[3] \cup escOuter \cup leak \cup rir
             /\ UNCHANGED <<bufAlive, outerStoredDepths, returned, rScopes>>

Stutter ==
    /\ done
    /\ UNCHANGED vars

Next ==
    \/ RegionBegin
    \/ RegionEnd
    \/ \E d \in AvailDepths : StoreFromRegion(d)
    \/ \E d \in AvailDepths : ReturnFromRegion(d)
    \/ \E p \in AvailPlaces : TakeView(p)
    \/ \E p \in Places : ReadView(p)
    \/ BlockBegin
    \/ BlockEnd
    \/ \E p \in AvailPlaces : Mutate(p)
    \/ \E p1, p2 \in AvailPlaces : CallExcl(p1, p2)
    \/ \E p1, p2 \in AvailPlaces : CallReadMut(p1, p2)
    \/ \E p \in AvailPlaces : WithMutBegin(p)
    \/ WithMutMutate
    \/ WithMutEnd
    \/ IfBegin
    \/ Else
    \/ IfEnd
    \/ LoopBegin
    \/ LoopEnd
    \/ TryOp
    \/ UseRes
    \/ CloseRes
    \/ DeferClose
    \/ ErrDeferClose
    \/ StoreResInRegion
    \/ Finish
    \/ Stutter

Spec == Init /\ [][Next]_vars

NoUseAfterFree == done => ("UseAfterFree" \notin faults)
NoRegionEscape == done => ("RegionEscapeFault" \notin faults)
NoDanglingView == done => ("DanglingView" \notin faults)
NoAliasedMutation == done => ("AliasedMutationFault" \notin faults)
NoResourceLeak == done => ("ResourceLeakAtExit" \notin faults /\ "ResourceLeakOnError" \notin faults)
NoDoubleResourceClose == done => ("DoubleResourceClose" \notin faults)
NoResourceInRegion == done => ("ResourceInRegionFault" \notin faults)

Soundness ==
    /\ NoUseAfterFree
    /\ NoRegionEscape
    /\ NoDanglingView
    /\ NoAliasedMutation
    /\ NoResourceLeak
    /\ NoDoubleResourceClose
    /\ NoResourceInRegion

NotReachedAccepted == ~done
NotReachedChildRegion == ~(regDepth = 2 /\ RunLive)
NotReachedNestedLoop == ~(LoopDepth = 2 /\ RunLive)
====
