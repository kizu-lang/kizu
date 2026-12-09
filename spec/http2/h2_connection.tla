--------------------------- MODULE h2_connection ---------------------------
EXTENDS Integers, TLC

CONSTANTS CreditBeforeConsume, SkipSettingsOverflow, AllowInterleavedPing,
          UnboundedReset
VARIABLE state

Streams == 1..2
MaxWin == 3
InitialWin == 2
MaxResets == 2
MaxCont == 1
States == {"Idle", "Open", "HalfClosedLocal", "HalfClosedRemote", "Closed"}

Init ==
    state = [
        streams |-> [s \in Streams |-> "Idle"],
        send |-> [s \in Streams |-> InitialWin],
        recv |-> [s \in Streams |-> InitialWin],
        unread |-> [s \in Streams |-> 0],
        connRecv |-> InitialWin,
        connSend |-> InitialWin,
        initial |-> InitialWin,
        continuation |-> 0,
        continuations |-> 0,
        interleaved |-> FALSE,
        goaway |-> "Active",
        last |-> 0,
        lastOpenAtDrain |-> FALSE,
        high |-> 0,
        resets |-> 0,
        error |-> "None"
    ]

Ready == state.error = "None" /\ state.continuation = 0
CanSend(s) == state.streams[s] \in {"Open", "HalfClosedRemote"}
CanReceive(s) == state.streams[s] \in {"Open", "HalfClosedLocal"}

Open(s) ==
    /\ Ready /\ s > state.high /\ state.goaway # "Draining"
    /\ state' = [state EXCEPT !.streams[s] = "Open", !.high = s,
                               !.send[s] = state.initial]

EndLocal(s) ==
    /\ Ready /\ CanSend(s)
    /\ state' = [state EXCEPT !.streams[s] =
        IF @ = "Open" THEN "HalfClosedLocal" ELSE "Closed"]

EndRemote(s) ==
    /\ Ready /\ CanReceive(s)
    /\ state' = [state EXCEPT !.streams[s] =
        IF @ = "Open" THEN "HalfClosedRemote" ELSE "Closed"]

Receive(s) ==
    /\ Ready /\ CanReceive(s)
    /\ state.recv[s] > 0 /\ state.connRecv > 0
    /\ state' = [state EXCEPT !.unread[s] = @ + 1,
        !.recv[s] = IF CreditBeforeConsume THEN @ ELSE @ - 1,
        !.connRecv = IF CreditBeforeConsume THEN @ ELSE @ - 1]

Consume(s) ==
    /\ state.error = "None" /\ state.unread[s] > 0
    /\ state' = [state EXCEPT !.unread[s] = @ - 1,
        !.recv[s] = @ + 1, !.connRecv = @ + 1]

Send(s) ==
    /\ Ready /\ CanSend(s) /\ state.send[s] > 0 /\ state.connSend > 0
    /\ state' = [state EXCEPT !.send[s] = @ - 1, !.connSend = @ - 1]

WindowUpdate(s, credit) ==
    /\ Ready /\ CanSend(s)
    /\ IF state.send[s] + credit > MaxWin
          THEN state' = [state EXCEPT !.error = "FlowControl"]
          ELSE state' = [state EXCEPT !.send[s] = @ + credit]

ConnectionUpdate(credit) ==
    /\ Ready
    /\ IF state.connSend + credit > MaxWin
          THEN state' = [state EXCEPT !.error = "FlowControl"]
          ELSE state' = [state EXCEPT !.connSend = @ + credit]

Settings(next) ==
    LET delta == next - state.initial
        after == [s \in Streams |->
            IF CanSend(s) THEN state.send[s] + delta ELSE state.send[s]]
    IN  /\ Ready /\ next # state.initial
        /\ IF ~SkipSettingsOverflow /\ (\E s \in Streams : after[s] > MaxWin)
              THEN state' = [state EXCEPT !.error = "FlowControl"]
              ELSE state' = [state EXCEPT !.initial = next, !.send = after]

StartHead(s) ==
    /\ Ready /\ CanReceive(s)
    /\ state' = [state EXCEPT !.continuation = s, !.continuations = 0]

