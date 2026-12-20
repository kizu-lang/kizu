---- MODULE slab ----
EXTENDS Naturals, FiniteSets

CONSTANTS
    MaxRetained,
    SkipFullRelink,
    KeepSlabsOnRelease,
    UnboundedRetention,
    StaleSlotsOnReuse

VARIABLES
    owned,
    active,
    emptySegs,
    cls,
    bump,
    freeSlots,
    used,
    avail,
    empty,
    held,
    served,
    reclaimed,
    phase

vars == <<owned, active, emptySegs, cls, bump, freeSlots, used, avail, empty, held, served, reclaimed, phase>>

Segs == 1..2
PerSeg == 2
Slots == 1..2
Classes == 1..2
Cap == [c \in Classes |-> IF c = 1 THEN 2 ELSE 1]
Slabs == Segs \X (1..PerSeg)
SlabsOf(g) == {g} \X (1..PerSeg)
OwnedSlabs == UNION {SlabsOf(g) : g \in owned}
Full(s, c, fs, bp) == fs[s] = {} /\ bp[s] = Cap[c]
LiveIn(s) == {h[2] : h \in {x \in held : x[1] = s}}

Init ==
    /\ owned = {}
    /\ active = [g \in Segs |-> 0]
    /\ emptySegs = 0
    /\ cls = [s \in Slabs |-> 0]
    /\ bump = [s \in Slabs |-> 0]
    /\ freeSlots = [s \in Slabs |-> {}]
    /\ used = [s \in Slabs |-> 0]
    /\ avail = [c \in Classes |-> {}]
    /\ empty = {}
    /\ held = {}
    /\ served = [s \in Slabs |-> {}]
    /\ reclaimed = FALSE
    /\ phase = "open"

TypeOK ==
    /\ owned \subseteq Segs
    /\ active \in [Segs -> 0..PerSeg]
    /\ emptySegs \in 0..Cardinality(Segs)
    /\ cls \in [Slabs -> 0..Cardinality(Classes)]
    /\ bump \in [Slabs -> 0..Cardinality(Slots) + 1]
    /\ freeSlots \in [Slabs -> SUBSET (1..Cardinality(Slots) + 1)]
    /\ used \in [Slabs -> 0..Cardinality(Slots) + 1]
    /\ avail \in [Classes -> SUBSET Slabs]
    /\ empty \subseteq Slabs
    /\ held \subseteq Slabs \X (1..Cardinality(Slots) + 1) \X Classes
    /\ served \in [Slabs -> SUBSET Classes]
    /\ reclaimed \in BOOLEAN
    /\ phase \in {"open", "trimmed", "closed"}

