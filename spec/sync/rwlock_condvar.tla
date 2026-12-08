---- MODULE rwlock_condvar ----
EXTENDS Naturals, FiniteSets

CONSTANTS CondvarSeqAfterUnlock, RwlockIgnoreWaitingWriter
VARIABLES readers, readerSeen, writers, state, wake, writerSeq, writerSeen, readerBarged,
          cv, cvSeq, cvSeen, cvWake, join, published, readResult, freed

Readers == 1..2
Writers == 1..2
rw == <<readers, readerSeen, writers, state, wake, writerSeq, writerSeen, readerBarged>>
cond == <<cv, cvSeq, cvSeen, cvWake>>
handle == <<join, published, readResult, freed>>
vars == <<rw, cond, handle>>

Init ==
    /\ readers = [r \in Readers |-> "idle"]
    /\ readerSeen = [r \in Readers |-> 0]
    /\ writers = [w \in Writers |-> "idle"]
    /\ state = 0
    /\ wake = {}
    /\ writerSeq = 0
    /\ writerSeen = [w \in Writers |-> 0]
    /\ readerBarged = FALSE
    /\ cv = "held"
    /\ cvSeq = 0
    /\ cvSeen = 0
    /\ cvWake = FALSE
    /\ join = "running"
    /\ published = FALSE
    /\ readResult = FALSE
    /\ freed = 0

TypeOK ==
    /\ readers \in [Readers -> {"idle", "held", "check", "parked", "done"}]
    /\ readerSeen \in [Readers -> 0..11]
    /\ writers \in [Writers -> {"idle", "register", "held", "acquired", "registered", "check", "parked", "done"}]
    /\ state \in 0..11
    /\ wake \subseteq {"writer", "reader"}
    /\ writerSeq \in 0..3
    /\ writerSeen \in [Writers -> 0..3]
    /\ readerBarged \in BOOLEAN
    /\ cv \in {"held", "snapshot", "check", "parked", "relock", "done"}
    /\ cvSeq \in 0..1
    /\ cvSeen \in 0..1
    /\ cvWake \in BOOLEAN
    /\ join \in {"running", "finished", "joined"}
    /\ published \in BOOLEAN
    /\ readResult \in BOOLEAN
    /\ freed \in 0..1

Active == state % 2
Waiting == (state \div 2) % 2
ReaderCount == state \div 4
Registered == {w \in Writers : writers[w] \in {"registered", "check", "parked", "acquired"}}

Read(t) ==
    /\ readers[t] = "idle"
    /\ LET enter == Active = 0 /\ (Waiting = 0 \/ RwlockIgnoreWaitingWriter)
       IN /\ readers' = [readers EXCEPT ![t] = IF enter THEN "held" ELSE "check"]
          /\ state' = IF enter THEN state + 4 ELSE state
          /\ readerSeen' = [readerSeen EXCEPT ![t] = state]
          /\ readerBarged' = IF enter /\ Waiting = 1 THEN TRUE ELSE readerBarged
    /\ UNCHANGED <<writers, wake, writerSeq, writerSeen>>

ReaderPark(t) ==
    /\ readers[t] = "check"
    /\ readers' = [readers EXCEPT ![t] = IF readerSeen[t] = state THEN "parked" ELSE "idle"]
    /\ UNCHANGED <<readerSeen, writers, state, wake, writerSeq, writerSeen, readerBarged>>

ReadUnlock(t) ==
    /\ readers[t] = "held"
    /\ readers' = [readers EXCEPT ![t] = "done"]
    /\ state' = state - 4
    /\ IF ReaderCount = 1 /\ Waiting = 1
       THEN /\ writerSeq' = (writerSeq + 1) % 4
            /\ wake' = wake \cup {"writer"}
       ELSE UNCHANGED <<writerSeq, wake>>
    /\ UNCHANGED <<readerSeen, writers, writerSeen, readerBarged>>

Write(t) ==
    /\ writers[t] = "idle"
    /\ writers' = [writers EXCEPT ![t] = IF state = 0 THEN "held" ELSE "register"]
    /\ state' = IF state = 0 THEN 1 ELSE state
    /\ UNCHANGED <<readers, readerSeen, wake, writerSeq, writerSeen, readerBarged>>

RegisterWriter(t) ==
    /\ writers[t] = "register"
    /\ writers' = [writers EXCEPT ![t] = "registered"]
    /\ state' = state + 2 * (1 - Waiting)
    /\ UNCHANGED <<readers, readerSeen, wake, writerSeq, writerSeen, readerBarged>>

WriterCheck(t) ==
    /\ writers[t] = "registered"
    /\ IF state = 2
       THEN /\ writers' = [writers EXCEPT ![t] = "acquired"]
            /\ state' = 3
            /\ UNCHANGED writerSeen
       ELSE /\ writers' = [writers EXCEPT ![t] = "check"]
            /\ writerSeen' = [writerSeen EXCEPT ![t] = writerSeq]
            /\ UNCHANGED state
    /\ UNCHANGED <<readers, readerSeen, wake, writerSeq, readerBarged>>

UnregisterWriter(t) ==
    /\ writers[t] = "acquired"
    /\ writers' = [writers EXCEPT ![t] = "held"]
    /\ state' = IF Registered = {t} THEN 1 ELSE 3
    /\ UNCHANGED <<readers, readerSeen, wake, writerSeq, writerSeen, readerBarged>>

