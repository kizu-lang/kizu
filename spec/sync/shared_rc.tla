---------------------------- MODULE shared_rc ----------------------------
EXTENDS Naturals, FiniteSets

CONSTANTS MaxClones, MaxBorrows, MaxUnwrapRetries,
          DecrementBeforeCheckUnwrap, FreeWhenPrevGt1, SkipTryUnwrapCas

Threads == {1, 2, 3}

VARIABLES pc, refs, freed, uaf, clonesDone, borrowsDone, retriesDone,
          sawConcurrentBorrow, sawSharedRetry, sawUniqueUnwrap, sawDeinitFree

vars == <<pc, refs, freed, uaf, clonesDone, borrowsDone, retriesDone,
          sawConcurrentBorrow, sawSharedRetry, sawUniqueUnwrap, sawDeinitFree>>

Init ==
    /\ pc = [t \in Threads |-> IF t = 1 THEN "ready" ELSE "absent"]
    /\ refs = 1
    /\ freed = 0
    /\ uaf = FALSE
    /\ clonesDone = 0
    /\ borrowsDone = 0
    /\ retriesDone = 0
    /\ sawConcurrentBorrow = FALSE
    /\ sawSharedRetry = FALSE
    /\ sawUniqueUnwrap = FALSE
    /\ sawDeinitFree = FALSE

Clone(t, dst) ==
    /\ pc[t] \in {"ready", "borrowing"}
    /\ pc[dst] = "absent"
    /\ clonesDone < MaxClones
    /\ uaf' = (uaf \/ freed > 0)
    /\ refs' = refs + 1
    /\ pc' = [pc EXCEPT ![dst] = "ready"]
    /\ clonesDone' = clonesDone + 1
    /\ UNCHANGED <<freed, borrowsDone, retriesDone, sawConcurrentBorrow,
                   sawSharedRetry, sawUniqueUnwrap, sawDeinitFree>>

BorrowEnter(t) ==
    /\ pc[t] = "ready"
    /\ borrowsDone < MaxBorrows
    /\ uaf' = (uaf \/ freed > 0)
    /\ pc' = [pc EXCEPT ![t] = "borrowing"]
    /\ borrowsDone' = borrowsDone + 1
    /\ sawConcurrentBorrow' = (sawConcurrentBorrow \/
        \E other \in Threads : other # t /\ pc[other] = "borrowing")
    /\ UNCHANGED <<refs, freed, clonesDone, retriesDone,
                   sawSharedRetry, sawUniqueUnwrap, sawDeinitFree>>

BorrowExit(t) ==
    /\ pc[t] = "borrowing"
    /\ uaf' = (uaf \/ freed > 0)
    /\ pc' = [pc EXCEPT ![t] = "ready"]
    /\ UNCHANGED <<refs, freed, clonesDone, borrowsDone, retriesDone,
                   sawConcurrentBorrow, sawSharedRetry, sawUniqueUnwrap, sawDeinitFree>>

TryUnwrapAtomic(t) ==
    /\ ~DecrementBeforeCheckUnwrap
    /\ ~SkipTryUnwrapCas
    /\ pc[t] = "ready"
    /\ uaf' = (uaf \/ freed > 0)
    /\ IF refs = 1
       THEN /\ refs' = 0
            /\ pc' = [pc EXCEPT ![t] = "unwrapping_free"]
            /\ UNCHANGED <<retriesDone, sawSharedRetry>>
       ELSE /\ retriesDone < MaxUnwrapRetries
            /\ retriesDone' = retriesDone + 1
            /\ sawSharedRetry' = TRUE
            /\ UNCHANGED <<refs, pc>>
    /\ UNCHANGED <<freed, clonesDone, borrowsDone, sawConcurrentBorrow,
                   sawUniqueUnwrap, sawDeinitFree>>

TryUnwrapBuggyDec(t) ==
    /\ DecrementBeforeCheckUnwrap
    /\ pc[t] = "ready"
    /\ uaf' = (uaf \/ freed > 0)
    /\ IF refs = 1
       THEN /\ refs' = 0
            /\ pc' = [pc EXCEPT ![t] = "unwrapping_free"]
            /\ UNCHANGED <<retriesDone, sawSharedRetry>>
       ELSE /\ retriesDone < MaxUnwrapRetries
            /\ refs' = IF refs > 0 THEN refs - 1 ELSE 0
            /\ pc' = [pc EXCEPT ![t] = "unwrapping_restore"]
            /\ retriesDone' = retriesDone + 1
            /\ sawSharedRetry' = TRUE
    /\ UNCHANGED <<freed, clonesDone, borrowsDone, sawConcurrentBorrow,
                   sawUniqueUnwrap, sawDeinitFree>>

TryUnwrapBuggyRestore(t) ==
    /\ DecrementBeforeCheckUnwrap
    /\ pc[t] = "unwrapping_restore"
    /\ uaf' = (uaf \/ freed > 0)
    /\ refs' = refs + 1
    /\ pc' = [pc EXCEPT ![t] = "ready"]
    /\ UNCHANGED <<freed, clonesDone, borrowsDone, retriesDone,
                   sawConcurrentBorrow, sawSharedRetry, sawUniqueUnwrap, sawDeinitFree>>