Serve(s, c, u, cl, bp, fs, av, emp, es, act, own) ==
    \E x \in (IF fs[s] # {} THEN fs[s] ELSE {bp[s] + 1}) :
        LET fs2 == [fs EXCEPT ![s] = @ \ {x}]
            bp2 == IF fs[s] # {} THEN bp ELSE [bp EXCEPT ![s] = @ + 1]
        IN /\ held' = held \cup {<<s, x, c>>}
           /\ used' = [used EXCEPT ![s] = u + 1]
           /\ freeSlots' = fs2
           /\ bump' = bp2
           /\ avail' = IF Full(s, c, fs2, bp2) THEN [av EXCEPT ![c] = @ \ {s}] ELSE av
           /\ cls' = cl
           /\ empty' = emp
           /\ emptySegs' = es
           /\ active' = act
           /\ owned' = own
           /\ served' = [served EXCEPT ![s] = @ \cup {c}]

Acquire(s, c, emp, es, act, own) ==
    LET g == s[1]
    IN Serve(s, c, 0,
             [cls EXCEPT ![s] = c],
             IF StaleSlotsOnReuse THEN bump ELSE [bump EXCEPT ![s] = 0],
             IF StaleSlotsOnReuse THEN freeSlots ELSE [freeSlots EXCEPT ![s] = {}],
             [avail EXCEPT ![c] = @ \cup {s}],
             emp \ {s},
             IF act[g] = 0 THEN es - 1 ELSE es,
             [act EXCEPT ![g] = @ + 1],
             own)

Alloc(c) ==
    /\ phase # "closed"
    /\ \/ \E s \in avail[c] : Serve(s, c, used[s], cls, bump, freeSlots, avail, empty, emptySegs, active, owned)
       \/ /\ avail[c] = {}
          /\ \E s \in empty : Acquire(s, c, empty, emptySegs, active, owned)
       \/ /\ avail[c] = {}
          /\ empty = {}
          /\ \E g \in Segs \ owned :
                \E s \in SlabsOf(g) :
                    Acquire(s, c, SlabsOf(g), emptySegs + 1, active, owned \cup {g})
    /\ UNCHANGED reclaimed
    /\ phase' = "open"

Release(g, emp) ==
    IF KeepSlabsOnRelease THEN emp ELSE emp \ SlabsOf(g)

Free(h) ==
    LET s == h[1]
        x == h[2]
        c == cls[s]
        g == s[1]
        wasFull == Full(s, c, freeSlots, bump)
        left == used[s] - 1
        act == active[g] - 1
    IN /\ phase # "closed"
       /\ h \in held
       /\ held' = held \ {h}
       /\ freeSlots' = [freeSlots EXCEPT ![s] = @ \cup {x}]
       /\ used' = [used EXCEPT ![s] = left]
       /\ phase' = "open"
       /\ UNCHANGED <<bump, served>>
       /\ IF left # 0
             THEN /\ avail' = IF wasFull /\ ~SkipFullRelink THEN [avail EXCEPT ![c] = @ \cup {s}] ELSE avail
                  /\ UNCHANGED <<owned, active, emptySegs, cls, empty, reclaimed>>
             ELSE /\ avail' = [avail EXCEPT ![c] = @ \ {s}]
                  /\ cls' = [cls EXCEPT ![s] = 0]
                  /\ active' = [active EXCEPT ![g] = act]
                  /\ IF act # 0
                        THEN /\ empty' = empty \cup {s}
                             /\ UNCHANGED <<owned, emptySegs, reclaimed>>
                        ELSE IF emptySegs >= MaxRetained /\ ~UnboundedRetention
                                THEN /\ empty' = Release(g, empty \cup {s})
                                     /\ owned' = owned \ {g}
                                     /\ reclaimed' = TRUE
                                     /\ UNCHANGED emptySegs
                                ELSE /\ empty' = empty \cup {s}
                                     /\ emptySegs' = emptySegs + 1
                                     /\ UNCHANGED <<owned, reclaimed>>

Trim ==
    LET idle == {g \in owned : active[g] = 0}
    IN /\ phase # "closed"
       /\ owned' = owned \ idle
       /\ empty' = empty \ UNION {SlabsOf(g) : g \in idle}
       /\ emptySegs' = 0
       /\ phase' = "trimmed"
       /\ UNCHANGED <<active, cls, bump, freeSlots, used, avail, held, served, reclaimed>>

Deinit ==
    /\ phase # "closed"
    /\ owned' = {}
    /\ active' = [g \in Segs |-> 0]
    /\ emptySegs' = 0
    /\ cls' = [s \in Slabs |-> 0]
    /\ used' = [s \in Slabs |-> 0]
    /\ avail' = [c \in Classes |-> {}]
    /\ empty' = {}
    /\ held' = {}
    /\ phase' = "closed"
    /\ UNCHANGED <<bump, freeSlots, served, reclaimed>>

Next ==
    \/ \E c \in Classes : Alloc(c)
    \/ \E h \in held : Free(h)
    \/ Trim
    \/ Deinit

Spec == Init /\ [][Next]_vars

UsedCountExact == \A s \in Slabs : used[s] = Cardinality({h \in held : h[1] = s})

DisjointLiveSlots ==
    /\ \A h1, h2 \in held : (h1[1] = h2[1] /\ h1[2] = h2[2]) => h1 = h2
    /\ \A s \in Slabs : cls[s] # 0 =>
          /\ LiveIn(s) \cap freeSlots[s] = {}
          /\ LiveIn(s) \cup freeSlots[s] = 1..bump[s]

SlotsWithinCapacity == \A h \in held : h[2] <= Cap[h[3]]

ClassCoherent == \A h \in held : cls[h[1]] = h[3]

ListMembershipCoherent ==
    /\ \A s \in Slabs : s \in empty <=> (s[1] \in owned /\ cls[s] = 0)
    /\ \A c \in Classes, s \in Slabs :
          s \in avail[c] <=> (s[1] \in owned /\ cls[s] = c /\ ~Full(s, c, freeSlots, bump))
    /\ \A s \in Slabs : cls[s] # 0 => used[s] > 0

NoDanglingSlabRef ==
    /\ empty \subseteq OwnedSlabs
    /\ \A c \in Classes : avail[c] \subseteq OwnedSlabs
    /\ \A h \in held : h[1][1] \in owned

SegmentAccountingExact ==
    /\ \A g \in owned : active[g] = Cardinality({s \in SlabsOf(g) : cls[s] # 0})
    /\ emptySegs = Cardinality({g \in owned : active[g] = 0})

BoundedRetention == Cardinality({g \in owned : active[g] = 0}) <= MaxRetained

TrimReclaims == phase = "trimmed" => (emptySegs = 0 /\ (held = {} => owned = {}))

DeinitReclaims == phase = "closed" => (owned = {} /\ held = {})

NotReachedCrossClassReuse == ~\E s \in Slabs : served[s] = Classes /\ cls[s] # 0
NotReachedSegmentReclaimed == ~reclaimed
NotReachedTrimmedToZero == ~(phase = "trimmed" /\ owned = {} /\ \E s \in Slabs : served[s] # {})
====