Continue(s, finish) ==
    /\ state.error = "None" /\ state.continuation # 0
    /\ IF s # state.continuation
          THEN state' = [state EXCEPT !.error = "Protocol"]
          ELSE IF state.continuations = MaxCont
            THEN state' = [state EXCEPT !.error = "Calm"]
            ELSE state' = [state EXCEPT !.continuations = @ + 1,
                !.continuation = IF finish THEN 0 ELSE @]

Ping ==
    /\ state.error = "None" /\ state.continuation # 0
    /\ IF AllowInterleavedPing
          THEN state' = [state EXCEPT !.interleaved = TRUE]
          ELSE state' = [state EXCEPT !.error = "Protocol"]

Reset(s) ==
    /\ Ready /\ state.streams[s] # "Idle"
    /\ IF state.resets = MaxResets /\ ~UnboundedReset
          THEN state' = [state EXCEPT !.error = "Calm"]
          ELSE state' = [state EXCEPT !.resets = @ + 1, !.streams[s] = "Closed"]

ResetWindow ==
    /\ state.error = "None" /\ state.resets > 0
    /\ state' = [state EXCEPT !.resets = 0]

GracefulStart ==
    /\ state.error = "None" /\ state.goaway = "Active"
    /\ state' = [state EXCEPT !.goaway = "AwaitingPing", !.last = 2]

GracefulFinish ==
    /\ Ready /\ state.goaway = "AwaitingPing"
    /\ state' = [state EXCEPT !.goaway = "Draining", !.last = state.high,
        !.lastOpenAtDrain = (\E s \in Streams : s = state.high /\ (CanSend(s) \/ CanReceive(s)))]

Next ==
    \/ \E s \in Streams :
          Open(s) \/ EndLocal(s) \/ EndRemote(s) \/ Receive(s) \/ Consume(s)
          \/ Send(s) \/ StartHead(s) \/ Reset(s)
          \/ (\E credit \in 1..MaxWin : WindowUpdate(s, credit))
          \/ (\E finish \in BOOLEAN : Continue(s, finish))
    \/ \E next \in 0..MaxWin : Settings(next)
    \/ \E credit \in 1..MaxWin : ConnectionUpdate(credit)
    \/ Ping \/ ResetWindow \/ GracefulStart \/ GracefulFinish

Spec == Init /\ [][Next]_state

TypeOK ==
    /\ state.streams \in [Streams -> States]
    /\ state.send \in [Streams -> (-MaxWin)..(2 * MaxWin)]
    /\ state.recv \in [Streams -> 0..(2 * InitialWin)]
    /\ state.unread \in [Streams -> 0..(2 * InitialWin)]
    /\ state.connRecv \in 0..(2 * InitialWin)
    /\ state.connSend \in 0..MaxWin
    /\ state.initial \in 0..MaxWin
    /\ state.continuation \in Streams \cup {0}
    /\ state.continuations \in 0..MaxCont
    /\ state.interleaved \in BOOLEAN
    /\ state.goaway \in {"Active", "AwaitingPing", "Draining"}
    /\ state.last \in 0..2 /\ state.high \in 0..2
    /\ state.lastOpenAtDrain \in BOOLEAN
    /\ state.resets \in 0..(MaxResets + 1)
    /\ state.error \in {"None", "FlowControl", "Protocol", "Calm"}

WindowNonNegativeOnReceive ==
    /\ state.connRecv >= 0
    /\ state.connRecv + state.unread[1] + state.unread[2] = InitialWin
    /\ \A s \in Streams : state.recv[s] >= 0
                         /\ state.recv[s] + state.unread[s] = InitialWin

WindowNoOverflow ==
    /\ state.connSend <= MaxWin
    /\ \A s \in Streams : state.send[s] <= MaxWin
ContinuationExclusivity == ~state.interleaved
GoAwayDrainSafety ==
    state.goaway = "Draining" =>
        state.high = state.last /\ (\A s \in Streams : s > state.last => state.streams[s] = "Idle")
RapidResetBounded == state.error = "None" => state.resets <= MaxResets

NotReachedHalfClosedBothWays ==
    ~(state.streams[1] = "HalfClosedLocal" /\ state.streams[2] = "HalfClosedRemote")
NotReachedNegativeSendWindowAfterSettings == \A s \in Streams : state.send[s] >= 0
NotReachedGracefulGoAwayComplete ==
    ~(state.goaway = "Draining" /\ state.lastOpenAtDrain /\ state.streams[state.last] = "Closed")
=============================================================================