WriterPark(t) ==
    /\ writers[t] = "check"
    /\ writers' = [writers EXCEPT ![t] = IF writerSeen[t] = writerSeq THEN "parked" ELSE "registered"]
    /\ UNCHANGED <<readers, readerSeen, state, wake, writerSeq, writerSeen, readerBarged>>

WriteUnlock(t) ==
    /\ writers[t] = "held"
    /\ writers' = [writers EXCEPT ![t] = "done"]
    /\ state' = state - 1
    /\ IF Waiting = 1
       THEN /\ writerSeq' = (writerSeq + 1) % 4
            /\ wake' = wake \cup {"writer"}
       ELSE /\ writerSeq' = writerSeq
            /\ wake' = wake \cup {"reader"}
    /\ UNCHANGED <<readers, readerSeen, writerSeen, readerBarged>>

WriterWake ==
    /\ "writer" \in wake
    /\ wake' = wake \ {"writer"}
    /\ LET parked == {w \in Writers : writers[w] = "parked"}
       IN IF parked = {} THEN writers' = writers
          ELSE \E w \in parked : writers' = [writers EXCEPT ![w] = "registered"]
    /\ UNCHANGED <<readers, readerSeen, state, writerSeq, writerSeen, readerBarged>>

ReaderWake ==
    /\ "reader" \in wake
    /\ wake' = wake \ {"reader"}
    /\ readers' = [t \in Readers |-> IF readers[t] = "parked" THEN "idle" ELSE readers[t]]
    /\ UNCHANGED <<readerSeen, writers, state, writerSeq, writerSeen, readerBarged>>

RwStep ==
    \/ \E t \in Readers : Read(t) \/ ReaderPark(t) \/ ReadUnlock(t)
    \/ \E t \in Writers :
        Write(t) \/ RegisterWriter(t) \/ WriterCheck(t) \/ WriterPark(t) \/
        UnregisterWriter(t) \/ WriteUnlock(t)
    \/ WriterWake \/ ReaderWake

CvRelease ==
    /\ cv = "held"
    /\ cv' = IF CondvarSeqAfterUnlock THEN "snapshot" ELSE "check"
    /\ cvSeen' = cvSeq
    /\ UNCHANGED <<cvSeq, cvWake>>

CvSnapshot ==
    /\ cv = "snapshot"
    /\ cv' = "check"
    /\ cvSeen' = cvSeq
    /\ UNCHANGED <<cvSeq, cvWake>>

CvNotify ==
    /\ cv # "held"
    /\ cvSeq = 0
    /\ cvSeq' = 1
    /\ cvWake' = TRUE
    /\ UNCHANGED <<cv, cvSeen>>

CvPark ==
    /\ cv = "check"
    /\ cv' = IF cvSeen = cvSeq THEN "parked" ELSE "relock"
    /\ UNCHANGED <<cvSeq, cvSeen, cvWake>>

CvDeliver ==
    /\ cvWake
    /\ cvWake' = FALSE
    /\ cv' = IF cv = "parked" THEN "relock" ELSE cv
    /\ UNCHANGED <<cvSeq, cvSeen>>

CvRelock ==
    /\ cv = "relock"
    /\ cv' = "done"
    /\ UNCHANGED <<cvSeq, cvSeen, cvWake>>

CvStep == CvRelease \/ CvSnapshot \/ CvNotify \/ CvPark \/ CvDeliver \/ CvRelock

JoinStep ==
    \/ /\ join = "running"
       /\ join' = "finished"
       /\ published' = TRUE
       /\ UNCHANGED <<readResult, freed>>
    \/ /\ join = "finished"
       /\ join' = "joined"
       /\ readResult' = TRUE
       /\ freed' = freed + 1
       /\ UNCHANGED published

Next ==
    \/ RwStep /\ UNCHANGED <<cond, handle>>
    \/ CvStep /\ UNCHANGED <<rw, handle>>
    \/ JoinStep /\ UNCHANGED <<rw, cond>>

Spec == Init /\ [][Next]_vars

ReaderWriterExclusion ==
    /\ Cardinality({t \in Readers : readers[t] = "held"}) = ReaderCount
    /\ Cardinality({t \in Writers : writers[t] \in {"held", "acquired"}}) = Active
    /\ Active = 0 \/ ReaderCount = 0
WriterPreference == ~readerBarged /\ (Waiting = 1) = (Registered # {})
WriterWakeProgress ==
    (state = 2 /\ "writer" \notin wake) =>
        \E w \in Registered :
            writers[w] = "registered" \/
            (writers[w] = "check" /\ writerSeen[w] # writerSeq)
ReaderWakeProgress ==
    (state = 0 /\ "reader" \notin wake) =>
        \A r \in Readers : readers[r] # "parked"
NoCondvarLostSignal == ~(cv = "parked" /\ cvSeq = 1 /\ ~cvWake)
JoinHappensBeforeReadAndFree == (readResult \/ freed > 0) => published
NoDoubleJoin == freed <= 1
NotReachedHandoffs ==
    ~(cv = "done" /\ cvSeq = 1 /\ join = "joined" /\ state = 3)
====