TryUnwrapSkipCas(t) ==
    /\ SkipTryUnwrapCas
    /\ pc[t] = "ready"
    /\ uaf' = (uaf \/ freed > 0)
    /\ refs' = IF refs > 0 THEN refs - 1 ELSE 0
    /\ pc' = [pc EXCEPT ![t] = "unwrapping_free"]
    /\ UNCHANGED <<freed, clonesDone, borrowsDone, retriesDone,
                   sawConcurrentBorrow, sawSharedRetry, sawUniqueUnwrap, sawDeinitFree>>

TryUnwrapFinish(t) ==
    /\ pc[t] = "unwrapping_free"
    /\ uaf' = (uaf \/ freed > 0)
    /\ freed' = freed + 1
    /\ sawUniqueUnwrap' = TRUE
    /\ pc' = [pc EXCEPT ![t] = "done"]
    /\ UNCHANGED <<refs, clonesDone, borrowsDone, retriesDone,
                   sawConcurrentBorrow, sawSharedRetry, sawDeinitFree>>

DeinitSub(t) ==
    /\ pc[t] = "ready"
    /\ uaf' = (uaf \/ freed > 0)
    /\ refs' = IF refs > 0 THEN refs - 1 ELSE 0
    /\ IF refs = 1 \/ (FreeWhenPrevGt1 /\ refs > 1)
       THEN pc' = [pc EXCEPT ![t] = "deinit_free"]
       ELSE pc' = [pc EXCEPT ![t] = "done"]
    /\ UNCHANGED <<freed, clonesDone, borrowsDone, retriesDone,
                   sawConcurrentBorrow, sawSharedRetry, sawUniqueUnwrap, sawDeinitFree>>

DeinitFree(t) ==
    /\ pc[t] = "deinit_free"
    /\ uaf' = (uaf \/ freed > 0)
    /\ freed' = freed + 1
    /\ sawDeinitFree' = TRUE
    /\ pc' = [pc EXCEPT ![t] = "done"]
    /\ UNCHANGED <<refs, clonesDone, borrowsDone, retriesDone,
                   sawConcurrentBorrow, sawSharedRetry, sawUniqueUnwrap>>

Next ==
    \E t \in Threads :
        \/ \E dst \in Threads : Clone(t, dst)
        \/ BorrowEnter(t)
        \/ BorrowExit(t)
        \/ TryUnwrapAtomic(t)
        \/ TryUnwrapBuggyDec(t)
        \/ TryUnwrapBuggyRestore(t)
        \/ TryUnwrapSkipCas(t)
        \/ TryUnwrapFinish(t)
        \/ DeinitSub(t)
        \/ DeinitFree(t)

Spec == Init /\ [][Next]_vars

LiveHandles ==
    Cardinality({t \in Threads : pc[t] \in {"ready", "borrowing", "unwrapping_restore"}})

PendingFrees ==
    Cardinality({t \in Threads : pc[t] \in {"unwrapping_free", "deinit_free"}})

AllDone ==
    \A t \in Threads : pc[t] \in {"absent", "done"}

CleanModel ==
    ~DecrementBeforeCheckUnwrap /\ ~FreeWhenPrevGt1 /\ ~SkipTryUnwrapCas

TypeOK ==
    /\ pc \in [Threads -> {"absent", "ready", "borrowing", "unwrapping_restore", "unwrapping_free", "deinit_free", "done"}]
    /\ refs \in 0..(Cardinality(Threads) + 1)
    /\ freed \in 0..Cardinality(Threads)
    /\ uaf \in BOOLEAN
    /\ clonesDone \in 0..MaxClones
    /\ borrowsDone \in 0..MaxBorrows
    /\ retriesDone \in 0..MaxUnwrapRetries
    /\ (CleanModel => refs = LiveHandles)

PayloadFreedIffZero ==
    /\ freed <= 1
    /\ (freed = 1 => (LiveHandles = 0 /\ PendingFrees = 0))
    /\ (AllDone => freed = 1)

ExclusiveUnwrap ==
    (\E t \in Threads : pc[t] = "unwrapping_free") =>
        (LiveHandles = 0 /\ PendingFrees = 1 /\ freed = 0)

NoUseAfterFree == ~uaf

NotReachedUniqueUnwrap ==
    ~(sawUniqueUnwrap /\ freed = 1 /\ AllDone)

NotReachedSharedRetry ==
    ~sawSharedRetry

NotReachedMultiThreadDeinitFree ==
    ~(sawDeinitFree /\ sawConcurrentBorrow /\ freed = 1 /\ AllDone)

NotReachedRetryThenUnique ==
    ~(sawSharedRetry /\ sawUniqueUnwrap /\ freed = 1 /\ AllDone)
=============================================================================
