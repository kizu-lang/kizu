import Lean
/-!
# Kizu Core Memory Safety Specification (Phase 2)

This file combines two verification layers for Kizu's memory safety:

1. **Machine-extracted compiler decision tables** (`BorrowTable`, `ResourceTable`,
   `RegionTable`): generated directly from `compiler::ownership_model` via
   `spec/ownership_machine.kizu` and `scripts/machine-lean/main.kizu`, and kept in
   sync on every `just selfhost` by `scripts/check-sources.sh`.
2. **Arbitrary-depth Core soundness proof** (`Core`):
   a structured core language with:
   - arbitrary-depth **multi-root region trees** (two independent parameter regions
     `r1` / `r2`, return region `-> T in r1`, child regions `regionChild`, and
     independent sibling backing regions `regionFresh`),
   - **hierarchical field paths** (`Place.field (path : List Nat)`) with
     parent/child overlap vs disjoint sibling field MVS exclusivity,
   - **lexical freeze** until enclosing block exit,
   - **linear resources** with `defer` and `errdefer` (including retirement on
     consume and inner-block expiration),
   - structured branches (`ifElse`) and **arbitrary-iteration loops** (`loop`).

   The static checker `Core.check` calls the extracted `BorrowTable.post`,
   `ResourceTable.post`, and `RegionTable.post` directly, and `Core.program_sound`
   proves that no accepted program can ever trigger any of the seven memory or
   resource safety faults.

Running `lean --run spec/CoreSafety.lean` emits `compiler/tests/mbt/core_safety.json`,
which `compiler/src/core_safety_mbt_test.kizu` replays against both the real Kizu
type/ownership checker and the Wasm (WASI) backend.
-/
open Lean (Json toJson)

namespace BorrowTable

inductive Outcome
  | allowed
  | rejectWholeMut
  | rejectWholeSharedForMut
  | rejectFieldSharedForMut
  | rejectFieldMut
  | rejectPartiallyConsumed
deriving Repr, DecidableEq

-- BEGIN GENERATED borrow state=BorrowState event=BorrowRequest table=table post=post applied=Allowed
inductive BorrowState
  | free
  | wholeShared
  | wholeMut
  | overlapFieldShared
  | overlapFieldMut
  | disjointFieldShared
  | disjointFieldMut
  | partiallyConsumed
deriving Repr, DecidableEq

inductive BorrowRequest
  | wholeShared
  | wholeMut
  | fieldShared
  | fieldMut
  | release
deriving Repr, DecidableEq

def table : BorrowState → BorrowRequest → Option BorrowState
  | .free, .wholeShared => some .wholeShared
  | .free, .wholeMut => some .wholeMut
  | .free, .fieldShared => some .overlapFieldShared
  | .free, .fieldMut => some .overlapFieldMut
  | .free, .release => some .free
  | .wholeShared, .wholeShared => some .wholeShared
  | .wholeShared, .fieldShared => some .wholeShared
  | .wholeShared, .release => some .free
  | .wholeMut, .release => some .free
  | .overlapFieldShared, .wholeShared => some .wholeShared
  | .overlapFieldShared, .fieldShared => some .overlapFieldShared
  | .overlapFieldShared, .release => some .free
  | .overlapFieldMut, .release => some .free
  | .disjointFieldShared, .wholeShared => some .wholeShared
  | .disjointFieldShared, .fieldShared => some .disjointFieldShared
  | .disjointFieldShared, .fieldMut => some .disjointFieldMut
  | .disjointFieldShared, .release => some .free
  | .disjointFieldMut, .fieldShared => some .disjointFieldMut
  | .disjointFieldMut, .fieldMut => some .disjointFieldMut
  | .disjointFieldMut, .release => some .free
  | .partiallyConsumed, .fieldShared => some .partiallyConsumed
  | .partiallyConsumed, .fieldMut => some .partiallyConsumed
  | .partiallyConsumed, .release => some .partiallyConsumed
  | _, _ => none

def post : BorrowState → BorrowRequest → BorrowState × Outcome
  | .free, .wholeShared => (.wholeShared, .allowed)
  | .free, .wholeMut => (.wholeMut, .allowed)
  | .free, .fieldShared => (.overlapFieldShared, .allowed)
  | .free, .fieldMut => (.overlapFieldMut, .allowed)
  | .free, .release => (.free, .allowed)
  | .wholeShared, .wholeShared => (.wholeShared, .allowed)
  | .wholeShared, .wholeMut => (.wholeShared, .rejectWholeSharedForMut)
  | .wholeShared, .fieldShared => (.wholeShared, .allowed)
  | .wholeShared, .fieldMut => (.wholeShared, .rejectWholeSharedForMut)
  | .wholeShared, .release => (.free, .allowed)
  | .wholeMut, .wholeShared => (.wholeMut, .rejectWholeMut)
  | .wholeMut, .wholeMut => (.wholeMut, .rejectWholeMut)
  | .wholeMut, .fieldShared => (.wholeMut, .rejectWholeMut)
  | .wholeMut, .fieldMut => (.wholeMut, .rejectWholeMut)
  | .wholeMut, .release => (.free, .allowed)
  | .overlapFieldShared, .wholeShared => (.wholeShared, .allowed)
  | .overlapFieldShared, .wholeMut => (.overlapFieldShared, .rejectFieldSharedForMut)
  | .overlapFieldShared, .fieldShared => (.overlapFieldShared, .allowed)
  | .overlapFieldShared, .fieldMut => (.overlapFieldShared, .rejectFieldSharedForMut)
  | .overlapFieldShared, .release => (.free, .allowed)
  | .overlapFieldMut, .wholeShared => (.overlapFieldMut, .rejectFieldMut)
  | .overlapFieldMut, .wholeMut => (.overlapFieldMut, .rejectFieldMut)
  | .overlapFieldMut, .fieldShared => (.overlapFieldMut, .rejectFieldMut)
  | .overlapFieldMut, .fieldMut => (.overlapFieldMut, .rejectFieldMut)
  | .overlapFieldMut, .release => (.free, .allowed)
  | .disjointFieldShared, .wholeShared => (.wholeShared, .allowed)
  | .disjointFieldShared, .wholeMut => (.disjointFieldShared, .rejectFieldSharedForMut)
  | .disjointFieldShared, .fieldShared => (.disjointFieldShared, .allowed)
  | .disjointFieldShared, .fieldMut => (.disjointFieldMut, .allowed)
  | .disjointFieldShared, .release => (.free, .allowed)
  | .disjointFieldMut, .wholeShared => (.disjointFieldMut, .rejectFieldMut)
  | .disjointFieldMut, .wholeMut => (.disjointFieldMut, .rejectFieldMut)
  | .disjointFieldMut, .fieldShared => (.disjointFieldMut, .allowed)
  | .disjointFieldMut, .fieldMut => (.disjointFieldMut, .allowed)
  | .disjointFieldMut, .release => (.free, .allowed)
  | .partiallyConsumed, .wholeShared => (.partiallyConsumed, .rejectPartiallyConsumed)
  | .partiallyConsumed, .wholeMut => (.partiallyConsumed, .rejectPartiallyConsumed)
  | .partiallyConsumed, .fieldShared => (.partiallyConsumed, .allowed)
  | .partiallyConsumed, .fieldMut => (.partiallyConsumed, .allowed)
  | .partiallyConsumed, .release => (.partiallyConsumed, .allowed)
-- END GENERATED

theorem whole_mut_excludes_all (e : BorrowRequest) (h : e ≠ .release) :
    (post .wholeMut e).2 ≠ .allowed := by
  cases e <;> simp_all [post]

theorem whole_shared_excludes_mut :
    (post .wholeShared .wholeMut).2 ≠ .allowed ∧
    (post .wholeShared .fieldMut).2 ≠ .allowed := by
  decide

theorem overlap_field_mut_excludes_all (e : BorrowRequest) (h : e ≠ .release) :
    (post .overlapFieldMut e).2 ≠ .allowed := by
  cases e <;> simp_all [post]

theorem overlap_field_shared_excludes_mut :
    (post .overlapFieldShared .wholeMut).2 ≠ .allowed ∧
    (post .overlapFieldShared .fieldMut).2 ≠ .allowed := by
  decide

theorem disjoint_field_allows_field_ops :
    (post .disjointFieldShared .fieldShared).2 = .allowed ∧
    (post .disjointFieldShared .fieldMut).2 = .allowed ∧
    (post .disjointFieldMut .fieldShared).2 = .allowed ∧
    (post .disjointFieldMut .fieldMut).2 = .allowed := by
  decide

theorem disjoint_field_mut_excludes_whole :
    (post .disjointFieldMut .wholeShared).2 ≠ .allowed ∧
    (post .disjointFieldMut .wholeMut).2 ≠ .allowed := by
  decide

theorem partially_consumed_excludes_whole :
    (post .partiallyConsumed .wholeShared).2 ≠ .allowed ∧
    (post .partiallyConsumed .wholeMut).2 ≠ .allowed := by
  decide

theorem release_restores_free (s : BorrowState) (h : s ≠ .partiallyConsumed) :
    post s .release = (.free, .allowed) := by
  cases s <;> simp_all [post]

end BorrowTable

namespace ResourceTable

inductive Outcome
  | allowed
  | rejectUseAfterConsume
  | rejectDeferProtected
  | rejectDoubleDefer
  | rejectDoubleErrDefer
  | rejectOverwriteBeforeCleanup
  | rejectOverwriteDeferReceiver
  | rejectOverwriteErrDeferReceiver
  | rejectLeakOnError
  | rejectLeakAtExit
  | rejectNoDeferToReplay
  | rejectAlreadyClosed
deriving Repr, DecidableEq

-- BEGIN GENERATED resource state=ResourceState event=ResourceEvent table=table post=post applied=Allowed
inductive ResourceState
  | live
  | deferScheduled
  | errDeferScheduled
  | consumed
  | errDeferRetired
  | closed
deriving Repr, DecidableEq

inductive ResourceEvent
  | use
  | consume
  | registerDefer
  | registerErrDefer
  | overwrite
  | tryErrorExit
  | normalExit
  | replayDefer
deriving Repr, DecidableEq

def table : ResourceState → ResourceEvent → Option ResourceState
  | .live, .use => some .live
  | .live, .consume => some .consumed
  | .live, .registerDefer => some .deferScheduled
  | .live, .registerErrDefer => some .errDeferScheduled
  | .deferScheduled, .use => some .deferScheduled
  | .deferScheduled, .tryErrorExit => some .closed
  | .deferScheduled, .normalExit => some .closed
  | .deferScheduled, .replayDefer => some .consumed
  | .errDeferScheduled, .use => some .errDeferScheduled
  | .errDeferScheduled, .consume => some .errDeferRetired
  | .errDeferScheduled, .tryErrorExit => some .closed
  | .consumed, .overwrite => some .live
  | .consumed, .tryErrorExit => some .closed
  | .consumed, .normalExit => some .closed
  | .errDeferRetired, .tryErrorExit => some .closed
  | .errDeferRetired, .normalExit => some .closed
  | _, _ => none

def post : ResourceState → ResourceEvent → ResourceState × Outcome
  | .live, .use => (.live, .allowed)
  | .live, .consume => (.consumed, .allowed)
  | .live, .registerDefer => (.deferScheduled, .allowed)
  | .live, .registerErrDefer => (.errDeferScheduled, .allowed)
  | .live, .overwrite => (.live, .rejectOverwriteBeforeCleanup)
  | .live, .tryErrorExit => (.live, .rejectLeakOnError)
  | .live, .normalExit => (.live, .rejectLeakAtExit)
  | .live, .replayDefer => (.live, .rejectNoDeferToReplay)
  | .deferScheduled, .use => (.deferScheduled, .allowed)
  | .deferScheduled, .consume => (.deferScheduled, .rejectDeferProtected)
  | .deferScheduled, .registerDefer => (.deferScheduled, .rejectDoubleDefer)
  | .deferScheduled, .registerErrDefer => (.deferScheduled, .rejectDoubleDefer)
  | .deferScheduled, .overwrite => (.deferScheduled, .rejectOverwriteDeferReceiver)
  | .deferScheduled, .tryErrorExit => (.closed, .allowed)
  | .deferScheduled, .normalExit => (.closed, .allowed)
  | .deferScheduled, .replayDefer => (.consumed, .allowed)
  | .errDeferScheduled, .use => (.errDeferScheduled, .allowed)
  | .errDeferScheduled, .consume => (.errDeferRetired, .allowed)
  | .errDeferScheduled, .registerDefer => (.errDeferScheduled, .rejectDoubleErrDefer)
  | .errDeferScheduled, .registerErrDefer => (.errDeferScheduled, .rejectDoubleErrDefer)
  | .errDeferScheduled, .overwrite => (.errDeferScheduled, .rejectOverwriteErrDeferReceiver)
  | .errDeferScheduled, .tryErrorExit => (.closed, .allowed)
  | .errDeferScheduled, .normalExit => (.errDeferScheduled, .rejectLeakAtExit)
  | .errDeferScheduled, .replayDefer => (.errDeferScheduled, .rejectNoDeferToReplay)
  | .consumed, .use => (.consumed, .rejectUseAfterConsume)
  | .consumed, .consume => (.consumed, .rejectUseAfterConsume)
  | .consumed, .registerDefer => (.consumed, .rejectUseAfterConsume)
  | .consumed, .registerErrDefer => (.consumed, .rejectUseAfterConsume)
  | .consumed, .overwrite => (.live, .allowed)
  | .consumed, .tryErrorExit => (.closed, .allowed)
  | .consumed, .normalExit => (.closed, .allowed)
  | .consumed, .replayDefer => (.consumed, .rejectUseAfterConsume)
  | .errDeferRetired, .use => (.errDeferRetired, .rejectUseAfterConsume)
  | .errDeferRetired, .consume => (.errDeferRetired, .rejectUseAfterConsume)
  | .errDeferRetired, .registerDefer => (.errDeferRetired, .rejectUseAfterConsume)
  | .errDeferRetired, .registerErrDefer => (.errDeferRetired, .rejectUseAfterConsume)
  | .errDeferRetired, .overwrite => (.errDeferRetired, .rejectOverwriteErrDeferReceiver)
  | .errDeferRetired, .tryErrorExit => (.closed, .allowed)
  | .errDeferRetired, .normalExit => (.closed, .allowed)
  | .errDeferRetired, .replayDefer => (.errDeferRetired, .rejectUseAfterConsume)
  | .closed, .use => (.closed, .rejectAlreadyClosed)
  | .closed, .consume => (.closed, .rejectAlreadyClosed)
  | .closed, .registerDefer => (.closed, .rejectAlreadyClosed)
  | .closed, .registerErrDefer => (.closed, .rejectAlreadyClosed)
  | .closed, .overwrite => (.closed, .rejectAlreadyClosed)
  | .closed, .tryErrorExit => (.closed, .rejectAlreadyClosed)
  | .closed, .normalExit => (.closed, .rejectAlreadyClosed)
  | .closed, .replayDefer => (.closed, .rejectAlreadyClosed)
-- END GENERATED

def run (s : ResourceState) : List ResourceEvent → ResourceState
  | [] => s
  | e :: es => run (post s e).1 es

theorem closed_absorbing (e : ResourceEvent) :
    post .closed e = (.closed, .rejectAlreadyClosed) := by
  cases e <;> rfl

theorem closed_stays (es : List ResourceEvent) : run .closed es = .closed := by
  induction es with
  | nil => rfl
  | cons e es ih => simp [run, closed_absorbing, ih]

theorem consumed_rejects_use_and_consume :
    (post .consumed .use).2 = .rejectUseAfterConsume ∧
    (post .consumed .consume).2 = .rejectUseAfterConsume := by
  decide

theorem errdefer_retired_rejects_use_and_consume :
    (post .errDeferRetired .use).2 = .rejectUseAfterConsume ∧
    (post .errDeferRetired .consume).2 = .rejectUseAfterConsume := by
  decide

theorem defer_prevents_direct_consume :
    post .deferScheduled .consume = (.deferScheduled, .rejectDeferProtected) := by
  rfl

theorem no_double_cleanup :
    (post .deferScheduled .registerDefer).2 ≠ .allowed ∧
    (post .deferScheduled .registerErrDefer).2 ≠ .allowed ∧
    (post .errDeferScheduled .registerDefer).2 ≠ .allowed ∧
    (post .errDeferScheduled .registerErrDefer).2 ≠ .allowed := by
  decide

theorem normal_exit_requires_handled (s : ResourceState)
    (h : (post s .normalExit).2 = .allowed) :
    s = .deferScheduled ∨ s = .consumed ∨ s = .errDeferRetired := by
  cases s <;> simp_all [post]

theorem error_exit_requires_handled (s : ResourceState)
    (h : (post s .tryErrorExit).2 = .allowed) :
    s = .deferScheduled ∨ s = .errDeferScheduled ∨ s = .consumed ∨ s = .errDeferRetired := by
  cases s <;> simp_all [post]

theorem errdefer_retires_on_consume :
    post .errDeferScheduled .consume = (.errDeferRetired, .allowed) ∧
    post .errDeferRetired .tryErrorExit = (.closed, .allowed) := by
  decide

theorem overwrite_rejected_when_cleanup_registered :
    (post .deferScheduled .overwrite).2 = .rejectOverwriteDeferReceiver ∧
    (post .errDeferScheduled .overwrite).2 = .rejectOverwriteErrDeferReceiver ∧
    (post .errDeferRetired .overwrite).2 = .rejectOverwriteErrDeferReceiver := by
  decide

end ResourceTable

namespace RegionTable

inductive Outcome
  | fits
  | rejectDepthEscape
  | rejectRootMismatch
  | rejectAmbiguousRoot
deriving Repr, DecidableEq

-- BEGIN GENERATED region state=RegionDepthRel event=RegionRootRel table=table post=post applied=Fits
inductive RegionDepthRel
  | valStatic
  | valOuterOrEq
  | valInner
deriving Repr, DecidableEq

inductive RegionRootRel
  | sameKnown
  | diffKnown
  | valAmbig
deriving Repr, DecidableEq

def table : RegionDepthRel → RegionRootRel → Option RegionDepthRel
  | .valStatic, .sameKnown => some .valStatic
  | .valStatic, .diffKnown => some .valStatic
  | .valStatic, .valAmbig => some .valStatic
  | .valOuterOrEq, .sameKnown => some .valOuterOrEq
  | _, _ => none

def post : RegionDepthRel → RegionRootRel → RegionDepthRel × Outcome
  | .valStatic, .sameKnown => (.valStatic, .fits)
  | .valStatic, .diffKnown => (.valStatic, .fits)
  | .valStatic, .valAmbig => (.valStatic, .fits)
  | .valOuterOrEq, .sameKnown => (.valOuterOrEq, .fits)
  | .valOuterOrEq, .diffKnown => (.valOuterOrEq, .rejectRootMismatch)
  | .valOuterOrEq, .valAmbig => (.valOuterOrEq, .rejectAmbiguousRoot)
  | .valInner, .sameKnown => (.valInner, .rejectDepthEscape)
  | .valInner, .diffKnown => (.valInner, .rejectDepthEscape)
  | .valInner, .valAmbig => (.valInner, .rejectDepthEscape)
-- END GENERATED

theorem val_inner_rejected (r : RegionRootRel) :
    (post .valInner r).2 = .rejectDepthEscape := by
  cases r <;> rfl

theorem diff_known_root_rejected :
    (post .valOuterOrEq .diffKnown).2 = .rejectRootMismatch := by
  rfl

theorem ambiguous_root_rejected :
    (post .valOuterOrEq .valAmbig).2 = .rejectAmbiguousRoot := by
  rfl

theorem static_always_fits (r : RegionRootRel) :
    (post .valStatic r).2 = .fits := by
  cases r <;> rfl

/-- Unconditional soundness characterization of `RegionTable.post`: after removing
the transitional wildcard variants, `RegionTable.post` accepts if and only if
the value is static or has depth ≤ destination depth within the same known root. -/
theorem fits_iff (d : RegionDepthRel) (r : RegionRootRel) :
    (post d r).2 = .fits ↔ d = .valStatic ∨ (d = .valOuterOrEq ∧ r = .sameKnown) := by
  cases d <;> cases r <;> simp [post]

end RegionTable

namespace Core

/-! ## Core language syntax (Phase 2: multi-root regions & hierarchical fields) -/

/-- A region identity `(depth, root)` where `depth ≥ 1` and `root ≥ 1`.
Function entry provides two independent parameter regions `(1, 1)` (`r1`) and
`(1, 2)` (`r2`), with return region `in r1 = (1, 1)`. -/
abbrev RegTag := Nat × Nat

/-- Prefix test on hierarchical field paths (`[]` = whole struct, `[0]` = `.a`,
`[0, 0]` = `.a.x`, `[1]` = `.b`, etc.). -/
def listPrefix : List Nat → List Nat → Bool
  | [], _ => true
  | _, [] => false
  | a :: as, b :: bs => (a == b) && listPrefix as bs

theorem listPrefix_refl (l : List Nat) : listPrefix l l = true := by
  induction l with
  | nil => rfl
  | cons x xs ih => simp [listPrefix, ih]

/-- Places are either an immutable root (`letBuf`), a mutable struct place with
an arbitrary-depth field path (`field path`, rooted in `r1 = (1, 1)`), or a
region-local buffer living in `(depth, root)`. -/
inductive Place
  | letBuf
  | field (path : List Nat)
  | regBuf (depth root : Nat)
deriving Repr, DecidableEq

def Place.isMut : Place → Bool
  | .letBuf => false
  | _ => true

def Place.regTag : Place → RegTag
  | .letBuf => (1, 1)
  | .field _ => (1, 1)
  | .regBuf d r => (d, r)

/-- Two places overlap iff they denote the same root and one path is a prefix of
the other. Disjoint sibling fields (e.g. `[0, 0]` vs `[0, 1]`, `[0]` vs `[1]`)
do not overlap. -/
def Place.overlaps : Place → Place → Bool
  | .letBuf, .letBuf => true
  | .field a, .field b => listPrefix a b || listPrefix b a
  | .regBuf d1 r1, .regBuf d2 r2 => (d1 == d2) && (r1 == r2)
  | _, _ => false

theorem Place.overlaps_refl (p : Place) : p.overlaps p = true := by
  cases p with
  | letBuf => rfl
  | field path => simp [Place.overlaps, listPrefix_refl]
  | regBuf d r => simp [Place.overlaps]

theorem Place.overlaps_symm (p1 p2 : Place) : p1.overlaps p2 = p2.overlaps p1 := by
  cases p1 <;> cases p2 <;> simp [Place.overlaps, Bool.or_comm]
  case regBuf.regBuf d1 r1 d2 r2 =>
    by_cases h1 : d1 = d2
    · subst h1
      by_cases h2 : r1 = r2
      · subst h2; rfl
      · simp [beq_false_of_ne h2, beq_false_of_ne (Ne.symm h2)]
    · simp [beq_false_of_ne h1, beq_false_of_ne (Ne.symm h1)]

/-- The seven memory/resource safety faults (matching `kizu_core_v1.tla`). -/
inductive Fault
  | useAfterFree
  | regionEscape
  | danglingView
  | aliasedMutation
  | resourceLeak
  | doubleResourceClose
  | resourceInRegion
deriving Repr, DecidableEq

/-- Static diagnostic classes predicted by `Core.check`. -/
inductive CheckErr
  | immutableWrite
  | frozenWrite
  | aliasedBorrow
  | regionEscape
  | outOfScopePlace
  | useAfterConsume
  | deferProtected
  | doubleCleanup
  | resourceLeak
  | loopConsume
  | branchMismatch
  | resourceInRegion
deriving Repr, DecidableEq

/-- Interprocedural function signature:
- `regArity`: number of region parameters (callee roots `1..regArity`)
- `varBinds`: for each `var` parameter, `some k` binds it `in anchor_k` (into `regArgs ++ varArgs`)
  and `none` gives it an independent `in _` fresh root (never `0`)
- `moveBinds`: for each `move` parameter, `some k` binds it `in anchor_k` (into `regArgs ++ varArgs`)
  and `none` gives it an independent `in _` fresh root (never `0`)
- `retBind`: `some k` binds `-> T in r_k` (`k < regArity`); `none` leaves return ambiguous `(0, 0)`. -/
structure FnSig where
  regArity : Nat
  varBinds : List (Option Nat)
  moveBinds : List (Option Nat)
  retBind : Option Nat
deriving Repr, DecidableEq

inductive Stmt
  | skip
  | seq (s1 s2 : Stmt)
  | block (body : Stmt)
  | regionChild (parentRoot : Nat) (body : Stmt)
  | regionFresh (body : Stmt)
  | withMut (p : Place) (body : Stmt)
  | takeView (p : Place)
  | readView (p : Place)
  | mutate (p : Place)
  | callExcl (p1 p2 : Place)
  | callReadMut (p1 p2 : Place)
  | storeReg (src : RegTag) (dst : RegTag)
  | callFn (sig : FnSig) (body : Stmt)
      (regArgs : List RegTag) (varArgs : List RegTag) (moveArgs : List RegTag)
      (retDst : Option RegTag)
  | useRes
  | closeRes
  | deferClose
  | errDeferClose
  | storeResInRegion
  | tryOp (bit : Nat)
  | ifElse (bit : Nat) (t e : Stmt)
  | loop (iters : Nat) (body : Stmt)
  | ret (val : RegTag)
deriving Repr, DecidableEq

/-! ## Static checker (executable, backed by all three extracted tables) -/

structure StaticEnv where
  curDepth : Nat
  nextRoot : Nat
  liveRegs : List RegTag
  retReg : RegTag
  frozen : List Place
  locked : List Place
  views : List Place
  resState : ResourceTable.ResourceState
  scopeHasDefer : Bool
  scopeHasErrDefer : Bool
  diverged : Bool
deriving Repr, DecidableEq

def paramRegsForSig (sig : FnSig) : List RegTag :=
  let total := sig.regArity + sig.varBinds.length + sig.moveBinds.length
  (List.range total).map (fun i => (1, i + 1))

def retRegForSig (sig : FnSig) : RegTag :=
  match sig.retBind with
  | some k => if k < sig.regArity then (1, k + 1) else (0, 0)
  | none => (0, 0)

def StaticEnv.initForSig (sig : FnSig) : StaticEnv :=
  let total := sig.regArity + sig.varBinds.length + sig.moveBinds.length
  { curDepth := 1
    nextRoot := total + 1
    liveRegs := paramRegsForSig sig
    retReg := retRegForSig sig
    frozen := []
    locked := []
    views := []
    resState := .live
    scopeHasDefer := false
    scopeHasErrDefer := false
    diverged := false }

def StaticEnv.init : StaticEnv :=
  { curDepth := 1
    nextRoot := 3
    liveRegs := [(1, 1), (1, 2)]
    retReg := (1, 1)
    frozen := []
    locked := []
    views := []
    resState := .live
    scopeHasDefer := false
    scopeHasErrDefer := false
    diverged := false }

def hasOverlap (ps : List Place) (p : Place) : Bool :=
  ps.any (fun q => q.overlaps p)

def placeInScope (Γ : StaticEnv) (p : Place) : Bool :=
  decide (p.regTag ∈ Γ.liveRegs)

/-- Maps a hierarchical place's overlap with active locks/freezes into the
compiler's extracted `BorrowTable.BorrowState`. -/
def placeBorrowState (Γ : StaticEnv) (p : Place) : BorrowTable.BorrowState :=
  if hasOverlap Γ.locked p then .overlapFieldMut
  else if hasOverlap Γ.frozen p then .overlapFieldShared
  else if Γ.locked ≠ [] then .disjointFieldMut
  else if Γ.frozen ≠ [] then .disjointFieldShared
  else .free

def checkPlaceWrite (Γ : StaticEnv) (p : Place) : Except CheckErr Unit :=
  if !placeInScope Γ p then .error .outOfScopePlace
  else if !p.isMut then .error .immutableWrite
  else
    match (BorrowTable.post (placeBorrowState Γ p) .fieldMut).2 with
    | .allowed => .ok ()
    | .rejectFieldSharedForMut => .error .frozenWrite
    | _ => .error .aliasedBorrow

def checkPlaceRead (Γ : StaticEnv) (p : Place) : Except CheckErr Unit :=
  if !placeInScope Γ p then .error .outOfScopePlace
  else
    match (BorrowTable.post (placeBorrowState Γ p) .fieldShared).2 with
    | .allowed => .ok ()
    | _ => .error .aliasedBorrow

/-- Checks whether a region-backed value `src = (vd, vr)` fits destination
`dst = (dd, dr)` using the compiler's extracted `RegionTable.post`. -/
def checkRegionFits (src dst : RegTag) : Except CheckErr Unit :=
  let depthRel : RegionTable.RegionDepthRel :=
    if src.1 = 0 then .valStatic
    else if src.1 > dst.1 then .valInner
    else .valOuterOrEq
  let rootRel : RegionTable.RegionRootRel :=
    if src.2 = 0 || dst.2 = 0 then .valAmbig
    else if src.2 = dst.2 then .sameKnown
    else .diffKnown
  match (RegionTable.post depthRel rootRel).2 with
  | .fits => .ok ()
  | _ => .error .regionEscape

def mapResourceErr : ResourceTable.Outcome → CheckErr
  | .rejectUseAfterConsume => .useAfterConsume
  | .rejectDeferProtected => .deferProtected
  | .rejectDoubleDefer => .doubleCleanup
  | .rejectDoubleErrDefer => .doubleCleanup
  | .rejectLeakOnError => .resourceLeak
  | .rejectLeakAtExit => .resourceLeak
  | _ => .useAfterConsume

def stepResource (Γ : StaticEnv) (ev : ResourceTable.ResourceEvent) :
    Except CheckErr ResourceTable.ResourceState :=
  let res := ResourceTable.post Γ.resState ev
  if res.2 = .allowed then .ok res.1
  else .error (mapResourceErr res.2)

def exitScopeStatic (outer inner : StaticEnv) : Except CheckErr StaticEnv :=
  if inner.diverged then
    .ok { outer with resState := inner.resState, diverged := true }
  else if inner.scopeHasDefer then
    match ResourceTable.post inner.resState .replayDefer with
    | (next, .allowed) => .ok { outer with resState := next, diverged := false }
    | (_, o) => .error (mapResourceErr o)
  else if inner.scopeHasErrDefer then
    match inner.resState with
    | .errDeferScheduled => .ok { outer with resState := .live, diverged := false }
    | .errDeferRetired => .ok { outer with resState := .consumed, diverged := false }
    | _ => .error .useAfterConsume
  else
    .ok { outer with resState := inner.resState, diverged := false }

def callAnchors (regArgs varArgs : List RegTag) : List RegTag :=
  regArgs ++ varArgs

def callAllArgs (regArgs varArgs moveArgs : List RegTag) (retDst : Option RegTag) : List RegTag :=
  regArgs ++ varArgs ++ moveArgs ++ (match retDst with | some d => [d] | none => [])

def checkAllLive (live : List RegTag) : List RegTag → Bool
  | [] => true
  | t :: ts => decide (t ∈ live) && checkAllLive live ts

def collectVarPairs (anchors : List RegTag) :
    List (RegTag × Option Nat) → Option (List (RegTag × RegTag))
  | [] => some []
  | (_v, none) :: rest => collectVarPairs anchors rest
  | (v, some k) :: rest =>
    match anchors[k]?, collectVarPairs anchors rest with
    | some a, some ps => some ((a, v) :: (v, a) :: ps)
    | _, _ => none

def collectMovePairs (anchors : List RegTag) :
    List (RegTag × Option Nat) → Option (List (RegTag × RegTag))
  | [] => some []
  | (_m, none) :: rest => collectMovePairs anchors rest
  | (m, some k) :: rest =>
    match anchors[k]?, collectMovePairs anchors rest with
    | some a, some ps => some ((m, a) :: ps)
    | _, _ => none

def callTransferPairs (sig : FnSig) (regArgs varArgs moveArgs : List RegTag)
    (retDst : Option RegTag) : Option (List (RegTag × RegTag)) :=
  if regArgs.length ≠ sig.regArity || varArgs.length ≠ sig.varBinds.length ||
      moveArgs.length ≠ sig.moveBinds.length then
    none
  else
    let anchors := callAnchors regArgs varArgs
    let retPairs? : Option (List (RegTag × RegTag)) :=
      match retDst with
      | none => some []
      | some d =>
        match sig.retBind with
        | none => none
        | some k =>
          match regArgs[k]? with
          | none => none
          | some a => some [(a, d)]
    match collectVarPairs anchors (varArgs.zip sig.varBinds),
          collectMovePairs anchors (moveArgs.zip sig.moveBinds),
          retPairs? with
    | some vp, some mp, some rp => some (vp ++ mp ++ rp)
    | _, _, _ => none

def checkTransferPairs : List (RegTag × RegTag) → Except CheckErr Unit
  | [] => .ok ()
  | (s, d) :: ps =>
    match checkRegionFits s d with
    | .error e => .error e
    | .ok () => checkTransferPairs ps

def rootActive (regs : List RegTag) (root : Nat) : Bool :=
  regs.any (fun reg => reg.2 == root)

def check (Γ : StaticEnv) (s : Stmt) : Except CheckErr StaticEnv :=
  if Γ.diverged then .ok Γ
  else
    match s with
    | .skip => .ok Γ
    | .seq s1 s2 =>
      match check Γ s1 with
      | .error e => .error e
      | .ok Γ1 => check Γ1 s2
    | .block body =>
      let inner := { Γ with scopeHasDefer := false, scopeHasErrDefer := false }
      match check inner body with
      | .error e => .error e
      | .ok Γ1 => exitScopeStatic Γ Γ1
    | .regionChild parentRoot body =>
      if !rootActive Γ.liveRegs parentRoot then .error .outOfScopePlace
      else
        let newReg : RegTag := (Γ.curDepth + 1, parentRoot)
        let inner := { Γ with
          curDepth := Γ.curDepth + 1
          liveRegs := newReg :: Γ.liveRegs
          scopeHasDefer := false
          scopeHasErrDefer := false }
        match check inner body with
        | .error e => .error e
        | .ok Γ1 => exitScopeStatic Γ Γ1
    | .regionFresh body =>
      let newReg : RegTag := (Γ.curDepth + 1, Γ.nextRoot)
      let inner := { Γ with
        curDepth := Γ.curDepth + 1
        nextRoot := Γ.nextRoot + 1
        liveRegs := newReg :: Γ.liveRegs
        scopeHasDefer := false
        scopeHasErrDefer := false }
      match check inner body with
      | .error e => .error e
      | .ok Γ1 => exitScopeStatic Γ Γ1
    | .withMut p body =>
      match checkPlaceWrite Γ p with
      | .error e => .error e
      | .ok () =>
        let inner := { Γ with
          locked := p :: Γ.locked
          scopeHasDefer := false
          scopeHasErrDefer := false }
        match check inner body with
        | .error e => .error e
        | .ok Γ1 => exitScopeStatic Γ Γ1
    | .takeView p =>
      match checkPlaceRead Γ p with
      | .error e => .error e
      | .ok () =>
        let frozen' := if p.isMut then p :: Γ.frozen else Γ.frozen
        .ok { Γ with frozen := frozen', views := p :: Γ.views }
    | .readView p =>
      if !placeInScope Γ p then .error .outOfScopePlace
      else if p ∉ Γ.views then .error .outOfScopePlace
      else .ok Γ
    | .mutate p =>
      match checkPlaceWrite Γ p with
      | .error e => .error e
      | .ok () => .ok Γ
    | .callExcl p1 p2 =>
      match checkPlaceWrite Γ p1 with
      | .error e => .error e
      | .ok () =>
        match checkPlaceWrite Γ p2 with
        | .error e => .error e
        | .ok () =>
          if p1.overlaps p2 then .error .aliasedBorrow
          else .ok Γ
    | .callReadMut p1 p2 =>
      match checkPlaceRead Γ p1 with
      | .error e => .error e
      | .ok () =>
        match checkPlaceWrite Γ p2 with
        | .error e => .error e
        | .ok () =>
          if p1.overlaps p2 then .error .aliasedBorrow
          else .ok Γ
    | .storeReg src dst =>
      if src ∉ Γ.liveRegs || dst ∉ Γ.liveRegs then .error .outOfScopePlace
      else
        match checkRegionFits src dst with
        | .error e => .error e
        | .ok () => .ok Γ
    | .callFn sig body regArgs varArgs moveArgs retDst =>
      if !checkAllLive Γ.liveRegs (callAllArgs regArgs varArgs moveArgs retDst) then
        .error .outOfScopePlace
      else
        match callTransferPairs sig regArgs varArgs moveArgs retDst with
        | none => .error .regionEscape
        | some pairs =>
          match checkTransferPairs pairs with
          | .error e => .error e
          | .ok () =>
            match check (StaticEnv.initForSig sig) body with
            | .error e => .error e
            | .ok Γc =>
              if Γc.diverged then .ok Γ
              else
                match stepResource Γc .normalExit with
                | .error e => .error e
                | .ok _ => .ok Γ
    | .useRes =>
      match stepResource Γ .use with
      | .error e => .error e
      | .ok next => .ok { Γ with resState := next }
    | .closeRes =>
      match stepResource Γ .consume with
      | .error e => .error e
      | .ok next => .ok { Γ with resState := next }
    | .deferClose =>
      match stepResource Γ .registerDefer with
      | .error e => .error e
      | .ok next => .ok { Γ with resState := next, scopeHasDefer := true }
    | .errDeferClose =>
      match stepResource Γ .registerErrDefer with
      | .error e => .error e
      | .ok next => .ok { Γ with resState := next, scopeHasErrDefer := true }
    | .storeResInRegion =>
      .error .resourceInRegion
    | .tryOp _ =>
      match stepResource Γ .tryErrorExit with
      | .error e => .error e
      | .ok _ => .ok Γ
    | .ifElse _ t e =>
      let branchIn := { Γ with scopeHasDefer := false, scopeHasErrDefer := false }
      match check branchIn t with
      | .error err => .error err
      | .ok Γt0 =>
        match exitScopeStatic Γ Γt0 with
        | .error err => .error err
        | .ok Γt =>
          match check branchIn e with
          | .error err => .error err
          | .ok Γe0 =>
            match exitScopeStatic Γ Γe0 with
            | .error err => .error err
            | .ok Γe =>
              if Γt.diverged && Γe.diverged then
                .ok { Γ with diverged := true }
              else if Γt.diverged then
                .ok Γe
              else if Γe.diverged then
                .ok Γt
              else if Γt.resState = Γe.resState then
                .ok { Γ with resState := Γt.resState, diverged := false }
              else
                .error .branchMismatch
    | .loop _ body =>
      let bodyIn := { Γ with scopeHasDefer := false, scopeHasErrDefer := false }
      match check bodyIn body with
      | .error err => .error err
      | .ok Γb0 =>
        match exitScopeStatic Γ Γb0 with
        | .error err => .error err
        | .ok Γb =>
          if Γb.diverged || Γb.resState ≠ Γ.resState then
            .error .loopConsume
          else
            .ok Γ
    | .ret val =>
      if val ∉ Γ.liveRegs then .error .outOfScopePlace
      else
        match checkRegionFits val Γ.retReg with
        | .error err => .error err
        | .ok () =>
          match stepResource Γ .normalExit with
          | .error err => .error err
          | .ok _ => .ok { Γ with diverged := true }

def checkProgram (s : Stmt) : Except CheckErr StaticEnv :=
  match check StaticEnv.init s with
  | .error e => .error e
  | .ok Γ =>
    if Γ.diverged then .ok Γ
    else
      match stepResource Γ .normalExit with
      | .error e => .error e
      | .ok _ => .ok Γ

/-! ## Operational semantics -/

structure CleanupFrame where
  defers : Nat
  errDefers : Nat
deriving Repr, DecidableEq

structure RuntimeState where
  curDepth : Nat
  nextRoot : Nat
  liveRegs : List RegTag
  paramRegs : List RegTag
  retReg : RegTag
  stored : List (RegTag × RegTag)
  placeGen : Place → Nat
  views : List (List (Place × Nat))
  locked : List Place
  resAlive : Bool
  frames : List CleanupFrame
  trace : List Int

def RuntimeState.initForSig (sig : FnSig) : RuntimeState :=
  let total := sig.regArity + sig.varBinds.length + sig.moveBinds.length
  let pRegs := paramRegsForSig sig
  { curDepth := 1
    nextRoot := total + 1
    liveRegs := pRegs
    paramRegs := pRegs
    retReg := retRegForSig sig
    stored := []
    placeGen := fun _ => 0
    views := [[]]
    locked := []
    resAlive := true
    frames := [{ defers := 0, errDefers := 0 }]
    trace := [] }

def RuntimeState.init : RuntimeState :=
  { curDepth := 1
    nextRoot := 3
    liveRegs := [(1, 1), (1, 2)]
    paramRegs := [(1, 1), (1, 2)]
    retReg := (1, 1)
    stored := []
    placeGen := fun _ => 0
    views := [[]]
    locked := []
    resAlive := true
    frames := [{ defers := 0, errDefers := 0 }]
    trace := [] }

inductive Outcome
  | ok (σ : RuntimeState)
  | returned (σ : RuntimeState)
  | errored (σ : RuntimeState)
  | fault (f : Fault)

def bitSet (flag b : Nat) : Bool :=
  (flag / (2 ^ b)) % 2 == 1

/-- Mutating a place `p` invalidates (bumps generation of) every place `q` that
overlaps `p` — including ancestors, descendants, and `p` itself — while leaving
disjoint sibling fields untouched. -/
def bumpGenOverlap (gen : Place → Nat) (p : Place) : Place → Nat :=
  fun q => if p.overlaps q then gen q + 1 else gen q

def sumDefers : List CleanupFrame → Nat
  | [] => 0
  | f :: fs => f.defers + sumDefers fs

def sumErrDefers : List CleanupFrame → Nat
  | [] => 0
  | f :: fs => f.errDefers + sumErrDefers fs

def topDefers : List CleanupFrame → Nat
  | [] => 0
  | f :: _ => f.defers

def topErrDefers : List CleanupFrame → Nat
  | [] => 0
  | f :: _ => f.errDefers

def addTopDefer : List CleanupFrame → List CleanupFrame
  | [] => [{ defers := 1, errDefers := 0 }]
  | f :: fs => { f with defers := f.defers + 1 } :: fs

def addTopErrDefer : List CleanupFrame → List CleanupFrame
  | [] => [{ defers := 0, errDefers := 1 }]
  | f :: fs => { f with errDefers := f.errDefers + 1 } :: fs

def pushView (v : Place × Nat) : List (List (Place × Nat)) → List (List (Place × Nat))
  | [] => [[v]]
  | vs :: vss => (v :: vs) :: vss

def lookupView (p : Place) : List (List (Place × Nat)) → Option Nat
  | [] => none
  | vs :: vss =>
    match vs.find? (fun e => e.1 == p) with
    | some (_, g) => some g
    | none => lookupView p vss

def runCloses (n : Nat) (alive : Bool) (tr : List Int) : Except Fault (Bool × List Int) :=
  match n with
  | 0 => .ok (alive, tr)
  | k + 1 =>
    if alive then runCloses k false (tr ++ [9])
    else .error .doubleResourceClose

/-- Every slot whose destination region still lives in `live` must hold a value
whose source region also still lives in `live`. -/
def survivingSlotsSafe (live : List RegTag) (slots : List (RegTag × RegTag)) : Bool :=
  slots.all (fun e => if decide (e.2 ∈ live) then decide (e.1 ∈ live) else true)

def pruneDeadSlots (live : List RegTag) (slots : List (RegTag × RegTag)) : List (RegTag × RegTag) :=
  slots.filter (fun e => decide (e.2 ∈ live))

def exitFrameRuntime (σ : RuntimeState) (newDepth newNextRoot : Nat)
    (newLiveRegs newParamRegs : List RegTag) (newRetReg : RegTag) (newLocked : List Place) : Outcome :=
  match σ.frames with
  | [] => .fault .doubleResourceClose
  | f :: rest =>
    if !survivingSlotsSafe newLiveRegs σ.stored then
      .fault .regionEscape
    else
      match runCloses f.defers σ.resAlive σ.trace with
      | .error flt => .fault flt
      | .ok (alive', tr') =>
        .ok { σ with
          curDepth := newDepth
          nextRoot := newNextRoot
          liveRegs := newLiveRegs
          paramRegs := newParamRegs
          retReg := newRetReg
          stored := pruneDeadSlots newLiveRegs σ.stored
          views := σ.views.tail
          locked := newLocked
          resAlive := alive'
          frames := rest
          trace := tr' }

def exitFunctionNormal (val : RegTag) (σ : RuntimeState) : Outcome :=
  if val ≠ σ.retReg then .fault .regionEscape
  else if !survivingSlotsSafe σ.paramRegs σ.stored then .fault .regionEscape
  else
    match runCloses (sumDefers σ.frames) σ.resAlive σ.trace with
    | .error flt => .fault flt
    | .ok (alive', tr') =>
      if alive' then .fault .resourceLeak
      else .returned { σ with resAlive := false, trace := tr' ++ [0] }

def exitFunctionError (σ : RuntimeState) : Outcome :=
  if !survivingSlotsSafe σ.paramRegs σ.stored then .fault .regionEscape
  else
    match runCloses (sumDefers σ.frames) σ.resAlive σ.trace with
    | .error flt => .fault flt
    | .ok (alive1, tr1) =>
      let errCount := if alive1 then sumErrDefers σ.frames else 0
      match runCloses errCount alive1 tr1 with
      | .error flt => .fault flt
      | .ok (alive2, tr2) =>
        if alive2 then .fault .resourceLeak
        else .errored { σ with resAlive := false, trace := tr2 ++ [-1] }

def evalLoop (runTurn : RuntimeState → Outcome) : Nat → RuntimeState → Outcome
  | 0, st => .ok st
  | n + 1, st =>
    let stIn := { st with
      views := [] :: st.views
      frames := { defers := 0, errDefers := 0 } :: st.frames }
    match runTurn stIn with
    | .ok st1 =>
      match exitFrameRuntime st1 st.curDepth st.nextRoot st.liveRegs st.paramRegs st.retReg st.locked with
      | .ok st2 => evalLoop runTurn n st2
      | other => other
    | other => other

def transferPairsSafe (live : List RegTag) : List (RegTag × RegTag) → Bool
  | [] => true
  | (s, d) :: ps =>
    decide (s ∈ live) && decide (d ∈ live) && decide (s.2 = d.2) && decide (s.1 ≤ d.1) &&
      transferPairsSafe live ps

def eval (flag : Nat) (σ : RuntimeState) : Stmt → Outcome
  | .skip => .ok σ
  | .seq s1 s2 =>
    match eval flag σ s1 with
    | .ok σ1 => eval flag σ1 s2
    | other => other
  | .block body =>
    let σIn := { σ with
      views := [] :: σ.views
      frames := { defers := 0, errDefers := 0 } :: σ.frames }
    match eval flag σIn body with
    | .ok σ1 => exitFrameRuntime σ1 σ.curDepth σ.nextRoot σ.liveRegs σ.paramRegs σ.retReg σ.locked
    | other => other
  | .regionChild parentRoot body =>
    let newReg : RegTag := (σ.curDepth + 1, parentRoot)
    let σIn := { σ with
      curDepth := σ.curDepth + 1
      liveRegs := newReg :: σ.liveRegs
      views := [] :: σ.views
      frames := { defers := 0, errDefers := 0 } :: σ.frames }
    match eval flag σIn body with
    | .ok σ1 => exitFrameRuntime σ1 σ.curDepth σ.nextRoot σ.liveRegs σ.paramRegs σ.retReg σ.locked
    | other => other
  | .regionFresh body =>
    let newReg : RegTag := (σ.curDepth + 1, σ.nextRoot)
    let σIn := { σ with
      curDepth := σ.curDepth + 1
      nextRoot := σ.nextRoot + 1
      liveRegs := newReg :: σ.liveRegs
      views := [] :: σ.views
      frames := { defers := 0, errDefers := 0 } :: σ.frames }
    match eval flag σIn body with
    | .ok σ1 => exitFrameRuntime σ1 σ.curDepth σ.nextRoot σ.liveRegs σ.paramRegs σ.retReg σ.locked
    | other => other
  | .withMut p body =>
    if p.regTag ∉ σ.liveRegs then .fault .useAfterFree
    else if hasOverlap σ.locked p then .fault .aliasedMutation
    else
      let σIn := { σ with
        views := [] :: σ.views
        locked := p :: σ.locked
        frames := { defers := 0, errDefers := 0 } :: σ.frames }
      match eval flag σIn body with
      | .ok σ1 => exitFrameRuntime σ1 σ.curDepth σ.nextRoot σ.liveRegs σ.paramRegs σ.retReg σ.locked
      | other => other
  | .takeView p =>
    if p.regTag ∉ σ.liveRegs then .fault .useAfterFree
    else if hasOverlap σ.locked p then .fault .aliasedMutation
    else .ok { σ with views := pushView (p, σ.placeGen p) σ.views }
  | .readView p =>
    if p.regTag ∉ σ.liveRegs then .fault .danglingView
    else
      match lookupView p σ.views with
      | none => .fault .danglingView
      | some g =>
        if g = σ.placeGen p then .ok { σ with trace := σ.trace ++ [2] }
        else .fault .danglingView
  | .mutate p =>
    if p.regTag ∉ σ.liveRegs then .fault .useAfterFree
    else if hasOverlap σ.locked p then .fault .aliasedMutation
    else .ok { σ with placeGen := bumpGenOverlap σ.placeGen p, trace := σ.trace ++ [3] }
  | .callExcl p1 p2 =>
    if p1.regTag ∉ σ.liveRegs || p2.regTag ∉ σ.liveRegs then .fault .useAfterFree
    else if p1.overlaps p2 || hasOverlap σ.locked p1 || hasOverlap σ.locked p2 then
      .fault .aliasedMutation
    else
      let gen1 := bumpGenOverlap σ.placeGen p1
      let gen2 := bumpGenOverlap gen1 p2
      .ok { σ with placeGen := gen2, trace := σ.trace ++ [4] }
  | .callReadMut p1 p2 =>
    if p1.regTag ∉ σ.liveRegs || p2.regTag ∉ σ.liveRegs then .fault .useAfterFree
    else if p1.overlaps p2 || hasOverlap σ.locked p1 || hasOverlap σ.locked p2 then
      .fault .aliasedMutation
    else
      .ok { σ with placeGen := bumpGenOverlap σ.placeGen p2, trace := σ.trace ++ [5] }
  | .storeReg src dst =>
    if src ∉ σ.liveRegs || dst ∉ σ.liveRegs then .fault .useAfterFree
    else .ok { σ with stored := (src, dst) :: σ.stored }
  | .callFn sig body regArgs varArgs moveArgs retDst =>
    if !checkAllLive σ.liveRegs (callAllArgs regArgs varArgs moveArgs retDst) then
      .fault .useAfterFree
    else
      match callTransferPairs sig regArgs varArgs moveArgs retDst with
      | none => .fault .regionEscape
      | some pairs =>
        if !transferPairsSafe σ.liveRegs pairs then .fault .regionEscape
        else
          match eval flag (RuntimeState.initForSig sig) body with
          | .fault flt => .fault flt
          | .returned _ => .ok { σ with stored := pairs ++ σ.stored }
          | .errored _ => .ok { σ with stored := pairs ++ σ.stored }
          | .ok σc =>
            match exitFunctionNormal σc.retReg σc with
            | .fault flt => .fault flt
            | _ => .ok { σ with stored := pairs ++ σ.stored }
  | .useRes =>
    if σ.resAlive then .ok { σ with trace := σ.trace ++ [1] }
    else .fault .useAfterFree
  | .closeRes =>
    if σ.resAlive then .ok { σ with resAlive := false, trace := σ.trace ++ [9] }
    else .fault .doubleResourceClose
  | .deferClose =>
    .ok { σ with frames := addTopDefer σ.frames }
  | .errDeferClose =>
    .ok { σ with frames := addTopErrDefer σ.frames }
  | .storeResInRegion =>
    .fault .resourceInRegion
  | .tryOp b =>
    if bitSet flag b then exitFunctionError σ
    else .ok σ
  | .ifElse b t e =>
    let σIn := { σ with
      views := [] :: σ.views
      frames := { defers := 0, errDefers := 0 } :: σ.frames }
    let res := if bitSet flag b then eval flag σIn t else eval flag σIn e
    match res with
    | .ok σ1 => exitFrameRuntime σ1 σ.curDepth σ.nextRoot σ.liveRegs σ.paramRegs σ.retReg σ.locked
    | other => other
  | .loop iters body =>
    evalLoop (fun st => eval flag st body) iters σ
  | .ret val =>
    exitFunctionNormal val σ
termination_by s => sizeOf s

def evalProgram (flag : Nat) (s : Stmt) : Outcome :=
  match eval flag RuntimeState.init s with
  | .ok σ => exitFunctionNormal (1, 1) σ
  | other => other

/-! ## Simulation relation and soundness proof (arbitrary depth, roots, paths, loops) -/

def ResInv (Γ : StaticEnv) (σ : RuntimeState) : Prop :=
  σ.frames ≠ [] ∧
  (Γ.scopeHasDefer = true → topDefers σ.frames = 1) ∧
  (Γ.scopeHasDefer = false → topDefers σ.frames = 0) ∧
  (Γ.scopeHasErrDefer = true → topErrDefers σ.frames = 1) ∧
  (Γ.scopeHasErrDefer = false → topErrDefers σ.frames = 0) ∧
  match Γ.resState with
  | .live => σ.resAlive = true ∧ sumDefers σ.frames = 0 ∧ sumErrDefers σ.frames = 0
  | .deferScheduled => σ.resAlive = true ∧ sumDefers σ.frames = 1 ∧ sumErrDefers σ.frames = 0
  | .errDeferScheduled => σ.resAlive = true ∧ sumDefers σ.frames = 0 ∧ sumErrDefers σ.frames = 1
  | .consumed => σ.resAlive = false ∧ sumDefers σ.frames = 0 ∧ sumErrDefers σ.frames = 0
  | .errDeferRetired => σ.resAlive = false ∧ sumDefers σ.frames = 0 ∧ sumErrDefers σ.frames = 1
  | .closed => False

/-- Multi-root region invariant:
1. Runtime and static region sets match exactly.
2. Every live region has `1 ≤ depth ≤ curDepth`, `1 ≤ root < nextRoot`, and
   parameter regions `(1, 1)`, `(1, 2)` are always live.
3. Every stored slot `(src, dst)` has `src` live, `dst` live, same root family
   `src.2 = dst.2`, and `src.1 ≤ dst.1` — which ensures `src` strictly outlives
   `dst` across every child and sibling region exit. -/
def RegionsInv (Γ : StaticEnv) (σ : RuntimeState) : Prop :=
  σ.curDepth = Γ.curDepth ∧
  σ.nextRoot = Γ.nextRoot ∧
  σ.liveRegs = Γ.liveRegs ∧
  σ.retReg = Γ.retReg ∧
  (1 ≤ Γ.nextRoot ∧ ∀ reg, reg ∈ σ.paramRegs → reg.1 = 1 ∧ 1 ≤ reg.2 ∧ reg ∈ Γ.liveRegs) ∧
  (Γ.retReg = (0, 0) ∨ (Γ.retReg.1 = 1 ∧ 1 ≤ Γ.retReg.2 ∧ Γ.retReg ∈ Γ.liveRegs)) ∧
  (∀ reg, reg ∈ Γ.liveRegs → 1 ≤ reg.1 ∧ reg.1 ≤ Γ.curDepth ∧ 1 ≤ reg.2 ∧ reg.2 < Γ.nextRoot) ∧
  (∀ src dst, (src, dst) ∈ σ.stored → src ∈ σ.liveRegs ∧ dst ∈ σ.liveRegs ∧ src.2 = dst.2 ∧ src.1 ≤ dst.1)

/-- View invariant: every statically tracked view lives in a live region, has an
up-to-date generation, and if mutable is lexically frozen in `Γ`. -/
def ViewsInv (Γ : StaticEnv) (σ : RuntimeState) : Prop :=
  ∀ p, p ∈ Γ.views →
    p.regTag ∈ σ.liveRegs ∧
    lookupView p σ.views = some (σ.placeGen p) ∧
    (p.isMut = true → p ∈ Γ.frozen)

structure Rel (Γ : StaticEnv) (σ : RuntimeState) : Prop where
  regsOk : RegionsInv Γ σ
  lockedSub : ∀ p, p ∈ σ.locked → p ∈ Γ.locked
  viewsOk : ViewsInv Γ σ
  resOk : ResInv Γ σ
  notDiverged : Γ.diverged = false

/-- Post-condition: never faults, preserves `Rel` on normal continuation,
preserves generations of every place overlapping any outer frozen place (or
immutable place), and keeps outer view/frame tails intact. -/
def SafeOutcome (Γ0 Γ' : StaticEnv) (σ0 : RuntimeState) (o : Outcome) : Prop :=
  match o with
  | .fault _ => False
  | .returned _ => True
  | .errored _ => True
  | .ok σ' =>
    Γ'.diverged = false ∧
    Rel Γ' σ' ∧
    (∀ p, p ∈ Γ0.frozen → p ∈ Γ'.frozen) ∧
    (∀ p, (p ∈ Γ0.frozen ∨ p.isMut = false) → σ'.placeGen p = σ0.placeGen p) ∧
    σ'.views.tail = σ0.views.tail ∧
    σ'.frames.tail = σ0.frames.tail

/-! ### Helper lemmas -/

theorem hasOverlap_eq_true_iff {ps : List Place} {p : Place} :
    hasOverlap ps p = true ↔ ∃ q ∈ ps, q.overlaps p = true := by
  simp [hasOverlap]

theorem hasOverlap_eq_false_iff {ps : List Place} {p : Place} :
    hasOverlap ps p = false ↔ ∀ q ∈ ps, q.overlaps p = false := by
  simp [hasOverlap]

theorem hasOverlap_mono {ps1 ps2 : List Place} {p : Place}
    (hSub : ∀ q, q ∈ ps1 → q ∈ ps2) (hFalse : hasOverlap ps2 p = false) :
    hasOverlap ps1 p = false := by
  rw [hasOverlap_eq_false_iff] at hFalse ⊢
  intro q hq
  exact hFalse q (hSub q hq)

theorem checkPlaceWrite_ok {Γ : StaticEnv} {p : Place}
    (h : checkPlaceWrite Γ p = .ok ()) :
    p.regTag ∈ Γ.liveRegs ∧ p.isMut = true ∧
    hasOverlap Γ.locked p = false ∧ hasOverlap Γ.frozen p = false := by
  unfold checkPlaceWrite at h
  cases hScope : placeInScope Γ p
  · simp [hScope] at h
  · cases hMut : p.isMut
    · simp [hScope, hMut] at h
    · simp only [hScope, hMut, Bool.not_true, Bool.false_eq_true, ↓reduceIte] at h
      have hMem : p.regTag ∈ Γ.liveRegs := by
        simpa [placeInScope, decide_eq_true_eq] using hScope
      unfold placeBorrowState at h
      cases hL : hasOverlap Γ.locked p
      · cases hF : hasOverlap Γ.frozen p
        · exact ⟨hMem, rfl, rfl, rfl⟩
        · simp [hL, hF, BorrowTable.post] at h
      · simp [hL, BorrowTable.post] at h

theorem checkPlaceRead_ok {Γ : StaticEnv} {p : Place}
    (h : checkPlaceRead Γ p = .ok ()) :
    p.regTag ∈ Γ.liveRegs ∧ hasOverlap Γ.locked p = false := by
  unfold checkPlaceRead at h
  cases hScope : placeInScope Γ p
  · simp [hScope] at h
  · simp only [hScope, Bool.not_true, Bool.false_eq_true, ↓reduceIte] at h
    have hMem : p.regTag ∈ Γ.liveRegs := by
      simpa [placeInScope, decide_eq_true_eq] using hScope
    unfold placeBorrowState at h
    cases hL : hasOverlap Γ.locked p
    · exact ⟨hMem, rfl⟩
    · simp [hL, BorrowTable.post] at h

theorem checkRegionFits_ok {src dst : RegTag}
    (hSrcPos : 1 ≤ src.1 ∧ 1 ≤ src.2) (hDstPos : 1 ≤ dst.1 ∧ 1 ≤ dst.2)
    (hOk : checkRegionFits src dst = .ok ()) :
    src.1 ≤ dst.1 ∧ src.2 = dst.2 := by
  unfold checkRegionFits at hOk
  have hs1 : src.1 ≠ 0 := by omega
  have hs2 : src.2 ≠ 0 := by omega
  have hd2 : dst.2 ≠ 0 := by omega
  have hOrFalse : (decide (src.2 = 0) || decide (dst.2 = 0)) = false := by simp [hs2, hd2]
  simp only [hs1, ↓reduceIte, hOrFalse, Bool.false_eq_true] at hOk
  by_cases hGt : src.1 > dst.1
  · simp only [hGt, ↓reduceIte] at hOk
    by_cases hEq : src.2 = dst.2
    · simp [hEq, RegionTable.post] at hOk
    · simp [hEq, RegionTable.post] at hOk
  · simp only [hGt, ↓reduceIte] at hOk
    by_cases hEq : src.2 = dst.2
    · exact ⟨by omega, hEq⟩
    · simp [hEq, RegionTable.post] at hOk

theorem stepResource_ok {Γ : StaticEnv} {ev : ResourceTable.ResourceEvent}
    {next : ResourceTable.ResourceState}
    (h : stepResource Γ ev = .ok next) :
    (ResourceTable.post Γ.resState ev).2 = .allowed ∧
    (ResourceTable.post Γ.resState ev).1 = next := by
  unfold stepResource at h
  dsimp at h
  split at h
  · cases h; exact ⟨‹_›, rfl⟩
  · cases h

theorem lookupView_pushView_self (p : Place) (g : Nat) (vss : List (List (Place × Nat))) :
    lookupView p (pushView (p, g) vss) = some g := by
  cases vss with
  | nil => simp [pushView, lookupView]
  | cons vs rest => simp [pushView, lookupView]

theorem lookupView_pushView_ne {p q : Place} {g : Nat} (hne : q ≠ p)
    (vss : List (List (Place × Nat))) :
    lookupView q (pushView (p, g) vss) = lookupView q vss := by
  cases vss with
  | nil =>
    have hbeq : (p == q) = false := beq_false_of_ne (Ne.symm hne)
    simp [pushView, lookupView, hbeq]
  | cons vs rest =>
    have hbeq : (p == q) = false := beq_false_of_ne (Ne.symm hne)
    simp [pushView, lookupView, hbeq]

theorem bumpGenOverlap_disjoint {gen : Place → Nat} {p q : Place}
    (hDisj : p.overlaps q = false) :
    bumpGenOverlap gen p q = gen q := by
  simp [bumpGenOverlap, hDisj]

theorem bumpGenOverlap_pres {Γ : StaticEnv} {gen : Place → Nat} {p : Place}
    (hMut : p.isMut = true) (hNotF : hasOverlap Γ.frozen p = false) :
    ∀ q, (q ∈ Γ.frozen ∨ q.isMut = false) → bumpGenOverlap gen p q = gen q := by
  intro q hq
  apply bumpGenOverlap_disjoint
  rcases hq with hF | hIm
  · rw [Place.overlaps_symm]
    exact (hasOverlap_eq_false_iff.mp hNotF) q hF
  · cases p <;> cases q <;> simp [Place.isMut, Place.overlaps] at hMut hIm ⊢

theorem survivingSlotsSafe_paramRegs {Γ : StaticEnv} {σ : RuntimeState}
    (hRegs : RegionsInv Γ σ) :
    survivingSlotsSafe σ.paramRegs σ.stored = true := by
  rcases hRegs with ⟨_, _, hLiveEq, _, ⟨_, hParams⟩, _, hBounds, hStored⟩
  simp only [survivingSlotsSafe, List.all_eq_true]
  intro e he
  rcases e with ⟨src, dst⟩
  rcases hStored src dst he with ⟨hSrcLive, _, hRootEq, hDepthLe⟩
  rw [hLiveEq] at hSrcLive
  have hSrcB := hBounds src hSrcLive
  by_cases hDstMem : dst ∈ σ.paramRegs
  · simp only [hDstMem, decide_true, ↓reduceIte, decide_eq_true_eq]
    have hDstP := hParams dst hDstMem
    rcases src with ⟨sd, sr⟩
    rcases dst with ⟨dd, dr⟩
    simp only at hSrcB hDstP hRootEq hDepthLe
    have hEq : (sd, sr) = (dd, dr) := by
      have : sd = dd := by omega
      subst this; subst hRootEq; rfl
    rw [hEq]
    exact hDstMem
  · simp [hDstMem]

theorem exitFunctionNormal_safe {Γ : StaticEnv} {σ : RuntimeState} {val : RegTag}
    (hRel : Rel Γ σ)
    (hVal : val = σ.retReg)
    (hExit : (ResourceTable.post Γ.resState .normalExit).2 = .allowed) :
    ∃ σ', exitFunctionNormal val σ = .returned σ' := by
  have hHandled := ResourceTable.normal_exit_requires_handled Γ.resState hExit
  have hSlots := survivingSlotsSafe_paramRegs hRel.regsOk
  have hRes := hRel.resOk.2.2.2.2.2
  subst hVal
  rcases hHandled with h | h | h
  · rw [h] at hRes; rcases hRes with ⟨hAlive, hDef, _⟩
    simp only [exitFunctionNormal, ne_eq, not_true_eq_false, ↓reduceIte, hSlots, Bool.not_true,
      Bool.false_eq_true, hDef, runCloses, hAlive]
    exact ⟨_, rfl⟩
  · rw [h] at hRes; rcases hRes with ⟨hAlive, hDef, _⟩
    simp only [exitFunctionNormal, ne_eq, not_true_eq_false, ↓reduceIte, hSlots, Bool.not_true,
      Bool.false_eq_true, hDef, runCloses, hAlive]
    exact ⟨_, rfl⟩
  · rw [h] at hRes; rcases hRes with ⟨hAlive, hDef, _⟩
    simp only [exitFunctionNormal, ne_eq, not_true_eq_false, ↓reduceIte, hSlots, Bool.not_true,
      Bool.false_eq_true, hDef, runCloses, hAlive]
    exact ⟨_, rfl⟩

theorem exitFunctionError_safe {Γ : StaticEnv} {σ : RuntimeState}
    (hRel : Rel Γ σ)
    (hExit : (ResourceTable.post Γ.resState .tryErrorExit).2 = .allowed) :
    ∃ σ', exitFunctionError σ = .errored σ' := by
  have hHandled := ResourceTable.error_exit_requires_handled Γ.resState hExit
  have hSlots := survivingSlotsSafe_paramRegs hRel.regsOk
  have hRes := hRel.resOk.2.2.2.2.2
  rcases hHandled with h | h | h | h
  · rw [h] at hRes; rcases hRes with ⟨hAlive, hDef, _⟩
    simp only [exitFunctionError, hSlots, Bool.not_true, Bool.false_eq_true, ↓reduceIte,
      hDef, runCloses, hAlive]
    exact ⟨_, rfl⟩
  · rw [h] at hRes; rcases hRes with ⟨hAlive, hDef, hErr⟩
    simp only [exitFunctionError, hSlots, Bool.not_true, Bool.false_eq_true, ↓reduceIte,
      hDef, hErr, runCloses, hAlive]
    exact ⟨_, rfl⟩
  · rw [h] at hRes; rcases hRes with ⟨hAlive, hDef, _⟩
    simp only [exitFunctionError, hSlots, Bool.not_true, Bool.false_eq_true, ↓reduceIte,
      hDef, runCloses, hAlive]
    exact ⟨_, rfl⟩
  · rw [h] at hRes; rcases hRes with ⟨hAlive, hDef, _⟩
    simp only [exitFunctionError, hSlots, Bool.not_true, Bool.false_eq_true, ↓reduceIte,
      hDef, runCloses, hAlive]
    exact ⟨_, rfl⟩

theorem pushFrame_resInv {Γ : StaticEnv} {σ : RuntimeState}
    (hRes : ResInv Γ σ) :
    ResInv { Γ with scopeHasDefer := false, scopeHasErrDefer := false }
      { σ with frames := { defers := 0, errDefers := 0 } :: σ.frames } := by
  rcases hRes with ⟨_, _, _, _, _, hMatch⟩
  refine ⟨by simp, by simp, by simp [topDefers], by simp, by simp [topErrDefers], ?_⟩
  cases hState : Γ.resState <;> simp [hState, sumDefers, sumErrDefers] at hMatch ⊢ <;> exact hMatch

theorem pushFrame_rel_sameRegs {Γ : StaticEnv} {σ : RuntimeState}
    (hRel : Rel Γ σ) (extraLocked : List Place) :
    Rel { Γ with
      locked := extraLocked ++ Γ.locked
      scopeHasDefer := false
      scopeHasErrDefer := false
      diverged := false }
    { σ with
      views := [] :: σ.views
      locked := extraLocked ++ σ.locked
      frames := { defers := 0, errDefers := 0 } :: σ.frames } := by
  rcases hRel.regsOk with ⟨hD, hNR, hLR, hRR, h11, h12, hB, hSt⟩
  refine ⟨⟨hD, hNR, hLR, hRR, h11, h12, hB, hSt⟩, ?_, ?_, ?_, rfl⟩
  · intro p hp
    simp only [List.mem_append] at hp ⊢
    exact hp.elim Or.inl (fun h => Or.inr (hRel.lockedSub p h))
  · intro p hp
    rcases hRel.viewsOk p hp with ⟨h1, h2, h3⟩
    exact ⟨h1, by simp [lookupView, h2], h3⟩
  · simpa [hRel.notDiverged] using pushFrame_resInv hRel.resOk

theorem pushRegion_rel {Γ : StaticEnv} {σ : RuntimeState}
    (hRel : Rel Γ σ) (newRoot extraNextRoot : Nat)
    (hRootBounds : 1 ≤ newRoot ∧ newRoot < Γ.nextRoot + extraNextRoot) :
    let newReg : RegTag := (Γ.curDepth + 1, newRoot)
    Rel { Γ with
      curDepth := Γ.curDepth + 1
      nextRoot := Γ.nextRoot + extraNextRoot
      liveRegs := newReg :: Γ.liveRegs
      scopeHasDefer := false
      scopeHasErrDefer := false
      diverged := false }
    { σ with
      curDepth := σ.curDepth + 1
      nextRoot := σ.nextRoot + extraNextRoot
      liveRegs := (σ.curDepth + 1, newRoot) :: σ.liveRegs
      views := [] :: σ.views
      frames := { defers := 0, errDefers := 0 } :: σ.frames } := by
  rcases hRel.regsOk with ⟨hD, hNR, hLR, hRR, ⟨hNRPos, hParams⟩, hRetInfo, hB, hSt⟩
  dsimp only
  refine ⟨?_, hRel.lockedSub, ?_, ?_, rfl⟩
  · refine ⟨by simp [hD], by simp [hNR], by simp [hD, hLR], hRR,
      ⟨by dsimp; omega, fun reg hr => let ⟨a, b, c⟩ := hParams reg hr; ⟨a, b, List.mem_cons_of_mem _ c⟩⟩,
      hRetInfo.elim Or.inl (fun ⟨a, b, c⟩ => Or.inr ⟨a, b, List.mem_cons_of_mem _ c⟩), ?_, ?_⟩
    · intro reg hreg
      simp only [List.mem_cons] at hreg
      rcases hreg with rfl | hOld
      · dsimp; exact ⟨by omega, by omega, hRootBounds.1, hRootBounds.2⟩
      · rcases hB reg hOld with ⟨a, b, c, d⟩
        dsimp; exact ⟨a, by omega, c, by omega⟩
    · intro src dst hsd
      rcases hSt src dst hsd with ⟨h1, h2, h3, h4⟩
      exact ⟨List.mem_cons_of_mem _ h1, List.mem_cons_of_mem _ h2, h3, h4⟩
  · intro p hp
    rcases hRel.viewsOk p hp with ⟨h1, h2, h3⟩
    exact ⟨List.mem_cons_of_mem _ h1, by simp [lookupView, h2], h3⟩
  · simpa [hRel.notDiverged] using pushFrame_resInv hRel.resOk

/-- Crucial multi-root region exit lemma: when exiting a scope (whether same
region, child region `(d+1, parentRoot)`, or fresh sibling region `(d+1, nextRoot)`),
every slot whose destination lives in `ΓOuter.liveRegs` is guaranteed to hold a
source that also lives in `ΓOuter.liveRegs`. -/
theorem exitRegion_slots_safe
    {ΓOuter ΓInnerOut : StaticEnv} {σOuter σInnerOut : RuntimeState}
    (hOuterRegs : RegionsInv ΓOuter σOuter)
    (hInnerRegs : RegionsInv ΓInnerOut σInnerOut)
    (hNewFresh : ∀ reg, reg ∈ ΓInnerOut.liveRegs → reg ∉ ΓOuter.liveRegs → reg.1 > ΓOuter.curDepth) :
    survivingSlotsSafe σOuter.liveRegs σInnerOut.stored = true ∧
    (∀ src dst, (src, dst) ∈ pruneDeadSlots σOuter.liveRegs σInnerOut.stored →
      src ∈ σOuter.liveRegs ∧ dst ∈ σOuter.liveRegs ∧ src.2 = dst.2 ∧ src.1 ≤ dst.1) := by
  rcases hOuterRegs with ⟨_, _, hOLive, _, _, _, hOBounds, _⟩
  rcases hInnerRegs with ⟨_, _, hILive, _, _, _, _, hIStored⟩
  have hStep : ∀ src dst, (src, dst) ∈ σInnerOut.stored → dst ∈ σOuter.liveRegs →
      src ∈ σOuter.liveRegs ∧ src.2 = dst.2 ∧ src.1 ≤ dst.1 := by
    intro src dst hMem hDstOut
    rcases hIStored src dst hMem with ⟨hSrcIn, _, hRootEq, hDepthLe⟩
    rw [hILive] at hSrcIn
    rw [hOLive] at hDstOut
    have hDstB := hOBounds dst hDstOut
    have hSrcOut : src ∈ ΓOuter.liveRegs := by
      by_cases hm : src ∈ ΓOuter.liveRegs
      · exact hm
      · have hGt := hNewFresh src hSrcIn hm
        omega
    exact ⟨by rw [hOLive]; exact hSrcOut, hRootEq, hDepthLe⟩
  refine ⟨?_, ?_⟩
  · simp only [survivingSlotsSafe, List.all_eq_true]
    intro e he
    rcases e with ⟨src, dst⟩
    by_cases hDst : dst ∈ σOuter.liveRegs
    · simp only [hDst, decide_true, ↓reduceIte, decide_eq_true_eq]
      exact (hStep src dst he hDst).1
    · simp [hDst]
  · intro src dst hMem
    simp only [pruneDeadSlots, List.mem_filter, decide_eq_true_eq] at hMem
    rcases hStep src dst hMem.1 hMem.2 with ⟨h1, h2, h3⟩
    exact ⟨h1, hMem.2, h2, h3⟩

theorem exitScope_safe
    {ΓOuter ΓInnerOut ΓFinal : StaticEnv} {σOuter σInnerOut : RuntimeState}
    (hOuterRel : Rel ΓOuter σOuter)
    (hInnerRel : Rel ΓInnerOut σInnerOut)
    (hExitStatic : exitScopeStatic ΓOuter ΓInnerOut = .ok ΓFinal)
    (hNewFresh : ∀ reg, reg ∈ ΓInnerOut.liveRegs → reg ∉ ΓOuter.liveRegs → reg.1 > ΓOuter.curDepth)
    (hViewsTail : σInnerOut.views.tail = σOuter.views)
    (hFramesTail : σInnerOut.frames.tail = σOuter.frames)
    (hGenPres : ∀ p, (p ∈ ΓOuter.frozen ∨ p.isMut = false) → σInnerOut.placeGen p = σOuter.placeGen p) :
    SafeOutcome ΓOuter ΓFinal σOuter
      (exitFrameRuntime σInnerOut σOuter.curDepth σOuter.nextRoot σOuter.liveRegs σOuter.paramRegs σOuter.retReg σOuter.locked) := by
  have hInnerDiv : ΓInnerOut.diverged = false := hInnerRel.notDiverged
  cases hFrames : σInnerOut.frames with
  | nil => exact absurd hFrames hInnerRel.resOk.1
  | cons top rest =>
    have hRestEq : rest = σOuter.frames := by simpa [hFrames] using hFramesTail
    rcases exitRegion_slots_safe hOuterRel.regsOk hInnerRel.regsOk hNewFresh with ⟨hSlotsOk, hPrunedOk⟩
    have hTopD := hInnerRel.resOk.2.1
    have hTopD0 := hInnerRel.resOk.2.2.1
    have hTopE := hInnerRel.resOk.2.2.2.1
    have hTopE0 := hInnerRel.resOk.2.2.2.2.1
    have hInnerMatch := hInnerRel.resOk.2.2.2.2.2
    have hOuterRes := hOuterRel.resOk
    rcases hOuterRel.regsOk with ⟨hOD, hONR, hOLR, hORR, hO11, hO12, hOB, _⟩
    have mkViews : ∀ (st : RuntimeState),
        st.liveRegs = σOuter.liveRegs →
        st.views = σOuter.views →
        st.placeGen = σInnerOut.placeGen →
        ViewsInv ΓOuter st := by
      intro st hl hv hg p hp
      rcases hOuterRel.viewsOk p hp with ⟨hp1, hp2, hp3⟩
      have hGenEq : σInnerOut.placeGen p = σOuter.placeGen p := by
        cases hMut : p.isMut
        · exact hGenPres p (Or.inr hMut)
        · exact hGenPres p (Or.inl (hp3 hMut))
      exact ⟨by rw [hl]; exact hp1, by rw [hv, hg, hGenEq]; exact hp2, hp3⟩
    unfold exitScopeStatic at hExitStatic
    simp only [hInnerDiv, Bool.false_eq_true, ↓reduceIte] at hExitStatic
    cases hSD : ΓInnerOut.scopeHasDefer
    · have htd0 : top.defers = 0 := by simpa [hFrames, topDefers] using hTopD0 hSD
      simp only [hSD, Bool.false_eq_true, ↓reduceIte] at hExitStatic
      cases hSE : ΓInnerOut.scopeHasErrDefer
      · have hte0 : top.errDefers = 0 := by simpa [hFrames, topErrDefers] using hTopE0 hSE
        simp only [hSE, Bool.false_eq_true, ↓reduceIte, Except.ok.injEq] at hExitStatic
        subst hExitStatic
        simp only [exitFrameRuntime, hFrames, hSlotsOk, Bool.not_true, Bool.false_eq_true,
          ↓reduceIte, htd0, runCloses, hRestEq, SafeOutcome]
        refine ⟨trivial, ?_, fun _ h => h, hGenPres, by simp [hViewsTail], by simp⟩
        refine ⟨⟨hOD, hONR, hOLR, hORR, hO11, hO12, hOB, hPrunedOk⟩, hOuterRel.lockedSub,
          mkViews _ rfl hViewsTail rfl, ?_, rfl⟩
        refine ⟨hOuterRes.1, hOuterRes.2.1, hOuterRes.2.2.1, hOuterRes.2.2.2.1, hOuterRes.2.2.2.2.1, ?_⟩
        cases hSt : ΓInnerOut.resState <;>
          simp [hSt, hFrames, hRestEq, sumDefers, sumErrDefers, htd0, hte0] at hInnerMatch ⊢ <;>
          exact hInnerMatch
      · have hte1 : top.errDefers = 1 := by simpa [hFrames, topErrDefers] using hTopE hSE
        simp only [hSE, ↓reduceIte] at hExitStatic
        cases hSt : ΓInnerOut.resState
        · simp [hSt] at hExitStatic
        · simp [hSt] at hExitStatic
        · simp only [hSt, Except.ok.injEq] at hExitStatic
          subst hExitStatic
          simp only [hSt, hFrames, hRestEq, sumDefers, sumErrDefers, htd0, hte1] at hInnerMatch
          have hRestD : sumDefers σOuter.frames = 0 := by omega
          have hRestE : sumErrDefers σOuter.frames = 0 := by omega
          simp only [exitFrameRuntime, hFrames, hSlotsOk, Bool.not_true, Bool.false_eq_true,
            ↓reduceIte, htd0, runCloses, hRestEq, SafeOutcome]
          refine ⟨trivial, ?_, fun _ h => h, hGenPres, by simp [hViewsTail], by simp⟩
          refine ⟨⟨hOD, hONR, hOLR, hORR, hO11, hO12, hOB, hPrunedOk⟩, hOuterRel.lockedSub,
            mkViews _ rfl hViewsTail rfl, ?_, rfl⟩
          refine ⟨hOuterRes.1, hOuterRes.2.1, hOuterRes.2.2.1, hOuterRes.2.2.2.1, hOuterRes.2.2.2.2.1, ?_⟩
          exact ⟨hInnerMatch.1, hRestD, hRestE⟩
        · simp [hSt] at hExitStatic
        · simp only [hSt, Except.ok.injEq] at hExitStatic
          subst hExitStatic
          simp only [hSt, hFrames, hRestEq, sumDefers, sumErrDefers, htd0, hte1] at hInnerMatch
          have hRestD : sumDefers σOuter.frames = 0 := by omega
          have hRestE : sumErrDefers σOuter.frames = 0 := by omega
          simp only [exitFrameRuntime, hFrames, hSlotsOk, Bool.not_true, Bool.false_eq_true,
            ↓reduceIte, htd0, runCloses, hRestEq, SafeOutcome]
          refine ⟨trivial, ?_, fun _ h => h, hGenPres, by simp [hViewsTail], by simp⟩
          refine ⟨⟨hOD, hONR, hOLR, hORR, hO11, hO12, hOB, hPrunedOk⟩, hOuterRel.lockedSub,
            mkViews _ rfl hViewsTail rfl, ?_, rfl⟩
          refine ⟨hOuterRes.1, hOuterRes.2.1, hOuterRes.2.2.1, hOuterRes.2.2.2.1, hOuterRes.2.2.2.2.1, ?_⟩
          exact ⟨hInnerMatch.1, hRestD, hRestE⟩
        · simp [hSt] at hExitStatic
    · have htd1 : top.defers = 1 := by simpa [hFrames, topDefers] using hTopD hSD
      simp only [hSD, ↓reduceIte] at hExitStatic
      cases hSt : ΓInnerOut.resState
      · simp [hSt, ResourceTable.post] at hExitStatic
      · simp only [hSt, ResourceTable.post, Except.ok.injEq] at hExitStatic
        subst hExitStatic
        simp only [hSt, hFrames, hRestEq, sumDefers, sumErrDefers, htd1] at hInnerMatch
        have hRestD : sumDefers σOuter.frames = 0 := by omega
        have hRestE : sumErrDefers σOuter.frames = 0 := by omega
        simp only [exitFrameRuntime, hFrames, hSlotsOk, Bool.not_true, Bool.false_eq_true,
          ↓reduceIte, htd1, runCloses, hInnerMatch.1, hRestEq, SafeOutcome]
        refine ⟨trivial, ?_, fun _ h => h, hGenPres, by simp [hViewsTail], by simp⟩
        refine ⟨⟨hOD, hONR, hOLR, hORR, hO11, hO12, hOB, hPrunedOk⟩, hOuterRel.lockedSub,
          mkViews _ rfl hViewsTail rfl, ?_, rfl⟩
        refine ⟨hOuterRes.1, hOuterRes.2.1, hOuterRes.2.2.1, hOuterRes.2.2.2.1, hOuterRes.2.2.2.2.1, ?_⟩
        exact ⟨rfl, hRestD, hRestE⟩
      · simp [hSt, ResourceTable.post] at hExitStatic
      · simp [hSt, ResourceTable.post] at hExitStatic
      · simp [hSt, ResourceTable.post] at hExitStatic
      · simp [hSt, ResourceTable.post] at hExitStatic

theorem exitScope_preserves_shape {outer inner out : StaticEnv}
    (h : exitScopeStatic outer inner = .ok out) (hDiv : out.diverged = false) :
    out.curDepth = outer.curDepth ∧
    out.nextRoot = outer.nextRoot ∧
    out.liveRegs = outer.liveRegs ∧
    out.retReg = outer.retReg ∧
    out.frozen = outer.frozen ∧
    out.locked = outer.locked ∧
    out.views = outer.views ∧
    out.scopeHasDefer = outer.scopeHasDefer ∧
    out.scopeHasErrDefer = outer.scopeHasErrDefer := by
  unfold exitScopeStatic at h
  split at h
  · cases h; simp at hDiv
  · split at h
    · cases hPost : ResourceTable.post inner.resState .replayDefer with
      | mk nxt o =>
        cases o <;> simp [hPost] at h
        subst h; exact ⟨rfl, rfl, rfl, rfl, rfl, rfl, rfl, rfl, rfl⟩
    · split at h
      · cases hSt : inner.resState <;> simp [hSt] at h
        · subst h; exact ⟨rfl, rfl, rfl, rfl, rfl, rfl, rfl, rfl, rfl⟩
        · subst h; exact ⟨rfl, rfl, rfl, rfl, rfl, rfl, rfl, rfl, rfl⟩
      · cases h; exact ⟨rfl, rfl, rfl, rfl, rfl, rfl, rfl, rfl, rfl⟩

/-- Static checking never changes the active region list at the same lexical level. -/
theorem check_preserves_regs (s : Stmt) :
    ∀ {Γ Γ' : StaticEnv}, check Γ s = .ok Γ' →
      Γ'.curDepth = Γ.curDepth ∧ Γ'.nextRoot = Γ.nextRoot ∧
      Γ'.liveRegs = Γ.liveRegs ∧ Γ'.retReg = Γ.retReg := by
  induction s with
  | skip =>
    intro Γ Γ' h; unfold check at h; split at h
    · cases h; exact ⟨rfl, rfl, rfl, rfl⟩
    · cases h; exact ⟨rfl, rfl, rfl, rfl⟩
  | seq s1 s2 ih1 ih2 =>
    intro Γ Γ' h; unfold check at h; split at h
    · cases h; exact ⟨rfl, rfl, rfl, rfl⟩
    · dsimp at h
      cases h1 : check Γ s1 with
      | error e => simp [h1] at h
      | ok Γ1 =>
        simp only [h1] at h
        rcases ih1 h1 with ⟨a1, b1, c1, d1⟩
        rcases ih2 h with ⟨a2, b2, c2, d2⟩
        exact ⟨by rw [a2, a1], by rw [b2, b1], by rw [c2, c1], by rw [d2, d1]⟩
  | block body _ =>
    intro Γ Γ' h; unfold check at h; split at h
    · cases h; exact ⟨rfl, rfl, rfl, rfl⟩
    · dsimp at h
      cases h1 : check { Γ with scopeHasDefer := false, scopeHasErrDefer := false } body with
      | error e => simp [h1] at h
      | ok Γ1 =>
        simp only [h1] at h
        unfold exitScopeStatic at h
        split at h
        · cases h; exact ⟨rfl, rfl, rfl, rfl⟩
        · split at h
          · cases hP : ResourceTable.post Γ1.resState .replayDefer with
            | mk nxt o => cases o <;> simp [hP] at h; subst h; exact ⟨rfl, rfl, rfl, rfl⟩
          · split at h
            · cases hSt : Γ1.resState <;> simp [hSt] at h <;> subst h <;> exact ⟨rfl, rfl, rfl, rfl⟩
            · cases h; exact ⟨rfl, rfl, rfl, rfl⟩
  | regionChild parentRoot body _ =>
    intro Γ Γ' h; unfold check at h; split at h
    · cases h; exact ⟨rfl, rfl, rfl, rfl⟩
    · dsimp at h; split at h
      · cases h
      · cases h1 : check { Γ with
            curDepth := Γ.curDepth + 1
            liveRegs := (Γ.curDepth + 1, parentRoot) :: Γ.liveRegs
            scopeHasDefer := false
            scopeHasErrDefer := false } body with
        | error e => simp [h1] at h
        | ok Γ1 =>
          simp only [h1] at h
          unfold exitScopeStatic at h
          split at h
          · cases h; exact ⟨rfl, rfl, rfl, rfl⟩
          · split at h
            · cases hP : ResourceTable.post Γ1.resState .replayDefer with
              | mk nxt o => cases o <;> simp [hP] at h; subst h; exact ⟨rfl, rfl, rfl, rfl⟩
            · split at h
              · cases hSt : Γ1.resState <;> simp [hSt] at h <;> subst h <;> exact ⟨rfl, rfl, rfl, rfl⟩
              · cases h; exact ⟨rfl, rfl, rfl, rfl⟩
  | regionFresh body _ =>
    intro Γ Γ' h; unfold check at h; split at h
    · cases h; exact ⟨rfl, rfl, rfl, rfl⟩
    · dsimp at h
      cases h1 : check { Γ with
          curDepth := Γ.curDepth + 1
          nextRoot := Γ.nextRoot + 1
          liveRegs := (Γ.curDepth + 1, Γ.nextRoot) :: Γ.liveRegs
          scopeHasDefer := false
          scopeHasErrDefer := false } body with
      | error e => simp [h1] at h
      | ok Γ1 =>
        simp only [h1] at h
        unfold exitScopeStatic at h
        split at h
        · cases h; exact ⟨rfl, rfl, rfl, rfl⟩
        · split at h
          · cases hP : ResourceTable.post Γ1.resState .replayDefer with
            | mk nxt o => cases o <;> simp [hP] at h; subst h; exact ⟨rfl, rfl, rfl, rfl⟩
          · split at h
            · cases hSt : Γ1.resState <;> simp [hSt] at h <;> subst h <;> exact ⟨rfl, rfl, rfl, rfl⟩
            · cases h; exact ⟨rfl, rfl, rfl, rfl⟩
  | withMut p body _ =>
    intro Γ Γ' h; unfold check at h; split at h
    · cases h; exact ⟨rfl, rfl, rfl, rfl⟩
    · dsimp at h
      cases hW : checkPlaceWrite Γ p with
      | error e => simp [hW] at h
      | ok u =>
        cases u; simp only [hW] at h
        cases h1 : check { Γ with locked := p :: Γ.locked, scopeHasDefer := false, scopeHasErrDefer := false } body with
        | error e => simp [h1] at h
        | ok Γ1 =>
          simp only [h1] at h
          unfold exitScopeStatic at h
          split at h
          · cases h; exact ⟨rfl, rfl, rfl, rfl⟩
          · split at h
            · cases hP : ResourceTable.post Γ1.resState .replayDefer with
              | mk nxt o => cases o <;> simp [hP] at h; subst h; exact ⟨rfl, rfl, rfl, rfl⟩
            · split at h
              · cases hSt : Γ1.resState <;> simp [hSt] at h <;> subst h <;> exact ⟨rfl, rfl, rfl, rfl⟩
              · cases h; exact ⟨rfl, rfl, rfl, rfl⟩
  | takeView p =>
    intro Γ Γ' h; unfold check at h; split at h
    · cases h; exact ⟨rfl, rfl, rfl, rfl⟩
    · dsimp at h; cases hR : checkPlaceRead Γ p <;> simp [hR] at h; subst h; exact ⟨rfl, rfl, rfl, rfl⟩
  | readView p =>
    intro Γ Γ' h; unfold check at h; split at h
    · cases h; exact ⟨rfl, rfl, rfl, rfl⟩
    · dsimp at h
      split at h
      · cases h
      · split at h
        · cases h
        · cases h; exact ⟨rfl, rfl, rfl, rfl⟩
  | mutate p =>
    intro Γ Γ' h; unfold check at h; split at h
    · cases h; exact ⟨rfl, rfl, rfl, rfl⟩
    · dsimp at h; cases hW : checkPlaceWrite Γ p <;> simp [hW] at h; subst h; exact ⟨rfl, rfl, rfl, rfl⟩
  | callExcl p1 p2 =>
    intro Γ Γ' h; unfold check at h; split at h
    · cases h; exact ⟨rfl, rfl, rfl, rfl⟩
    · dsimp at h
      cases hW1 : checkPlaceWrite Γ p1 <;> simp [hW1] at h
      cases hW2 : checkPlaceWrite Γ p2 <;> simp [hW2] at h
      split at h
      · cases h
      · cases h; exact ⟨rfl, rfl, rfl, rfl⟩
  | callReadMut p1 p2 =>
    intro Γ Γ' h; unfold check at h; split at h
    · cases h; exact ⟨rfl, rfl, rfl, rfl⟩
    · dsimp at h
      cases hR1 : checkPlaceRead Γ p1 <;> simp [hR1] at h
      cases hW2 : checkPlaceWrite Γ p2 <;> simp [hW2] at h
      split at h
      · cases h
      · cases h; exact ⟨rfl, rfl, rfl, rfl⟩
  | storeReg src dst =>
    intro Γ Γ' h; unfold check at h; split at h
    · cases h; exact ⟨rfl, rfl, rfl, rfl⟩
    · dsimp at h; split at h; · cases h
      · cases hF : checkRegionFits src dst <;> simp [hF] at h; subst h; exact ⟨rfl, rfl, rfl, rfl⟩
  | callFn sig body regArgs varArgs moveArgs retDst _ =>
    intro Γ Γ' h; unfold check at h; split at h
    · cases h; exact ⟨rfl, rfl, rfl, rfl⟩
    · dsimp at h; split at h; · cases h
      · cases hTP : callTransferPairs sig regArgs varArgs moveArgs retDst with
        | none => simp [hTP] at h
        | some pairs =>
          simp only [hTP] at h
          cases hCT : checkTransferPairs pairs with
          | error _ => simp [hCT] at h
          | ok u =>
            cases u; simp only [hCT] at h
            cases hC : check (StaticEnv.initForSig sig) body with
            | error _ => simp [hC] at h
            | ok Γc =>
              simp only [hC] at h
              split at h
              · cases h; exact ⟨rfl, rfl, rfl, rfl⟩
              · cases hS : stepResource Γc .normalExit <;> simp [hS] at h
                subst h; exact ⟨rfl, rfl, rfl, rfl⟩
  | useRes =>
    intro Γ Γ' h; unfold check at h; split at h
    · cases h; exact ⟨rfl, rfl, rfl, rfl⟩
    · dsimp at h; cases hS : stepResource Γ .use <;> simp [hS] at h; subst h; exact ⟨rfl, rfl, rfl, rfl⟩
  | closeRes =>
    intro Γ Γ' h; unfold check at h; split at h
    · cases h; exact ⟨rfl, rfl, rfl, rfl⟩
    · dsimp at h; cases hS : stepResource Γ .consume <;> simp [hS] at h; subst h; exact ⟨rfl, rfl, rfl, rfl⟩
  | deferClose =>
    intro Γ Γ' h; unfold check at h; split at h
    · cases h; exact ⟨rfl, rfl, rfl, rfl⟩
    · dsimp at h; cases hS : stepResource Γ .registerDefer <;> simp [hS] at h; subst h; exact ⟨rfl, rfl, rfl, rfl⟩
  | errDeferClose =>
    intro Γ Γ' h; unfold check at h; split at h
    · cases h; exact ⟨rfl, rfl, rfl, rfl⟩
    · dsimp at h; cases hS : stepResource Γ .registerErrDefer <;> simp [hS] at h; subst h; exact ⟨rfl, rfl, rfl, rfl⟩
  | storeResInRegion =>
    intro Γ Γ' h; unfold check at h; split at h
    · cases h; exact ⟨rfl, rfl, rfl, rfl⟩
    · cases h
  | tryOp b =>
    intro Γ Γ' h; unfold check at h; split at h
    · cases h; exact ⟨rfl, rfl, rfl, rfl⟩
    · dsimp at h; cases hS : stepResource Γ .tryErrorExit <;> simp [hS] at h; subst h; exact ⟨rfl, rfl, rfl, rfl⟩
  | ifElse b t e _ _ =>
    intro Γ Γ' h; unfold check at h; split at h
    · cases h; exact ⟨rfl, rfl, rfl, rfl⟩
    · dsimp at h
      let bi := { Γ with scopeHasDefer := false, scopeHasErrDefer := false }
      cases hT0 : check bi t with
      | error _ => simp [bi, hT0] at h
      | ok Γt0 =>
        cases hT : exitScopeStatic Γ Γt0 with
        | error _ => simp [bi, hT0, hT] at h
        | ok Γt =>
          cases hE0 : check bi e with
          | error _ => simp [bi, hT0, hT, hE0] at h
          | ok Γe0 =>
            cases hE : exitScopeStatic Γ Γe0 with
            | error _ => simp [bi, hT0, hT, hE0, hE] at h
            | ok Γe =>
              simp only [bi, hT0, hT, hE0, hE] at h
              have hShapeOf : ∀ {x y : StaticEnv}, exitScopeStatic Γ x = .ok y →
                  y.curDepth = Γ.curDepth ∧ y.nextRoot = Γ.nextRoot ∧ y.liveRegs = Γ.liveRegs ∧ y.retReg = Γ.retReg := by
                intro x y hx
                unfold exitScopeStatic at hx
                split at hx
                · cases hx; exact ⟨rfl, rfl, rfl, rfl⟩
                · split at hx
                  · cases hP : ResourceTable.post x.resState .replayDefer with
                    | mk nxt o => cases o <;> simp [hP] at hx; subst hx; exact ⟨rfl, rfl, rfl, rfl⟩
                  · split at hx
                    · cases hSt : x.resState <;> simp [hSt] at hx <;> subst hx <;> exact ⟨rfl, rfl, rfl, rfl⟩
                    · cases hx; exact ⟨rfl, rfl, rfl, rfl⟩
              split at h
              · cases h; exact ⟨rfl, rfl, rfl, rfl⟩
              · split at h
                · cases h; exact hShapeOf hE
                · split at h
                  · cases h; exact hShapeOf hT
                  · split at h
                    · cases h; exact ⟨rfl, rfl, rfl, rfl⟩
                    · cases h
  | loop n body _ =>
    intro Γ Γ' h; unfold check at h; split at h
    · cases h; exact ⟨rfl, rfl, rfl, rfl⟩
    · dsimp at h
      let bi := { Γ with scopeHasDefer := false, scopeHasErrDefer := false }
      cases hB0 : check bi body with
      | error _ => simp [bi, hB0] at h
      | ok Γb0 =>
        cases hB : exitScopeStatic Γ Γb0 with
        | error _ => simp [bi, hB0, hB] at h
        | ok Γb =>
          simp only [bi, hB0, hB] at h
          split at h; · cases h
          · cases h; exact ⟨rfl, rfl, rfl, rfl⟩
  | ret val =>
    intro Γ Γ' h; unfold check at h; split at h
    · cases h; exact ⟨rfl, rfl, rfl, rfl⟩
    · dsimp at h; split at h; · cases h
      · cases hF : checkRegionFits val Γ.retReg <;> simp [hF] at h
        cases hS : stepResource Γ .normalExit <;> simp [hS] at h
        subst h; exact ⟨rfl, rfl, rfl, rfl⟩

/-! ### Interprocedural call lemmas -/

theorem checkAllLive_mem {live xs : List RegTag}
    (hAll : checkAllLive live xs = true) : ∀ t, t ∈ xs → t ∈ live := by
  induction xs with
  | nil => intro t ht; cases ht
  | cons x xs ih =>
    simp only [checkAllLive, Bool.and_eq_true, decide_eq_true_eq] at hAll
    intro t ht
    simp only [List.mem_cons] at ht
    rcases ht with rfl | hrest
    · exact hAll.1
    · exact ih hAll.2 t hrest

theorem collectVarPairs_mem {anchors : List RegTag} {zs : List (RegTag × Option Nat)}
    {ps : List (RegTag × RegTag)}
    (h : collectVarPairs anchors zs = some ps) :
    ∀ s d, (s, d) ∈ ps →
      (s ∈ anchors ∨ ∃ ob, (s, ob) ∈ zs) ∧ (d ∈ anchors ∨ ∃ ob, (d, ob) ∈ zs) := by
  induction zs generalizing ps with
  | nil =>
    simp [collectVarPairs] at h; subst h; intro s d hmem; cases hmem
  | cons hd tl ih =>
    rcases hd with ⟨v, ob⟩
    cases ob with
    | none =>
      simp only [collectVarPairs] at h
      intro s d hmem
      rcases ih h s d hmem with ⟨hs, hd'⟩
      exact ⟨hs.elim Or.inl (fun ⟨o, ho⟩ => Or.inr ⟨o, List.mem_cons_of_mem _ ho⟩),
             hd'.elim Or.inl (fun ⟨o, ho⟩ => Or.inr ⟨o, List.mem_cons_of_mem _ ho⟩)⟩
    | some k =>
      simp only [collectVarPairs] at h
      cases ha : anchors[k]? with
      | none => simp [ha] at h
      | some a =>
        cases hr : collectVarPairs anchors tl with
        | none => simp [ha, hr] at h
        | some rest =>
          simp only [ha, hr, Option.some.injEq] at h
          subst h
          have haMem : a ∈ anchors := List.mem_of_getElem? ha
          intro s d hmem
          simp only [List.mem_cons, Prod.mk.injEq] at hmem
          rcases hmem with ⟨rfl, rfl⟩ | ⟨rfl, rfl⟩ | htl
          · exact ⟨Or.inl haMem, Or.inr ⟨some k, List.mem_cons_self⟩⟩
          · exact ⟨Or.inr ⟨some k, List.mem_cons_self⟩, Or.inl haMem⟩
          · rcases ih hr s d htl with ⟨hs, hd'⟩
            exact ⟨hs.elim Or.inl (fun ⟨o, ho⟩ => Or.inr ⟨o, List.mem_cons_of_mem _ ho⟩),
                   hd'.elim Or.inl (fun ⟨o, ho⟩ => Or.inr ⟨o, List.mem_cons_of_mem _ ho⟩)⟩

theorem collectMovePairs_mem {anchors : List RegTag} {zs : List (RegTag × Option Nat)}
    {ps : List (RegTag × RegTag)}
    (h : collectMovePairs anchors zs = some ps) :
    ∀ s d, (s, d) ∈ ps → (∃ ob, (s, ob) ∈ zs) ∧ d ∈ anchors := by
  induction zs generalizing ps with
  | nil =>
    simp [collectMovePairs] at h; subst h; intro s d hmem; cases hmem
  | cons hd tl ih =>
    rcases hd with ⟨m, ob⟩
    cases ob with
    | none =>
      simp only [collectMovePairs] at h
      intro s d hmem
      rcases ih h s d hmem with ⟨⟨o, ho⟩, hd'⟩
      exact ⟨⟨o, List.mem_cons_of_mem _ ho⟩, hd'⟩
    | some k =>
      simp only [collectMovePairs] at h
      cases ha : anchors[k]? with
      | none => simp [ha] at h
      | some a =>
        cases hr : collectMovePairs anchors tl with
        | none => simp [ha, hr] at h
        | some rest =>
          simp only [ha, hr, Option.some.injEq] at h
          subst h
          have haMem : a ∈ anchors := List.mem_of_getElem? ha
          intro s d hmem
          simp only [List.mem_cons, Prod.mk.injEq] at hmem
          rcases hmem with ⟨rfl, rfl⟩ | htl
          · exact ⟨⟨some k, List.mem_cons_self⟩, haMem⟩
          · rcases ih hr s d htl with ⟨⟨o, ho⟩, hd'⟩
            exact ⟨⟨o, List.mem_cons_of_mem _ ho⟩, hd'⟩

theorem callTransferPairs_mem {sig : FnSig} {regArgs varArgs moveArgs : List RegTag}
    {retDst : Option RegTag} {pairs : List (RegTag × RegTag)}
    (h : callTransferPairs sig regArgs varArgs moveArgs retDst = some pairs) :
    ∀ s d, (s, d) ∈ pairs →
      s ∈ callAllArgs regArgs varArgs moveArgs retDst ∧
      d ∈ callAllArgs regArgs varArgs moveArgs retDst := by
  unfold callTransferPairs at h
  split at h
  · cases h
  · dsimp only at h
    cases hvp : collectVarPairs (callAnchors regArgs varArgs) (varArgs.zip sig.varBinds) with
    | none => simp [hvp] at h
    | some vp =>
      cases hmp : collectMovePairs (callAnchors regArgs varArgs) (moveArgs.zip sig.moveBinds) with
      | none => simp [hvp, hmp] at h
      | some mp =>
        have hAncSub : ∀ t, t ∈ callAnchors regArgs varArgs →
            t ∈ callAllArgs regArgs varArgs moveArgs retDst := by
          intro t ht
          simp only [callAllArgs, callAnchors, List.mem_append] at ht ⊢
          exact Or.inl (Or.inl ht)
        have hVarSub : ∀ t ob, (t, ob) ∈ varArgs.zip sig.varBinds →
            t ∈ callAllArgs regArgs varArgs moveArgs retDst := by
          intro t ob hmem
          have ht : t ∈ varArgs := (List.of_mem_zip hmem).1
          simp only [callAllArgs, List.mem_append]
          exact Or.inl (Or.inl (Or.inr ht))
        have hMoveSub : ∀ t ob, (t, ob) ∈ moveArgs.zip sig.moveBinds →
            t ∈ callAllArgs regArgs varArgs moveArgs retDst := by
          intro t ob hmem
          have ht : t ∈ moveArgs := (List.of_mem_zip hmem).1
          simp only [callAllArgs, List.mem_append]
          exact Or.inl (Or.inr ht)
        cases retDst with
        | none =>
          simp only [hvp, hmp, Option.some.injEq] at h
          subst h
          intro s d hmem
          simp only [List.append_nil, List.mem_append] at hmem
          rcases hmem with hInVp | hInMp
          · rcases collectVarPairs_mem hvp s d hInVp with ⟨hs, hd⟩
            exact ⟨hs.elim (hAncSub s) (fun ⟨o, ho⟩ => hVarSub s o ho),
                   hd.elim (hAncSub d) (fun ⟨o, ho⟩ => hVarSub d o ho)⟩
          · rcases collectMovePairs_mem hmp s d hInMp with ⟨⟨o, ho⟩, hd⟩
            exact ⟨hMoveSub s o ho, hAncSub d hd⟩
        | some d0 =>
          cases hrb : sig.retBind with
          | none => simp [hvp, hmp, hrb] at h
          | some k =>
            cases hra : regArgs[k]? with
            | none => simp [hvp, hmp, hrb, hra] at h
            | some a0 =>
              simp only [hvp, hmp, hrb, hra, Option.some.injEq] at h
              subst h
              have ha0Mem : a0 ∈ regArgs := List.mem_of_getElem? hra
              intro s d hmem
              simp only [List.mem_append, List.mem_singleton, Prod.mk.injEq] at hmem
              rcases hmem with (hInVp | hInMp) | ⟨rfl, rfl⟩
              · rcases collectVarPairs_mem hvp s d hInVp with ⟨hs, hd⟩
                exact ⟨hs.elim (hAncSub s) (fun ⟨o, ho⟩ => hVarSub s o ho),
                       hd.elim (hAncSub d) (fun ⟨o, ho⟩ => hVarSub d o ho)⟩
              · rcases collectMovePairs_mem hmp s d hInMp with ⟨⟨o, ho⟩, hd⟩
                exact ⟨hMoveSub s o ho, hAncSub d hd⟩
              · refine ⟨?_, ?_⟩
                · simp only [callAllArgs, List.mem_append]; exact Or.inl (Or.inl (Or.inl ha0Mem))
                · simp only [callAllArgs, List.mem_append, List.mem_singleton]; exact Or.inr trivial

theorem checkTransferPairs_ok {pairs : List (RegTag × RegTag)}
    (h : checkTransferPairs pairs = .ok ()) :
    ∀ s d, (s, d) ∈ pairs → checkRegionFits s d = .ok () := by
  induction pairs with
  | nil => intro s d hmem; cases hmem
  | cons hd tl ih =>
    rcases hd with ⟨s0, d0⟩
    simp only [checkTransferPairs] at h
    cases hFit : checkRegionFits s0 d0 with
    | error e => simp [hFit] at h
    | ok u =>
      cases u
      simp only [hFit] at h
      intro s d hmem
      simp only [List.mem_cons, Prod.mk.injEq] at hmem
      rcases hmem with ⟨rfl, rfl⟩ | htl
      · exact hFit
      · exact ih h s d htl

theorem transferPairsSafe_of_forall {live : List RegTag} {pairs : List (RegTag × RegTag)}
    (h : ∀ s d, (s, d) ∈ pairs → s ∈ live ∧ d ∈ live ∧ s.2 = d.2 ∧ s.1 ≤ d.1) :
    transferPairsSafe live pairs = true := by
  induction pairs with
  | nil => rfl
  | cons hd tl ih =>
    rcases hd with ⟨s0, d0⟩
    rcases h s0 d0 List.mem_cons_self with ⟨h1, h2, h3, h4⟩
    simp only [transferPairsSafe, Bool.and_eq_true, decide_eq_true_eq]
    exact ⟨⟨⟨⟨h1, h2⟩, h3⟩, h4⟩, ih (fun s d hm => h s d (List.mem_cons_of_mem _ hm))⟩

theorem initForSig_rel (sig : FnSig) :
    Rel (StaticEnv.initForSig sig) (RuntimeState.initForSig sig) := by
  refine ⟨?_, fun _ h => h, ?_, ?_, rfl⟩
  · refine ⟨rfl, rfl, rfl, rfl, ⟨by simp [StaticEnv.initForSig], ?_⟩, ?_, ?_, by simp [RuntimeState.initForSig]⟩
    · intro reg hreg
      simp only [RuntimeState.initForSig, paramRegsForSig, List.mem_map, List.mem_range] at hreg
      rcases hreg with ⟨i, hi, rfl⟩
      refine ⟨rfl, by omega, ?_⟩
      simp only [StaticEnv.initForSig, paramRegsForSig, List.mem_map, List.mem_range]
      exact ⟨i, hi, rfl⟩
    · unfold StaticEnv.initForSig retRegForSig
      cases hrb : sig.retBind with
      | none => exact Or.inl rfl
      | some k =>
        by_cases hk : k < sig.regArity
        · simp only [hk, ↓reduceIte]
          right
          refine ⟨trivial, by omega, ?_⟩
          simp only [paramRegsForSig, List.mem_map, List.mem_range]
          exact ⟨k, by omega, rfl⟩
        · simp only [hk, ↓reduceIte]
          exact Or.inl trivial
    · intro reg hreg
      simp only [StaticEnv.initForSig, paramRegsForSig, List.mem_map, List.mem_range] at hreg ⊢
      rcases hreg with ⟨i, hi, rfl⟩
      exact ⟨by omega, by omega, by omega, by omega⟩
  · intro p hp; simp [StaticEnv.initForSig] at hp
  · refine ⟨by simp [RuntimeState.initForSig], by simp [StaticEnv.initForSig],
      by simp [RuntimeState.initForSig, topDefers], by simp [StaticEnv.initForSig],
      by simp [RuntimeState.initForSig, topErrDefers], ?_⟩
    simp [StaticEnv.initForSig, RuntimeState.initForSig, sumDefers, sumErrDefers]

/-! ### Main soundness theorem -/

theorem check_sound (flag : Nat) (s : Stmt) :
    ∀ {Γ Γ' : StaticEnv} {σ : RuntimeState},
      Rel Γ σ → check Γ s = .ok Γ' → SafeOutcome Γ Γ' σ (eval flag σ s) := by
  induction s with
  | skip =>
    intro Γ Γ' σ hRel hOk
    simp only [check, hRel.notDiverged, Bool.false_eq_true, ↓reduceIte, Except.ok.injEq] at hOk
    subst hOk
    unfold eval SafeOutcome
    exact ⟨hRel.notDiverged, hRel, fun _ h => h, fun _ _ => rfl, rfl, rfl⟩
  | seq s1 s2 ih1 ih2 =>
    intro Γ Γ' σ hRel hOk
    simp only [check, hRel.notDiverged, Bool.false_eq_true, ↓reduceIte] at hOk
    cases h1 : check Γ s1 with
    | error e => simp [h1] at hOk
    | ok Γ1 =>
      simp only [h1] at hOk
      have hSafe1 := ih1 hRel h1
      simp only [eval]
      cases hEv1 : eval flag σ s1 with
      | fault f => simp [hEv1, SafeOutcome] at hSafe1
      | returned σr => simp [SafeOutcome]
      | errored σe => simp [SafeOutcome]
      | ok σ1 =>
        simp only [hEv1, SafeOutcome] at hSafe1
        rcases hSafe1 with ⟨_, hRel1, hFroz1, hGen1, hVT1, hFT1⟩
        have hSafe2 := ih2 hRel1 hOk
        cases hEv2 : eval flag σ1 s2 with
        | fault f => simp [hEv2, SafeOutcome] at hSafe2
        | returned σr => simp [hEv2, SafeOutcome]
        | errored σe => simp [hEv2, SafeOutcome]
        | ok σ2 =>
          simp only [hEv2, SafeOutcome] at hSafe2 ⊢
          rcases hSafe2 with ⟨hDiv2, hRel2, hFroz2, hGen2, hVT2, hFT2⟩
          refine ⟨hDiv2, hRel2, fun p hp => hFroz2 p (hFroz1 p hp), ?_, by rw [hVT2, hVT1], by rw [hFT2, hFT1]⟩
          intro p hp
          have hp1 : p ∈ Γ1.frozen ∨ p.isMut = false := hp.elim (fun hf => Or.inl (hFroz1 p hf)) Or.inr
          rw [hGen2 p hp1, hGen1 p hp]
  | block body ih =>
    intro Γ Γ' σ hRel hOk
    simp only [check, hRel.notDiverged, Bool.false_eq_true, ↓reduceIte] at hOk
    let ΓIn := { Γ with scopeHasDefer := false, scopeHasErrDefer := false, diverged := false }
    cases h1 : check ΓIn body with
    | error e => simp [ΓIn, h1] at hOk
    | ok Γ1 =>
      simp only [ΓIn, h1] at hOk
      have hRelIn : Rel ΓIn { σ with
          views := [] :: σ.views
          frames := { defers := 0, errDefers := 0 } :: σ.frames } := by
        simpa [ΓIn] using pushFrame_rel_sameRegs hRel []
      have hSafe1 := ih hRelIn h1
      have hRegs1 := check_preserves_regs body h1
      simp only [eval]
      cases hEv1 : eval flag { σ with
          views := [] :: σ.views
          frames := { defers := 0, errDefers := 0 } :: σ.frames } body with
      | fault f => simp [hEv1, SafeOutcome] at hSafe1
      | returned σr => simp [SafeOutcome]
      | errored σe => simp [SafeOutcome]
      | ok σ1 =>
        simp only [hEv1, SafeOutcome] at hSafe1
        rcases hSafe1 with ⟨_, hRel1, _, hGen1, hVT1, hFT1⟩
        have hFresh : ∀ reg, reg ∈ Γ1.liveRegs → reg ∉ Γ.liveRegs → reg.1 > Γ.curDepth := by
          intro reg hIn hOut
          rw [hRegs1.2.2.1] at hIn
          exact absurd hIn hOut
        exact exitScope_safe hRel hRel1 hOk hFresh hVT1 hFT1 hGen1
  | regionChild parentRoot body ih =>
    intro Γ Γ' σ hRel hOk
    simp only [check, hRel.notDiverged, Bool.false_eq_true, ↓reduceIte] at hOk
    cases hAct : rootActive Γ.liveRegs parentRoot
    · simp [hAct] at hOk
    · simp only [hAct, Bool.not_true, Bool.false_eq_true, ↓reduceIte] at hOk
      let ΓIn := { Γ with
        curDepth := Γ.curDepth + 1
        liveRegs := (Γ.curDepth + 1, parentRoot) :: Γ.liveRegs
        scopeHasDefer := false
        scopeHasErrDefer := false
        diverged := false }
      cases h1 : check ΓIn body with
      | error e => simp [ΓIn, h1] at hOk
      | ok Γ1 =>
        simp only [ΓIn, h1] at hOk
        have hRootB : 1 ≤ parentRoot ∧ parentRoot < Γ.nextRoot + 0 := by
          simp only [rootActive, List.any_eq_true, beq_iff_eq] at hAct
          rcases hAct with ⟨reg, hMem, hEq⟩
          rcases hRel.regsOk.2.2.2.2.2.2.1 reg hMem with ⟨_, _, h1, h2⟩
          rw [← hEq]; exact ⟨h1, by omega⟩
        have hRelIn : Rel ΓIn { σ with
            curDepth := σ.curDepth + 1
            liveRegs := (σ.curDepth + 1, parentRoot) :: σ.liveRegs
            views := [] :: σ.views
            frames := { defers := 0, errDefers := 0 } :: σ.frames } := by
          simpa [ΓIn] using pushRegion_rel hRel parentRoot 0 hRootB
        have hSafe1 := ih hRelIn h1
        have hRegs1 := check_preserves_regs body h1
        simp only [eval]
        cases hEv1 : eval flag { σ with
            curDepth := σ.curDepth + 1
            liveRegs := (σ.curDepth + 1, parentRoot) :: σ.liveRegs
            views := [] :: σ.views
            frames := { defers := 0, errDefers := 0 } :: σ.frames } body with
        | fault f => simp [hEv1, SafeOutcome] at hSafe1
        | returned σr => simp [SafeOutcome]
        | errored σe => simp [SafeOutcome]
        | ok σ1 =>
          simp only [hEv1, SafeOutcome] at hSafe1
          rcases hSafe1 with ⟨_, hRel1, _, hGen1, hVT1, hFT1⟩
          have hFresh : ∀ reg, reg ∈ Γ1.liveRegs → reg ∉ Γ.liveRegs → reg.1 > Γ.curDepth := by
            intro reg hIn hOut
            rw [hRegs1.2.2.1] at hIn
            simp only [ΓIn, List.mem_cons] at hIn
            rcases hIn with rfl | hOld
            · omega
            · exact absurd hOld hOut
          exact exitScope_safe hRel hRel1 hOk hFresh hVT1 hFT1 hGen1
  | regionFresh body ih =>
    intro Γ Γ' σ hRel hOk
    simp only [check, hRel.notDiverged, Bool.false_eq_true, ↓reduceIte] at hOk
    let ΓIn := { Γ with
      curDepth := Γ.curDepth + 1
      nextRoot := Γ.nextRoot + 1
      liveRegs := (Γ.curDepth + 1, Γ.nextRoot) :: Γ.liveRegs
      scopeHasDefer := false
      scopeHasErrDefer := false
      diverged := false }
    cases h1 : check ΓIn body with
    | error e => simp [ΓIn, h1] at hOk
    | ok Γ1 =>
      simp only [ΓIn, h1] at hOk
      have hRootB : 1 ≤ Γ.nextRoot ∧ Γ.nextRoot < Γ.nextRoot + 1 := by
        have hNRPos := hRel.regsOk.2.2.2.2.1.1
        exact ⟨hNRPos, by omega⟩
      have hRelIn : Rel ΓIn { σ with
          curDepth := σ.curDepth + 1
          nextRoot := σ.nextRoot + 1
          liveRegs := (σ.curDepth + 1, σ.nextRoot) :: σ.liveRegs
          views := [] :: σ.views
          frames := { defers := 0, errDefers := 0 } :: σ.frames } := by
        simpa [ΓIn, hRel.regsOk.2.1] using pushRegion_rel hRel Γ.nextRoot 1 hRootB
      have hSafe1 := ih hRelIn h1
      have hRegs1 := check_preserves_regs body h1
      simp only [eval]
      cases hEv1 : eval flag { σ with
          curDepth := σ.curDepth + 1
          nextRoot := σ.nextRoot + 1
          liveRegs := (σ.curDepth + 1, σ.nextRoot) :: σ.liveRegs
          views := [] :: σ.views
          frames := { defers := 0, errDefers := 0 } :: σ.frames } body with
      | fault f => simp [hEv1, SafeOutcome] at hSafe1
      | returned σr => simp [SafeOutcome]
      | errored σe => simp [SafeOutcome]
      | ok σ1 =>
        simp only [hEv1, SafeOutcome] at hSafe1
        rcases hSafe1 with ⟨_, hRel1, _, hGen1, hVT1, hFT1⟩
        have hFresh : ∀ reg, reg ∈ Γ1.liveRegs → reg ∉ Γ.liveRegs → reg.1 > Γ.curDepth := by
          intro reg hIn hOut
          rw [hRegs1.2.2.1] at hIn
          simp only [ΓIn, List.mem_cons] at hIn
          rcases hIn with rfl | hOld
          · omega
          · exact absurd hOld hOut
        exact exitScope_safe hRel hRel1 hOk hFresh hVT1 hFT1 hGen1
  | withMut p body ih =>
    intro Γ Γ' σ hRel hOk
    simp only [check, hRel.notDiverged, Bool.false_eq_true, ↓reduceIte] at hOk
    cases hW : checkPlaceWrite Γ p with
    | error e => simp [hW] at hOk
    | ok u =>
      cases u
      simp only [hW] at hOk
      rcases checkPlaceWrite_ok hW with ⟨hLive, _, hNotL, _⟩
      let ΓIn := { Γ with
        locked := p :: Γ.locked
        scopeHasDefer := false
        scopeHasErrDefer := false
        diverged := false }
      cases h1 : check ΓIn body with
      | error e => simp [ΓIn, h1] at hOk
      | ok Γ1 =>
        simp only [ΓIn, h1] at hOk
        have hRelIn : Rel ΓIn { σ with
            views := [] :: σ.views
            locked := p :: σ.locked
            frames := { defers := 0, errDefers := 0 } :: σ.frames } := by
          simpa [ΓIn] using pushFrame_rel_sameRegs hRel [p]
        have hSafe1 := ih hRelIn h1
        have hRegs1 := check_preserves_regs body h1
        have hLiveRun : p.regTag ∈ σ.liveRegs := by rw [hRel.regsOk.2.2.1]; exact hLive
        have hNotLRun : hasOverlap σ.locked p = false := hasOverlap_mono hRel.lockedSub hNotL
        simp only [eval, hLiveRun, not_true_eq_false, ↓reduceIte, hNotLRun, Bool.false_eq_true]
        cases hEv1 : eval flag { σ with
            views := [] :: σ.views
            locked := p :: σ.locked
            frames := { defers := 0, errDefers := 0 } :: σ.frames } body with
        | fault f => simp [hEv1, SafeOutcome] at hSafe1
        | returned σr => simp [SafeOutcome]
        | errored σe => simp [SafeOutcome]
        | ok σ1 =>
          simp only [hEv1, SafeOutcome] at hSafe1
          rcases hSafe1 with ⟨_, hRel1, _, hGen1, hVT1, hFT1⟩
          have hFresh : ∀ reg, reg ∈ Γ1.liveRegs → reg ∉ Γ.liveRegs → reg.1 > Γ.curDepth := by
            intro reg hIn hOut
            rw [hRegs1.2.2.1] at hIn
            exact absurd hIn hOut
          exact exitScope_safe hRel hRel1 hOk hFresh hVT1 hFT1 hGen1
  | takeView p =>
    intro Γ Γ' σ hRel hOk
    simp only [check, hRel.notDiverged, Bool.false_eq_true, ↓reduceIte] at hOk
    cases hR : checkPlaceRead Γ p with
    | error e => simp [hR] at hOk
    | ok u =>
      cases u
      simp only [hR, Except.ok.injEq] at hOk
      subst hOk
      rcases checkPlaceRead_ok hR with ⟨hLive, hNotL⟩
      have hLiveRun : p.regTag ∈ σ.liveRegs := by rw [hRel.regsOk.2.2.1]; exact hLive
      have hNotLRun : hasOverlap σ.locked p = false := hasOverlap_mono hRel.lockedSub hNotL
      have hTailEq : (pushView (p, σ.placeGen p) σ.views).tail = σ.views.tail := by
        cases σ.views with
        | nil => rfl
        | cons _ _ => rfl
      rw [eval]; simp only [hLiveRun, not_true_eq_false, ↓reduceIte, hNotLRun, Bool.false_eq_true]
      unfold SafeOutcome; dsimp
      refine ⟨rfl, ?_, ?_, fun _ _ => rfl, hTailEq, rfl⟩
      · refine ⟨hRel.regsOk, hRel.lockedSub, ?_, hRel.resOk, rfl⟩
        intro q hq
        simp only [List.mem_cons] at hq
        rcases hq with rfl | hqOld
        · refine ⟨hLiveRun, lookupView_pushView_self q _ _, ?_⟩
          intro hMut; simp [hMut]
        · rcases hRel.viewsOk q hqOld with ⟨hq1, hq2, hq3⟩
          by_cases hEq : q = p
          · subst hEq
            refine ⟨hq1, lookupView_pushView_self q _ _, ?_⟩
            intro hMut; simp [hMut]
          · refine ⟨hq1, by rw [lookupView_pushView_ne hEq]; exact hq2, ?_⟩
            intro hMut
            have := hq3 hMut
            split <;> simp [this]
      · intro q hq; split <;> simp [hq]
  | readView p =>
    intro Γ Γ' σ hRel hOk
    simp only [check, hRel.notDiverged, Bool.false_eq_true, ↓reduceIte] at hOk
    cases hScope : placeInScope Γ p
    · simp [hScope] at hOk
    · by_cases hMem : p ∈ Γ.views
      · simp only [hScope, Bool.not_true, Bool.false_eq_true, ↓reduceIte, hMem,
          not_true_eq_false, Except.ok.injEq] at hOk
        subst hOk
        rcases hRel.viewsOk p hMem with ⟨hLive, hLookup, _⟩
        rw [eval]; simp only [hLive, not_true_eq_false, ↓reduceIte, hLookup]
        unfold SafeOutcome; dsimp
        exact ⟨hRel.notDiverged,
          ⟨hRel.regsOk, hRel.lockedSub, hRel.viewsOk, hRel.resOk, hRel.notDiverged⟩,
          fun _ h => h, fun _ _ => rfl, rfl, rfl⟩
      · simp [hScope, hMem] at hOk
  | mutate p =>
    intro Γ Γ' σ hRel hOk
    simp only [check, hRel.notDiverged, Bool.false_eq_true, ↓reduceIte] at hOk
    cases hW : checkPlaceWrite Γ p with
    | error e => simp [hW] at hOk
    | ok u =>
      cases u
      simp only [hW, Except.ok.injEq] at hOk
      subst hOk
      rcases checkPlaceWrite_ok hW with ⟨hLive, hMut, hNotL, hNotF⟩
      have hLiveRun : p.regTag ∈ σ.liveRegs := by rw [hRel.regsOk.2.2.1]; exact hLive
      have hNotLRun : hasOverlap σ.locked p = false := hasOverlap_mono hRel.lockedSub hNotL
      have hGenPres := bumpGenOverlap_pres (gen := σ.placeGen) hMut hNotF
      rw [eval]; simp only [hLiveRun, not_true_eq_false, ↓reduceIte, hNotLRun, Bool.false_eq_true]
      unfold SafeOutcome; dsimp
      refine ⟨hRel.notDiverged, ?_, fun _ h => h, hGenPres, rfl, rfl⟩
      refine ⟨hRel.regsOk, hRel.lockedSub, ?_, hRel.resOk, hRel.notDiverged⟩
      intro q hq
      rcases hRel.viewsOk q hq with ⟨hq1, hq2, hq3⟩
      have hEq : bumpGenOverlap σ.placeGen p q = σ.placeGen q := by
        cases hqm : q.isMut
        · exact hGenPres q (Or.inr hqm)
        · exact hGenPres q (Or.inl (hq3 hqm))
      exact ⟨hq1, by dsimp; rw [hEq]; exact hq2, hq3⟩
  | callExcl p1 p2 =>
    intro Γ Γ' σ hRel hOk
    simp only [check, hRel.notDiverged, Bool.false_eq_true, ↓reduceIte] at hOk
    cases hW1 : checkPlaceWrite Γ p1 with
    | error e => simp [hW1] at hOk
    | ok u1 =>
      cases u1
      cases hW2 : checkPlaceWrite Γ p2 with
      | error e => simp [hW1, hW2] at hOk
      | ok u2 =>
        cases u2
        cases hOv : p1.overlaps p2
        · simp only [hW1, hW2, hOv, Bool.false_eq_true, ↓reduceIte, Except.ok.injEq] at hOk
          subst hOk
          rcases checkPlaceWrite_ok hW1 with ⟨h1Live, h1Mut, h1NotL, h1NotF⟩
          rcases checkPlaceWrite_ok hW2 with ⟨h2Live, h2Mut, h2NotL, h2NotF⟩
          have h1LiveRun : p1.regTag ∈ σ.liveRegs := by rw [hRel.regsOk.2.2.1]; exact h1Live
          have h2LiveRun : p2.regTag ∈ σ.liveRegs := by rw [hRel.regsOk.2.2.1]; exact h2Live
          have hNotL1 : hasOverlap σ.locked p1 = false := hasOverlap_mono hRel.lockedSub h1NotL
          have hNotL2 : hasOverlap σ.locked p2 = false := hasOverlap_mono hRel.lockedSub h2NotL
          have hNoOut : (decide (p1.regTag ∉ σ.liveRegs) || decide (p2.regTag ∉ σ.liveRegs)) = false := by
            simp [h1LiveRun, h2LiveRun]
          have hNoAlias : (p1.overlaps p2 || hasOverlap σ.locked p1 || hasOverlap σ.locked p2) = false := by
            simp [hOv, hNotL1, hNotL2]
          have hGenPres : ∀ q, (q ∈ Γ.frozen ∨ q.isMut = false) →
              bumpGenOverlap (bumpGenOverlap σ.placeGen p1) p2 q = σ.placeGen q := by
            intro q hq
            rw [bumpGenOverlap_pres h2Mut h2NotF q hq, bumpGenOverlap_pres h1Mut h1NotF q hq]
          rw [eval]; simp only [hNoOut, hNoAlias, Bool.false_eq_true, ↓reduceIte]
          unfold SafeOutcome; dsimp
          refine ⟨hRel.notDiverged, ?_, fun _ h => h, hGenPres, rfl, rfl⟩
          refine ⟨hRel.regsOk, hRel.lockedSub, ?_, hRel.resOk, hRel.notDiverged⟩
          intro q hq
          rcases hRel.viewsOk q hq with ⟨hq1, hq2, hq3⟩
          have hEq : bumpGenOverlap (bumpGenOverlap σ.placeGen p1) p2 q = σ.placeGen q := by
            cases hqm : q.isMut
            · exact hGenPres q (Or.inr hqm)
            · exact hGenPres q (Or.inl (hq3 hqm))
          exact ⟨hq1, by dsimp; rw [hEq]; exact hq2, hq3⟩
        · simp [hW1, hW2, hOv] at hOk
  | callReadMut p1 p2 =>
    intro Γ Γ' σ hRel hOk
    simp only [check, hRel.notDiverged, Bool.false_eq_true, ↓reduceIte] at hOk
    cases hR1 : checkPlaceRead Γ p1 with
    | error e => simp [hR1] at hOk
    | ok u1 =>
      cases u1
      cases hW2 : checkPlaceWrite Γ p2 with
      | error e => simp [hR1, hW2] at hOk
      | ok u2 =>
        cases u2
        cases hOv : p1.overlaps p2
        · simp only [hR1, hW2, hOv, Bool.false_eq_true, ↓reduceIte, Except.ok.injEq] at hOk
          subst hOk
          rcases checkPlaceRead_ok hR1 with ⟨h1Live, h1NotL⟩
          rcases checkPlaceWrite_ok hW2 with ⟨h2Live, h2Mut, h2NotL, h2NotF⟩
          have h1LiveRun : p1.regTag ∈ σ.liveRegs := by rw [hRel.regsOk.2.2.1]; exact h1Live
          have h2LiveRun : p2.regTag ∈ σ.liveRegs := by rw [hRel.regsOk.2.2.1]; exact h2Live
          have hNotL1 : hasOverlap σ.locked p1 = false := hasOverlap_mono hRel.lockedSub h1NotL
          have hNotL2 : hasOverlap σ.locked p2 = false := hasOverlap_mono hRel.lockedSub h2NotL
          have hNoOut : (decide (p1.regTag ∉ σ.liveRegs) || decide (p2.regTag ∉ σ.liveRegs)) = false := by
            simp [h1LiveRun, h2LiveRun]
          have hNoAlias : (p1.overlaps p2 || hasOverlap σ.locked p1 || hasOverlap σ.locked p2) = false := by
            simp [hOv, hNotL1, hNotL2]
          have hGenPres := bumpGenOverlap_pres (gen := σ.placeGen) h2Mut h2NotF
          rw [eval]; simp only [hNoOut, hNoAlias, Bool.false_eq_true, ↓reduceIte]
          unfold SafeOutcome; dsimp
          refine ⟨hRel.notDiverged, ?_, fun _ h => h, hGenPres, rfl, rfl⟩
          refine ⟨hRel.regsOk, hRel.lockedSub, ?_, hRel.resOk, hRel.notDiverged⟩
          intro q hq
          rcases hRel.viewsOk q hq with ⟨hq1, hq2, hq3⟩
          have hEq : bumpGenOverlap σ.placeGen p2 q = σ.placeGen q := by
            cases hqm : q.isMut
            · exact hGenPres q (Or.inr hqm)
            · exact hGenPres q (Or.inl (hq3 hqm))
          exact ⟨hq1, by dsimp; rw [hEq]; exact hq2, hq3⟩
        · simp [hR1, hW2, hOv] at hOk
  | storeReg src dst =>
    intro Γ Γ' σ hRel hOk
    simp only [check, hRel.notDiverged, Bool.false_eq_true, ↓reduceIte] at hOk
    split at hOk
    · cases hOk
    · rename_i hNotOut
      cases hFit : checkRegionFits src dst with
      | error e => simp [hFit] at hOk
      | ok u =>
        cases u
        simp only [hFit, Except.ok.injEq] at hOk
        subst hOk
        have hSrcIn : src ∈ Γ.liveRegs := by
          by_cases hm : src ∈ Γ.liveRegs
          · exact hm
          · exfalso; exact hNotOut (by simp [hm])
        have hDstIn : dst ∈ Γ.liveRegs := by
          by_cases hm : dst ∈ Γ.liveRegs
          · exact hm
          · exfalso; exact hNotOut (by simp [hm])
        have hSrcB := hRel.regsOk.2.2.2.2.2.2.1 src hSrcIn
        have hDstB := hRel.regsOk.2.2.2.2.2.2.1 dst hDstIn
        rcases checkRegionFits_ok ⟨hSrcB.1, hSrcB.2.2.1⟩ ⟨hDstB.1, hDstB.2.2.1⟩ hFit with ⟨hLe, hEq⟩
        have hSrcRun : src ∈ σ.liveRegs := by rw [hRel.regsOk.2.2.1]; exact hSrcIn
        have hDstRun : dst ∈ σ.liveRegs := by rw [hRel.regsOk.2.2.1]; exact hDstIn
        have hNoOutRun : (decide (src ∉ σ.liveRegs) || decide (dst ∉ σ.liveRegs)) = false := by
          simp [hSrcRun, hDstRun]
        rw [eval]; simp only [hNoOutRun, Bool.false_eq_true, ↓reduceIte]
        unfold SafeOutcome; dsimp
        rcases hRel.regsOk with ⟨hD, hNR, hLR, hRR, h11, h12, hB, hSt⟩
        refine ⟨hRel.notDiverged, ?_, fun _ h => h, fun _ _ => rfl, rfl, rfl⟩
        refine ⟨⟨hD, hNR, hLR, hRR, h11, h12, hB, ?_⟩, hRel.lockedSub, hRel.viewsOk, hRel.resOk, hRel.notDiverged⟩
        intro s0 d0 hMem
        simp only [List.mem_cons, Prod.mk.injEq] at hMem
        rcases hMem with ⟨rfl, rfl⟩ | hOld
        · exact ⟨hSrcRun, hDstRun, hEq, hLe⟩
        · exact hSt s0 d0 hOld
  | callFn sig body regArgs varArgs moveArgs retDst ih =>
    intro Γ Γ' σ hRel hOk
    simp only [check, hRel.notDiverged, Bool.false_eq_true, ↓reduceIte] at hOk
    cases hLive : checkAllLive Γ.liveRegs (callAllArgs regArgs varArgs moveArgs retDst) with
    | false => simp [hLive] at hOk
    | true =>
      simp only [hLive, Bool.not_true, Bool.false_eq_true, ↓reduceIte] at hOk
      cases hTP : callTransferPairs sig regArgs varArgs moveArgs retDst with
      | none => simp [hTP] at hOk
      | some pairs =>
        simp only [hTP] at hOk
        cases hCT : checkTransferPairs pairs with
        | error e => simp [hCT] at hOk
        | ok u =>
          cases u
          simp only [hCT] at hOk
          cases hCallee : check (StaticEnv.initForSig sig) body with
          | error e => simp [hCallee] at hOk
          | ok Γc =>
            simp only [hCallee] at hOk
            have hAllLive := checkAllLive_mem hLive
            have hPairMem := callTransferPairs_mem hTP
            have hPairFits := checkTransferPairs_ok hCT
            have hPairsGood : ∀ s d, (s, d) ∈ pairs →
                s ∈ σ.liveRegs ∧ d ∈ σ.liveRegs ∧ s.2 = d.2 ∧ s.1 ≤ d.1 := by
              intro s d hsd
              rcases hPairMem s d hsd with ⟨hsA, hdA⟩
              have hsIn : s ∈ Γ.liveRegs := hAllLive s hsA
              have hdIn : d ∈ Γ.liveRegs := hAllLive d hdA
              have hsB := hRel.regsOk.2.2.2.2.2.2.1 s hsIn
              have hdB := hRel.regsOk.2.2.2.2.2.2.1 d hdIn
              rcases checkRegionFits_ok ⟨hsB.1, hsB.2.2.1⟩ ⟨hdB.1, hdB.2.2.1⟩ (hPairFits s d hsd) with ⟨hLe, hEq⟩
              exact ⟨by rw [hRel.regsOk.2.2.1]; exact hsIn, by rw [hRel.regsOk.2.2.1]; exact hdIn, hEq, hLe⟩
            have hLiveRun : checkAllLive σ.liveRegs (callAllArgs regArgs varArgs moveArgs retDst) = true := by
              rw [hRel.regsOk.2.2.1]; exact hLive
            have hSafePairs : transferPairsSafe σ.liveRegs pairs = true :=
              transferPairsSafe_of_forall hPairsGood
            have hPostRel : SafeOutcome Γ Γ σ (.ok { σ with stored := pairs ++ σ.stored }) := by
              unfold SafeOutcome; dsimp
              rcases hRel.regsOk with ⟨hD, hNR, hLR, hRR, h11, h12, hB, hSt⟩
              refine ⟨hRel.notDiverged, ?_, fun _ h => h, fun _ _ => rfl, rfl, rfl⟩
              refine ⟨⟨hD, hNR, hLR, hRR, h11, h12, hB, ?_⟩, hRel.lockedSub, hRel.viewsOk, hRel.resOk, hRel.notDiverged⟩
              intro s0 d0 hm
              simp only [List.mem_append] at hm
              exact hm.elim (hPairsGood s0 d0) (hSt s0 d0)
            have hCalleeSafe := ih (initForSig_rel sig) hCallee
            have hΓEq : Γ' = Γ := by
              split at hOk
              · cases hOk; rfl
              · cases hStep : stepResource Γc .normalExit <;> simp [hStep] at hOk
                exact hOk.symm
            subst hΓEq
            rw [eval]
            simp only [hLiveRun, Bool.not_true, Bool.false_eq_true, ↓reduceIte, hTP, hSafePairs]
            cases hEvC : eval flag (RuntimeState.initForSig sig) body with
            | fault flt => simp [hEvC, SafeOutcome] at hCalleeSafe
            | returned _ => exact hPostRel
            | errored _ => exact hPostRel
            | ok σc =>
              simp only [hEvC, SafeOutcome] at hCalleeSafe
              rcases hCalleeSafe with ⟨hDivC, hRelC, _, _, _, _⟩
              simp only [hDivC, Bool.false_eq_true, ↓reduceIte] at hOk
              cases hStep : stepResource Γc .normalExit with
              | error e => simp [hStep] at hOk
              | ok _ =>
                rcases stepResource_ok hStep with ⟨hAllow, _⟩
                rcases exitFunctionNormal_safe hRelC rfl hAllow with ⟨σr, hRet⟩
                dsimp only
                rw [hRet]
                exact hPostRel
  | useRes =>
    intro Γ Γ' σ hRel hOk
    simp only [check, hRel.notDiverged, Bool.false_eq_true, ↓reduceIte] at hOk
    cases hStep : stepResource Γ .use with
    | error e => simp [hStep] at hOk
    | ok next =>
      simp only [hStep, Except.ok.injEq] at hOk
      subst hOk
      rcases stepResource_ok hStep with ⟨hAllow, hNext⟩
      have hRes := hRel.resOk
      have hMatch := hRes.2.2.2.2.2
      cases hSt : Γ.resState <;> simp [hSt, ResourceTable.post] at hAllow hNext
      · subst hNext; rw [hSt] at hMatch; dsimp at hMatch
        have hAlive : σ.resAlive = true := hMatch.1
        rw [eval]; simp only [hAlive, ↓reduceIte]; unfold SafeOutcome; dsimp
        refine ⟨rfl, ?_, fun _ h => h, fun _ _ => rfl, rfl, rfl⟩
        refine ⟨hRel.regsOk, hRel.lockedSub, hRel.viewsOk,
          ⟨hRes.1, hRes.2.1, hRes.2.2.1, hRes.2.2.2.1, hRes.2.2.2.2.1, ?_⟩, rfl⟩
        dsimp; exact ⟨rfl, hMatch.2.1, hMatch.2.2⟩
      · subst hNext; rw [hSt] at hMatch; dsimp at hMatch
        have hAlive : σ.resAlive = true := hMatch.1
        rw [eval]; simp only [hAlive, ↓reduceIte]; unfold SafeOutcome; dsimp
        refine ⟨rfl, ?_, fun _ h => h, fun _ _ => rfl, rfl, rfl⟩
        refine ⟨hRel.regsOk, hRel.lockedSub, hRel.viewsOk,
          ⟨hRes.1, hRes.2.1, hRes.2.2.1, hRes.2.2.2.1, hRes.2.2.2.2.1, ?_⟩, rfl⟩
        dsimp; exact ⟨rfl, hMatch.2.1, hMatch.2.2⟩
      · subst hNext; rw [hSt] at hMatch; dsimp at hMatch
        have hAlive : σ.resAlive = true := hMatch.1
        rw [eval]; simp only [hAlive, ↓reduceIte]; unfold SafeOutcome; dsimp
        refine ⟨rfl, ?_, fun _ h => h, fun _ _ => rfl, rfl, rfl⟩
        refine ⟨hRel.regsOk, hRel.lockedSub, hRel.viewsOk,
          ⟨hRes.1, hRes.2.1, hRes.2.2.1, hRes.2.2.2.1, hRes.2.2.2.2.1, ?_⟩, rfl⟩
        dsimp; exact ⟨rfl, hMatch.2.1, hMatch.2.2⟩
  | closeRes =>
    intro Γ Γ' σ hRel hOk
    simp only [check, hRel.notDiverged, Bool.false_eq_true, ↓reduceIte] at hOk
    cases hStep : stepResource Γ .consume with
    | error e => simp [hStep] at hOk
    | ok next =>
      simp only [hStep, Except.ok.injEq] at hOk
      subst hOk
      rcases stepResource_ok hStep with ⟨hAllow, hNext⟩
      have hRes := hRel.resOk
      have hMatch := hRes.2.2.2.2.2
      cases hSt : Γ.resState <;> simp [hSt, ResourceTable.post] at hAllow hNext
      · subst hNext; rw [hSt] at hMatch
        rcases hMatch with ⟨hAlive, hDef, hErr⟩
        rw [eval]; simp only [hAlive, ↓reduceIte]; unfold SafeOutcome; dsimp
        exact ⟨rfl,
          ⟨hRel.regsOk, hRel.lockedSub, hRel.viewsOk,
            ⟨hRes.1, hRes.2.1, hRes.2.2.1, hRes.2.2.2.1, hRes.2.2.2.2.1, ⟨rfl, hDef, hErr⟩⟩, rfl⟩,
          fun _ h => h, fun _ _ => rfl, rfl, rfl⟩
      · subst hNext; rw [hSt] at hMatch
        rcases hMatch with ⟨hAlive, hDef, hErr⟩
        rw [eval]; simp only [hAlive, ↓reduceIte]; unfold SafeOutcome; dsimp
        exact ⟨rfl,
          ⟨hRel.regsOk, hRel.lockedSub, hRel.viewsOk,
            ⟨hRes.1, hRes.2.1, hRes.2.2.1, hRes.2.2.2.1, hRes.2.2.2.2.1, ⟨rfl, hDef, hErr⟩⟩, rfl⟩,
          fun _ h => h, fun _ _ => rfl, rfl, rfl⟩
  | deferClose =>
    intro Γ Γ' σ hRel hOk
    simp only [check, hRel.notDiverged, Bool.false_eq_true, ↓reduceIte] at hOk
    cases hStep : stepResource Γ .registerDefer with
    | error e => simp [hStep] at hOk
    | ok next =>
      simp only [hStep, Except.ok.injEq] at hOk
      subst hOk
      rcases stepResource_ok hStep with ⟨hAllow, hNext⟩
      have hRes := hRel.resOk
      cases hSt : Γ.resState <;> simp [hSt, ResourceTable.post] at hAllow hNext
      subst hNext
      have hMatch := hRes.2.2.2.2.2
      rw [hSt] at hMatch
      rcases hMatch with ⟨hAlive, hDef, hErr⟩
      cases hFs : σ.frames with
      | nil => exact absurd hFs hRes.1
      | cons top rest =>
        simp only [hFs, sumDefers, sumErrDefers] at hDef hErr
        have hTopD0 : top.defers = 0 := by omega
        have hTopE0 : top.errDefers = 0 := by omega
        have hRestD : sumDefers rest = 0 := by omega
        have hRestE : sumErrDefers rest = 0 := by omega
        have hSEFalse : Γ.scopeHasErrDefer = false := by
          cases hSE : Γ.scopeHasErrDefer
          · rfl
          · have ht := hRes.2.2.2.1 hSE
            simp [hFs, topErrDefers] at ht; omega
        rw [eval]; simp only [hFs, addTopDefer]; unfold SafeOutcome; dsimp
        refine ⟨rfl, ?_, fun _ h => h, fun _ _ => rfl, rfl, by simp [hFs]⟩
        refine ⟨hRel.regsOk, hRel.lockedSub, hRel.viewsOk, ?_, rfl⟩
        refine ⟨by simp, by simp [topDefers, hTopD0], by simp,
          by intro h; simp [hSEFalse] at h,
          by intro _; simp [topErrDefers, hTopE0], ?_⟩
        dsimp
        exact ⟨hAlive, by simp [sumDefers, hTopD0, hRestD], by simp [sumErrDefers, hTopE0, hRestE]⟩
  | errDeferClose =>
    intro Γ Γ' σ hRel hOk
    simp only [check, hRel.notDiverged, Bool.false_eq_true, ↓reduceIte] at hOk
    cases hStep : stepResource Γ .registerErrDefer with
    | error e => simp [hStep] at hOk
    | ok next =>
      simp only [hStep, Except.ok.injEq] at hOk
      subst hOk
      rcases stepResource_ok hStep with ⟨hAllow, hNext⟩
      have hRes := hRel.resOk
      cases hSt : Γ.resState <;> simp [hSt, ResourceTable.post] at hAllow hNext
      subst hNext
      have hMatch := hRes.2.2.2.2.2
      rw [hSt] at hMatch
      rcases hMatch with ⟨hAlive, hDef, hErr⟩
      cases hFs : σ.frames with
      | nil => exact absurd hFs hRes.1
      | cons top rest =>
        simp only [hFs, sumDefers, sumErrDefers] at hDef hErr
        have hTopD0 : top.defers = 0 := by omega
        have hTopE0 : top.errDefers = 0 := by omega
        have hRestD : sumDefers rest = 0 := by omega
        have hRestE : sumErrDefers rest = 0 := by omega
        have hSDFalse : Γ.scopeHasDefer = false := by
          cases hSD : Γ.scopeHasDefer
          · rfl
          · have ht := hRes.2.1 hSD
            simp [hFs, topDefers] at ht; omega
        rw [eval]; simp only [hFs, addTopErrDefer]; unfold SafeOutcome; dsimp
        refine ⟨rfl, ?_, fun _ h => h, fun _ _ => rfl, rfl, by simp [hFs]⟩
        refine ⟨hRel.regsOk, hRel.lockedSub, hRel.viewsOk, ?_, rfl⟩
        refine ⟨by simp,
          by intro h; simp [hSDFalse] at h,
          by intro _; simp [topDefers, hTopD0],
          by simp [topErrDefers, hTopE0], by simp, ?_⟩
        dsimp
        exact ⟨hAlive, by simp [sumDefers, hTopD0, hRestD], by simp [sumErrDefers, hTopE0, hRestE]⟩
  | storeResInRegion =>
    intro Γ Γ' σ hRel hOk
    simp [check, hRel.notDiverged] at hOk
  | tryOp b =>
    intro Γ Γ' σ hRel hOk
    simp only [check, hRel.notDiverged, Bool.false_eq_true, ↓reduceIte] at hOk
    cases hStep : stepResource Γ .tryErrorExit with
    | error e => simp [hStep] at hOk
    | ok next =>
      simp only [hStep, Except.ok.injEq] at hOk
      subst hOk
      rcases stepResource_ok hStep with ⟨hAllow, _⟩
      rw [eval]
      cases hBit : bitSet flag b
      · simp only [Bool.false_eq_true, ↓reduceIte]; unfold SafeOutcome; dsimp
        exact ⟨hRel.notDiverged, hRel, fun _ h => h, fun _ _ => rfl, rfl, rfl⟩
      · rcases exitFunctionError_safe hRel hAllow with ⟨σe, hErr⟩
        simp [hErr, SafeOutcome]
  | ifElse b t e iht ihe =>
    intro Γ Γ' σ hRel hOk
    simp only [check, hRel.notDiverged, Bool.false_eq_true, ↓reduceIte] at hOk
    let branchIn := { Γ with scopeHasDefer := false, scopeHasErrDefer := false, diverged := false }
    cases hT0 : check branchIn t with
    | error err => simp [branchIn, hT0] at hOk
    | ok Γt0 =>
      cases hT : exitScopeStatic Γ Γt0 with
      | error err => simp [branchIn, hT0, hT] at hOk
      | ok Γt =>
        cases hE0 : check branchIn e with
        | error err => simp [branchIn, hT0, hT, hE0] at hOk
        | ok Γe0 =>
          cases hE : exitScopeStatic Γ Γe0 with
          | error err => simp [branchIn, hT0, hT, hE0, hE] at hOk
          | ok Γe =>
            simp only [branchIn, hT0, hT, hE0, hE] at hOk
            have hRelIn : Rel branchIn { σ with
                views := [] :: σ.views
                frames := { defers := 0, errDefers := 0 } :: σ.frames } := by
              simpa [branchIn] using pushFrame_rel_sameRegs hRel []
            rw [eval]
            cases hBit : bitSet flag b
            · simp only [Bool.false_eq_true, ↓reduceIte]
              have hSafeE := ihe hRelIn hE0
              have hRegsE := check_preserves_regs e hE0
              cases hEvE : eval flag { σ with
                  views := [] :: σ.views
                  frames := { defers := 0, errDefers := 0 } :: σ.frames } e with
              | fault f => simp [hEvE, SafeOutcome] at hSafeE
              | returned σr => simp [SafeOutcome]
              | errored σe => simp [SafeOutcome]
              | ok σ1 =>
                simp only [hEvE, SafeOutcome] at hSafeE
                rcases hSafeE with ⟨_, hRel1, _, hGen1, hVT1, hFT1⟩
                have hFresh : ∀ reg, reg ∈ Γe0.liveRegs → reg ∉ Γ.liveRegs → reg.1 > Γ.curDepth := by
                  intro reg hIn hOut; rw [hRegsE.2.2.1] at hIn; exact absurd hIn hOut
                have hEx := exitScope_safe hRel hRel1 hE hFresh hVT1 hFT1 hGen1
                cases hExE : exitFrameRuntime σ1 σ.curDepth σ.nextRoot σ.liveRegs σ.paramRegs σ.retReg σ.locked with
                | fault f => simp [hExE, SafeOutcome] at hEx
                | returned σr => simp [hExE, SafeOutcome]
                | errored σe => simp [hExE, SafeOutcome]
                | ok σ2 =>
                  simp only [hExE, SafeOutcome] at hEx ⊢
                  rcases hEx with ⟨hEDiv, hRel2, hFroz2, hGen2, hVT2, hFT2⟩
                  have hFinalEq : Γ' = Γe := by
                    have hShape := exitScope_preserves_shape hE hEDiv
                    cases hTDiv : Γt.diverged
                    · simp only [hTDiv, hEDiv, Bool.and_self, Bool.false_eq_true, ↓reduceIte] at hOk
                      by_cases hAgree : Γt.resState = Γe.resState
                      · simp only [hAgree, ↓reduceIte, Except.ok.injEq] at hOk
                        subst hOk
                        cases Γ; cases Γe
                        simp only at hShape hEDiv hAgree
                        rcases hShape with ⟨rfl, rfl, rfl, rfl, rfl, rfl, rfl, rfl, rfl⟩
                        simp [hEDiv]
                      · simp [hAgree] at hOk
                    · simp only [hTDiv, hEDiv, Bool.and_false, Bool.false_eq_true, ↓reduceIte,
                        Except.ok.injEq] at hOk
                      exact hOk.symm
                  subst hFinalEq
                  exact ⟨hEDiv, hRel2, hFroz2, hGen2, hVT2, hFT2⟩
            · simp only [↓reduceIte]
              have hSafeT := iht hRelIn hT0
              have hRegsT := check_preserves_regs t hT0
              cases hEvT : eval flag { σ with
                  views := [] :: σ.views
                  frames := { defers := 0, errDefers := 0 } :: σ.frames } t with
              | fault f => simp [hEvT, SafeOutcome] at hSafeT
              | returned σr => simp [SafeOutcome]
              | errored σe => simp [SafeOutcome]
              | ok σ1 =>
                simp only [hEvT, SafeOutcome] at hSafeT
                rcases hSafeT with ⟨_, hRel1, _, hGen1, hVT1, hFT1⟩
                have hFresh : ∀ reg, reg ∈ Γt0.liveRegs → reg ∉ Γ.liveRegs → reg.1 > Γ.curDepth := by
                  intro reg hIn hOut; rw [hRegsT.2.2.1] at hIn; exact absurd hIn hOut
                have hEx := exitScope_safe hRel hRel1 hT hFresh hVT1 hFT1 hGen1
                cases hExT : exitFrameRuntime σ1 σ.curDepth σ.nextRoot σ.liveRegs σ.paramRegs σ.retReg σ.locked with
                | fault f => simp [hExT, SafeOutcome] at hEx
                | returned σr => simp [hExT, SafeOutcome]
                | errored σe => simp [hExT, SafeOutcome]
                | ok σ2 =>
                  simp only [hExT, SafeOutcome] at hEx ⊢
                  rcases hEx with ⟨hTDiv, hRel2, hFroz2, hGen2, hVT2, hFT2⟩
                  have hFinalEq : Γ' = Γt := by
                    have hShape := exitScope_preserves_shape hT hTDiv
                    cases hEDiv : Γe.diverged
                    · simp only [hTDiv, hEDiv, Bool.and_self, Bool.false_eq_true, ↓reduceIte] at hOk
                      by_cases hAgree : Γt.resState = Γe.resState
                      · simp only [hAgree, ↓reduceIte, Except.ok.injEq] at hOk
                        subst hOk
                        cases Γ; cases Γt
                        simp only at hShape hTDiv hAgree
                        rcases hShape with ⟨rfl, rfl, rfl, rfl, rfl, rfl, rfl, rfl, rfl⟩
                        simp [hTDiv, hAgree]
                      · simp [hAgree] at hOk
                    · simp only [hTDiv, hEDiv, Bool.false_and, Bool.false_eq_true, ↓reduceIte,
                        Except.ok.injEq] at hOk
                      exact hOk.symm
                  subst hFinalEq
                  exact ⟨hTDiv, hRel2, hFroz2, hGen2, hVT2, hFT2⟩
  | loop iters body ih =>
    intro Γ Γ' σ hRel hOk
    simp only [check, hRel.notDiverged, Bool.false_eq_true, ↓reduceIte] at hOk
    let bodyIn := { Γ with scopeHasDefer := false, scopeHasErrDefer := false, diverged := false }
    cases hB0 : check bodyIn body with
    | error err => simp [bodyIn, hB0] at hOk
    | ok Γb0 =>
      cases hB : exitScopeStatic Γ Γb0 with
      | error err => simp [bodyIn, hB0, hB] at hOk
      | ok Γb =>
        simp only [bodyIn, hB0, hB] at hOk
        split at hOk
        · cases hOk
        · cases hOk
          rename_i hNotBad
          have hBDiv : Γb.diverged = false := by
            cases h : Γb.diverged
            · rfl
            · exfalso; exact hNotBad (by simp [h])
          have hBRes : Γb.resState = Γ.resState := by
            cases hEq : decide (Γb.resState = Γ.resState)
            · exfalso
              have hNe : Γb.resState ≠ Γ.resState := of_decide_eq_false hEq
              exact hNotBad (by simp [hNe])
            · exact of_decide_eq_true hEq
          have hBShape := exitScope_preserves_shape hB hBDiv
          have hBeq : Γb = Γ := by
            have hGD := hRel.notDiverged
            cases Γ; cases Γb
            simp only at hBShape hBDiv hBRes hGD
            rcases hBShape with ⟨rfl, rfl, rfl, rfl, rfl, rfl, rfl, rfl, rfl⟩
            rw [hBDiv, hBRes, hGD]
          rw [hBeq] at hB
          have hRegsB := check_preserves_regs body hB0
          have hFresh : ∀ reg, reg ∈ Γb0.liveRegs → reg ∉ Γ.liveRegs → reg.1 > Γ.curDepth := by
            intro reg hIn hOut; rw [hRegsB.2.2.1] at hIn; exact absurd hIn hOut
          have hLoop : ∀ (n : Nat) (st : RuntimeState),
              Rel Γ st → SafeOutcome Γ Γ st (evalLoop (fun s => eval flag s body) n st) := by
            intro n
            induction n with
            | zero =>
              intro st hR
              unfold evalLoop SafeOutcome; dsimp
              exact ⟨hR.notDiverged, hR, fun _ h => h, fun _ _ => rfl, rfl, rfl⟩
            | succ k ihk =>
              intro st hR
              have hRIn : Rel bodyIn { st with
                  views := [] :: st.views
                  frames := { defers := 0, errDefers := 0 } :: st.frames } := by
                simpa [bodyIn] using pushFrame_rel_sameRegs hR []
              have hSafeB := ih hRIn hB0
              rw [evalLoop]
              cases hEvB : eval flag { st with
                  views := [] :: st.views
                  frames := { defers := 0, errDefers := 0 } :: st.frames } body with
              | fault f => simp [hEvB, SafeOutcome] at hSafeB
              | returned σr => simp [SafeOutcome]
              | errored σe => simp [SafeOutcome]
              | ok st1 =>
                simp only [hEvB, SafeOutcome] at hSafeB
                rcases hSafeB with ⟨_, hRel1, _, hGen1, hVT1, hFT1⟩
                have hEx := exitScope_safe hR hRel1 hB hFresh hVT1 hFT1 hGen1
                cases hExB : exitFrameRuntime st1 st.curDepth st.nextRoot st.liveRegs st.paramRegs st.retReg st.locked with
                | fault f => simp [hExB, SafeOutcome] at hEx
                | returned σr => simp [hExB, SafeOutcome]
                | errored σe => simp [hExB, SafeOutcome]
                | ok st2 =>
                  simp only [hExB, SafeOutcome] at hEx
                  rcases hEx with ⟨_, hRel2, _, hGen2, hVT2, hFT2⟩
                  have hRest := ihk st2 hRel2
                  cases hEvRest : evalLoop (fun s => eval flag s body) k st2 with
                  | fault f => simp [hEvRest, SafeOutcome] at hRest
                  | returned σr => simp [hExB, hEvRest, SafeOutcome]
                  | errored σe => simp [hExB, hEvRest, SafeOutcome]
                  | ok st3 =>
                    simp only [hEvRest, SafeOutcome] at hRest
                    simp only [hExB, hEvRest, SafeOutcome]
                    rcases hRest with ⟨hDiv3, hRel3, hFroz3, hGen3, hVT3, hFT3⟩
                    exact ⟨hDiv3, hRel3, hFroz3,
                      fun p hp => by rw [hGen3 p hp, hGen2 p hp],
                      by rw [hVT3, hVT2], by rw [hFT3, hFT2]⟩
          rw [eval]
          exact hLoop iters σ hRel
  | ret val =>
    intro Γ Γ' σ hRel hOk
    simp only [check, hRel.notDiverged, Bool.false_eq_true, ↓reduceIte] at hOk
    split at hOk
    · cases hOk
    · rename_i hNotOut
      have hValIn : val ∈ Γ.liveRegs := by
        by_cases hm : val ∈ Γ.liveRegs
        · exact hm
        · exact absurd hm hNotOut
      cases hFit : checkRegionFits val Γ.retReg with
      | error err => simp [hFit] at hOk
      | ok u =>
        cases u
        simp only [hFit] at hOk
        cases hStep : stepResource Γ .normalExit with
        | error err => simp [hStep] at hOk
        | ok _ =>
          rcases stepResource_ok hStep with ⟨hAllow, _⟩
          have hValB := hRel.regsOk.2.2.2.2.2.2.1 val hValIn
          have hRetInfo := hRel.regsOk.2.2.2.2.2.1
          have hRetEq : σ.retReg = Γ.retReg := hRel.regsOk.2.2.2.1
          have hValIsRet : val = σ.retReg := by
            rcases hRetInfo with hZero | ⟨hRd, hRr, _⟩
            · rw [hZero] at hFit
              unfold checkRegionFits at hFit
              have hv1 : val.1 ≠ 0 := by omega
              have hvPos : 0 < val.1 := by omega
              simp [hv1, hvPos, RegionTable.post] at hFit
            · rcases checkRegionFits_ok ⟨hValB.1, hValB.2.2.1⟩ ⟨by omega, hRr⟩ hFit with ⟨hLe, hEq⟩
              rw [hRetEq]
              exact Prod.ext (by omega) hEq
          rcases exitFunctionNormal_safe hRel hValIsRet hAllow with ⟨σr, hRet⟩
          rw [eval, hRet]; simp [SafeOutcome]

theorem init_rel : Rel StaticEnv.init RuntimeState.init := by
  refine ⟨?_, fun _ h => h, ?_, ?_, rfl⟩
  · refine ⟨rfl, rfl, rfl, rfl, ⟨by decide, ?_⟩, Or.inr ⟨rfl, by decide, by decide⟩, ?_, by simp [RuntimeState.init]⟩
    · intro reg hreg
      simp only [RuntimeState.init, List.mem_cons, List.not_mem_nil, or_false] at hreg
      rcases hreg with rfl | rfl <;> simp [StaticEnv.init]
    · intro reg hreg
      simp only [StaticEnv.init, List.mem_cons, List.not_mem_nil, or_false] at hreg
      rcases hreg with rfl | rfl <;> simp [StaticEnv.init]
  · intro p hp; simp [StaticEnv.init] at hp
  · refine ⟨by simp [RuntimeState.init], by simp [StaticEnv.init], by simp [RuntimeState.init, topDefers],
      by simp [StaticEnv.init], by simp [RuntimeState.init, topErrDefers], ?_⟩
    simp [StaticEnv.init, RuntimeState.init, sumDefers, sumErrDefers]

/-- End-to-end Phase 2 memory & resource safety theorem: for every program
accepted by `checkProgram`, for every runtime branch/error bitmask `flag`,
evaluation never triggers any of the seven faults — across arbitrary region
depth, independent sibling region roots, arbitrary hierarchical field paths,
and arbitrary loop iteration counts. -/
theorem program_sound (s : Stmt) (flag : Nat) {Γ' : StaticEnv}
    (hOk : checkProgram s = .ok Γ') :
    ∀ f, evalProgram flag s ≠ .fault f := by
  unfold checkProgram at hOk
  cases hCheck : check StaticEnv.init s with
  | error e => simp [hCheck] at hOk
  | ok Γ =>
    simp only [hCheck] at hOk
    have hSafe := check_sound flag s init_rel hCheck
    unfold evalProgram
    cases hEv : eval flag RuntimeState.init s with
    | fault flt => simp [hEv, SafeOutcome] at hSafe
    | returned σr => intro f h; cases h
    | errored σe => intro f h; cases h
    | ok σ =>
      simp only [hEv, SafeOutcome] at hSafe
      rcases hSafe with ⟨hDiv, hRel, _, _, _, _⟩
      simp only [hDiv, Bool.false_eq_true, ↓reduceIte] at hOk
      cases hStep : stepResource Γ .normalExit with
      | error e => simp [hStep] at hOk
      | ok _ =>
        rcases stepResource_ok hStep with ⟨hAllow, _⟩
        have hRet11 : (1, 1) = σ.retReg := by
          have hRR := hRel.regsOk.2.2.2.1
          have hΓR : Γ.retReg = (1, 1) := (check_preserves_regs s hCheck).2.2.2
          rw [hRR, hΓR]
        rcases exitFunctionNormal_safe hRel hRet11 hAllow with ⟨σr, hRet⟩
        intro f h
        dsimp at h
        rw [hRet] at h
        cases h

/-! ## Fixture generation for compiler replay (static check + Wasm runtime) -/

/-- Shorthand hierarchical places matching the rendered `Outer { left: Inner { x, y }, right: Inner { x, y } }`. -/
def pBox : Place := .field []
def pLeft : Place := .field [0]
def pRight : Place := .field [1]
def pLeftX : Place := .field [0, 0]
def pLeftY : Place := .field [0, 1]
def pRightX : Place := .field [1, 0]

def Place.token : Place → String
  | .letBuf => "let_buf"
  | .field [] => "box"
  | .field [0] => "box.left"
  | .field [1] => "box.right"
  | .field [0, 0] => "box.left.x"
  | .field [0, 1] => "box.left.y"
  | .field [1, 0] => "box.right.x"
  | .field [1, 1] => "box.right.y"
  | .field _ => "box.left.x"
  | .regBuf d r => "reg " ++ toString d ++ " " ++ toString r

def CheckErr.name : CheckErr → String
  | .immutableWrite => "ImmutableWrite"
  | .frozenWrite => "FrozenWrite"
  | .aliasedBorrow => "AliasedBorrow"
  | .regionEscape => "RegionEscape"
  | .outOfScopePlace => "OutOfScopePlace"
  | .useAfterConsume => "UseAfterConsume"
  | .deferProtected => "DeferProtected"
  | .doubleCleanup => "DoubleCleanup"
  | .resourceLeak => "ResourceLeak"
  | .loopConsume => "LoopConsume"
  | .branchMismatch => "BranchMismatch"
  | .resourceInRegion => "ResourceInRegion"

def optNatTok : Option Nat → String
  | none => "_"
  | some k => toString k

def optNatListTok (xs : List (Option Nat)) : String :=
  if xs.isEmpty then "-" else String.intercalate "," (xs.map optNatTok)

def regTagTok (t : RegTag) : String :=
  toString t.1 ++ ":" ++ toString t.2

def regTagListTok (xs : List RegTag) : String :=
  if xs.isEmpty then "-" else String.intercalate "," (xs.map regTagTok)

def Stmt.toTokens : Stmt → List String
  | .skip => []
  | .seq s1 s2 => s1.toTokens ++ s2.toTokens
  | .block body => ["block"] ++ body.toTokens ++ ["end"]
  | .regionChild pr body => ["region_child " ++ toString pr] ++ body.toTokens ++ ["end"]
  | .regionFresh body => ["region_fresh"] ++ body.toTokens ++ ["end"]
  | .withMut p body => ["with_mut " ++ p.token] ++ body.toTokens ++ ["end"]
  | .takeView p => ["take_view " ++ p.token]
  | .readView p => ["read_view " ++ p.token]
  | .mutate p => ["mutate " ++ p.token]
  | .callExcl p1 p2 => ["call_excl " ++ p1.token ++ "," ++ p2.token]
  | .callReadMut p1 p2 => ["call_read_mut " ++ p1.token ++ "," ++ p2.token]
  | .storeReg src dst =>
    ["store_reg " ++ toString src.1 ++ " " ++ toString src.2 ++ " " ++ toString dst.1 ++ " " ++ toString dst.2]
  | .callFn sig body regArgs varArgs moveArgs retDst =>
    let retDstTok := match retDst with | none => "-" | some d => regTagTok d
    let header :=
      "call_fn " ++ toString sig.regArity ++ " " ++
      optNatListTok sig.varBinds ++ " " ++
      optNatListTok sig.moveBinds ++ " " ++
      optNatTok sig.retBind ++ " " ++
      regTagListTok regArgs ++ " " ++
      regTagListTok varArgs ++ " " ++
      regTagListTok moveArgs ++ " " ++
      retDstTok
    [header] ++ body.toTokens ++ ["end"]
  | .useRes => ["use_res"]
  | .closeRes => ["close_res"]
  | .deferClose => ["defer_close"]
  | .errDeferClose => ["errdefer_close"]
  | .storeResInRegion => ["store_res_in_region"]
  | .tryOp b => ["try " ++ toString b]
  | .ifElse b t e => ["if " ++ toString b] ++ t.toTokens ++ ["else"] ++ e.toTokens ++ ["end"]
  | .loop n body => ["loop " ++ toString n] ++ body.toTokens ++ ["end"]
  | .ret val => ["ret " ++ toString val.1 ++ " " ++ toString val.2]

def seqList : List Stmt → Stmt
  | [] => .skip
  | [s] => s
  | s :: ss => .seq s (seqList ss)

def evalTrace (flag : Nat) (s : Stmt) : List Int :=
  match evalProgram flag s with
  | .returned σ => σ.trace
  | .errored σ => σ.trace
  | _ => []

structure FixtureCase where
  name : String
  stmt : Stmt

def FixtureCase.json (c : FixtureCase) : Json :=
  let (expectErr, runs) :=
    match checkProgram c.stmt with
    | .error e => (e.name, [])
    | .ok _ =>
      let flags := [0, 1, 2, 3]
      ("", flags.map fun f =>
        Json.mkObj [("flag", toJson f), ("trace", toJson (evalTrace f c.stmt))])
  Json.mkObj [
    ("name", toJson c.name),
    ("prog", toJson c.stmt.toTokens),
    ("expect_err", toJson expectErr),
    ("runs", Json.arr runs.toArray)]

/-- Curated Phase 2 boundary suite: multi-root regions (`r1` vs `r2`, child &
fresh sibling regions, `-> T in r1`), hierarchical field-path overlap & disjoint
siblings (`box` / `box.left` / `box.left.x` / `box.left.y` / `box.right.x`),
lexical freeze, linear resources, `defer` / `errdefer` retirement, branches,
and loops. -/
def curatedCases : List FixtureCase := [
  -- Accepted: deep multi-root region nesting (child of r1 + child of r2 + fresh backing)
  { name := "region_depth3_child_ok"
    stmt := seqList [
      .deferClose,
      .regionChild 1 (seqList [
        .mutate (.regBuf 2 1),
        .regionChild 1 (seqList [
          .mutate (.regBuf 3 1),
          .takeView (.regBuf 3 1),
          .readView (.regBuf 3 1)
        ]),
        .takeView (.regBuf 2 1),
        .readView (.regBuf 2 1)
      ]),
      .useRes
    ] },
  { name := "region_fresh_sibling_ok"
    stmt := seqList [
      .deferClose,
      .regionFresh (seqList [
        .mutate (.regBuf 2 3),
        .storeReg (2, 3) (2, 3),
        .storeReg (1, 1) (1, 1),
        .storeReg (1, 2) (1, 2)
      ]),
      .useRes
    ] },
  { name := "region_depth4_mixed_roots_ok"
    stmt := seqList [
      .regionChild 1 (.regionChild 2 (.regionFresh (seqList [
        .mutate (.regBuf 4 3),
        .storeReg (1, 2) (3, 2),
        .storeReg (1, 1) (2, 1)
      ]))),
      .closeRes
    ] },
  -- Accepted: hierarchical disjoint field paths (nested siblings x vs y, left vs right)
  { name := "field_path_disjoint_siblings_ok"
    stmt := seqList [
      .deferClose,
      .callExcl pLeftX pLeftY,
      .callReadMut pLeftX pRightX,
      .withMut pLeftX (seqList [
        .mutate pLeftY,
        .mutate pRightX,
        .takeView pLeftY,
        .readView pLeftY
      ]),
      .mutate pLeftX
    ] },
  { name := "field_path_view_disjoint_mutate_ok"
    stmt := seqList [
      .deferClose,
      .takeView pLeftX,
      .mutate pLeftY,
      .mutate pRightX,
      .readView pLeftX
    ] },
  -- Accepted: lexical freeze released at block exit, then mutated
  { name := "lexical_freeze_block_release"
    stmt := seqList [
      .deferClose,
      .block (seqList [.takeView pLeftX, .readView pLeftX]),
      .mutate pLeftX,
      .useRes
    ] },
  -- Accepted: immutable view does not freeze mutable fields
  { name := "immutable_view_ok"
    stmt := seqList [
      .takeView .letBuf,
      .readView .letBuf,
      .mutate pLeftX,
      .closeRes
    ] },
  -- Accepted: errdefer protects try, then retired by closeRes before second try
  { name := "errdefer_retire_on_consume"
    stmt := seqList [
      .errDeferClose,
      .useRes,
      .tryOp 0,
      .closeRes,
      .tryOp 1
    ] },
  { name := "errdefer_inner_block_expires"
    stmt := seqList [
      .block (seqList [.errDeferClose, .tryOp 0]),
      .useRes,
      .closeRes
    ] },
  { name := "defer_inner_block_closes"
    stmt := seqList [
      .block (seqList [.deferClose, .useRes]),
      .mutate pLeftX
    ] },
  { name := "if_both_consume"
    stmt := seqList [
      .ifElse 0 (seqList [.useRes, .closeRes]) (seqList [.closeRes]),
      .mutate pLeftX
    ] },
  { name := "if_one_diverges_with_defer"
    stmt := seqList [
      .deferClose,
      .ifElse 0 (seqList [.useRes, .ret (1, 1)]) (seqList [.mutate pLeftX]),
      .useRes
    ] },
  { name := "if_diverge_asymmetric_consume"
    stmt := seqList [
      .ifElse 0 (seqList [.closeRes, .ret (1, 1)]) (seqList [.useRes]),
      .closeRes
    ] },
  { name := "loop_zero_turns"
    stmt := seqList [
      .deferClose,
      .loop 0 (seqList [.useRes, .mutate pLeftX])
    ] },
  { name := "loop_three_turns_scoped_view"
    stmt := seqList [
      .deferClose,
      .loop 3 (seqList [
        .block (seqList [.takeView pLeftX, .readView pLeftX]),
        .mutate pLeftX,
        .useRes
      ])
    ] },
  { name := "nested_loop_with_region_and_try"
    stmt := seqList [
      .deferClose,
      .loop 2 (seqList [
        .regionChild 1 (seqList [
          .loop 2 (seqList [.mutate (.regBuf 2 1), .tryOp 0, .useRes])
        ])
      ])
    ] },
  -- Rejected: multi-root & depth region escapes
  { name := "reject_region_escape_wrong_param_ret"
    stmt := seqList [.deferClose, .ret (1, 2)] },
  { name := "reject_region_escape_wrong_root_store"
    stmt := seqList [.deferClose, .storeReg (1, 2) (1, 1)] },
  { name := "reject_region_escape_fresh_store_outer"
    stmt := seqList [.deferClose, .regionFresh (.storeReg (2, 3) (1, 1))] },
  { name := "reject_region_escape_fresh_ret"
    stmt := seqList [.deferClose, .regionFresh (.ret (2, 3))] },
  { name := "reject_region_escape_child_store_d2"
    stmt := seqList [.deferClose, .regionChild 1 (.storeReg (2, 1) (1, 1))] },
  { name := "reject_region_escape_child_store_d3"
    stmt := seqList [.deferClose, .regionChild 1 (.regionChild 1 (.storeReg (3, 1) (1, 1)))] },
  { name := "reject_region_escape_child_ret_d2"
    stmt := seqList [.deferClose, .regionChild 1 (.ret (2, 1))] },
  { name := "reject_region_escape_cross_root_child"
    stmt := seqList [.deferClose, .regionChild 2 (.storeReg (1, 1) (2, 2))] },
  -- Rejected: hierarchical field-path overlap (parent vs child, ancestor freeze)
  { name := "reject_field_overlap_call_excl_parent_child"
    stmt := seqList [.deferClose, .callExcl pLeft pLeftX] },
  { name := "reject_field_overlap_call_excl_root_leaf"
    stmt := seqList [.deferClose, .callExcl pBox pLeftX] },
  { name := "reject_field_overlap_call_read_mut_parent_child"
    stmt := seqList [.deferClose, .callReadMut pLeft pLeftX] },
  { name := "reject_field_overlap_with_mut_parent_mutate_child"
    stmt := seqList [.deferClose, .withMut pLeft (.mutate pLeftX)] },
  { name := "reject_field_overlap_with_mut_child_view_child"
    stmt := seqList [.deferClose, .withMut pLeftX (.takeView pLeftX)] },
  { name := "reject_frozen_child_mutate_child"
    stmt := seqList [.deferClose, .takeView pLeftX, .readView pLeftX, .mutate pLeftX] },
  { name := "reject_frozen_in_loop"
    stmt := seqList [.deferClose, .takeView pLeftX, .loop 2 (seqList [.readView pLeftX, .mutate pLeftX])] },
  -- Rejected: immutable write
  { name := "reject_immutable_mutate"
    stmt := seqList [.deferClose, .mutate .letBuf] },
  -- Rejected: MVS aliasing on same place
  { name := "reject_alias_call_excl"
    stmt := seqList [.deferClose, .callExcl pLeftX pLeftX] },
  { name := "reject_alias_call_read_mut"
    stmt := seqList [.deferClose, .callReadMut pLeftX pLeftX] },
  -- Accepted: interprocedural calls (multi-region `in`, 1-region, 0-region, `-> T in r2`)
  { name := "accept_call_multi_in_r0"
    stmt := seqList [.deferClose, .regionChild 1 (
      .callFn { regArity := 2, varBinds := [some 0], moveBinds := [], retBind := none }
        (seqList [.deferClose, .storeReg (1, 1) (1, 1)])
        [(1, 1), (2, 1)] [(1, 1)] [] none)] },
  { name := "accept_call_one_var_same"
    stmt := seqList [.deferClose, .regionChild 1 (
      .callFn { regArity := 1, varBinds := [some 0], moveBinds := [], retBind := none }
        (seqList [.deferClose, .storeReg (1, 1) (1, 1)])
        [(2, 1)] [(2, 1)] [] none)] },
  { name := "accept_call_zero_stash_same"
    stmt := seqList [.deferClose,
      .callFn { regArity := 0, varBinds := [none], moveBinds := [some 0], retBind := none }
        (seqList [.deferClose, .storeReg (1, 1) (1, 1)])
        [] [(1, 1)] [(1, 1)] none] },
  { name := "accept_call_multi_ret_r1"
    stmt := seqList [.deferClose, .regionChild 1 (
      .callFn { regArity := 2, varBinds := [], moveBinds := [], retBind := some 1 }
        (seqList [.deferClose, .ret (1, 2)])
        [(1, 1), (2, 1)] [] [] (some (2, 1)))] },
  -- Rejected: interprocedural region escapes (Holes A, B1, B2, E)
  { name := "reject_call_hole_a_unannotated_multi"
    stmt := seqList [.deferClose, .regionChild 1 (
      .callFn { regArity := 2, varBinds := [none], moveBinds := [], retBind := none }
        (seqList [.deferClose, .storeReg (1, 2) (1, 3)])
        [(1, 1), (2, 1)] [(1, 1)] [] none)] },
  { name := "reject_call_hole_a_wrong_in_multi"
    stmt := seqList [.deferClose, .regionChild 1 (
      .callFn { regArity := 2, varBinds := [some 0], moveBinds := [], retBind := none }
        (seqList [.deferClose, .storeReg (1, 2) (1, 1)])
        [(1, 1), (2, 1)] [(1, 1)] [] none)] },
  { name := "reject_call_hole_b1_var_inner"
    stmt := seqList [.deferClose, .regionChild 1 (
      .callFn { regArity := 1, varBinds := [some 0], moveBinds := [], retBind := none }
        (seqList [.deferClose, .storeReg (1, 1) (1, 1)])
        [(2, 1)] [(1, 1)] [] none)] },
  { name := "reject_call_hole_b1_pop_launder"
    stmt := seqList [.deferClose, .regionChild 1 (
      .callFn { regArity := 1, varBinds := [some 0], moveBinds := [], retBind := none }
        (seqList [.deferClose, .storeReg (1, 1) (1, 1)])
        [(1, 1)] [(2, 1)] [] none)] },
  { name := "reject_call_hole_b1_move_launder"
    stmt := seqList [.deferClose, .regionChild 1 (
      .callFn { regArity := 1, varBinds := [], moveBinds := [some 0], retBind := some 0 }
        (seqList [.deferClose, .ret (1, 1)])
        [(1, 1)] [] [(2, 1)] (some (1, 1)))] },
  { name := "reject_call_hole_b2_zero_stash"
    stmt := seqList [.deferClose, .regionChild 1 (
      .callFn { regArity := 0, varBinds := [none], moveBinds := [some 0], retBind := none }
        (seqList [.deferClose, .storeReg (1, 1) (1, 1)])
        [] [(1, 1)] [(2, 1)] none)] },
  { name := "reject_call_hole_e_ret_in_r2"
    stmt := seqList [.deferClose, .regionChild 1 (
      .callFn { regArity := 2, varBinds := [], moveBinds := [], retBind := some 1 }
        (seqList [.deferClose, .ret (1, 2)])
        [(1, 1), (2, 1)] [] [] (some (1, 1)))] },
  -- Rejected: linear resource errors
  { name := "reject_resource_leak_exit"
    stmt := seqList [.useRes] },
  { name := "reject_resource_leak_try"
    stmt := seqList [.tryOp 0, .closeRes] },
  { name := "reject_resource_leak_errdefer_normal_exit"
    stmt := seqList [.errDeferClose, .tryOp 0] },
  { name := "reject_use_after_consume"
    stmt := seqList [.closeRes, .useRes] },
  { name := "reject_double_close"
    stmt := seqList [.closeRes, .closeRes] },
  { name := "reject_defer_protected_consume"
    stmt := seqList [.deferClose, .closeRes] },
  { name := "reject_double_defer"
    stmt := seqList [.deferClose, .deferClose] },
  { name := "reject_defer_then_errdefer"
    stmt := seqList [.deferClose, .errDeferClose] },
  { name := "reject_errdefer_then_defer"
    stmt := seqList [.errDeferClose, .deferClose] },
  { name := "reject_loop_consume"
    stmt := seqList [.loop 2 .closeRes] },
  { name := "reject_loop_defer_consume"
    stmt := seqList [.loop 2 .deferClose] },
  { name := "reject_branch_mismatch"
    stmt := seqList [.ifElse 0 .closeRes .useRes] },
  { name := "reject_resource_in_region"
    stmt := seqList [.deferClose, .storeResInRegion] }
]

def genMutPlace (rng : StdGen) (liveRegs : List RegTag) : Place × StdGen :=
  let (k, rng) := randNat rng 0 3
  if k == 0 then (pLeftX, rng)
  else if k == 1 then (pLeftY, rng)
  else if k == 2 then (pRightX, rng)
  else
    match liveRegs with
    | (d, r) :: _ => if d ≥ 2 then (.regBuf d r, rng) else (pLeftX, rng)
    | [] => (pLeftX, rng)

def genSafeBody (fuel : Nat) (curDepth nextRoot : Nat) (liveRegs : List RegTag)
    (allowRes : Bool) (rng : StdGen) : Stmt × StdGen :=
  match fuel with
  | 0 => (.skip, rng)
  | f + 1 =>
    let (kind, rng) := randNat rng 0 11
    if kind == 0 then
      let (p, rng) := genMutPlace rng liveRegs
      (.mutate p, rng)
    else if kind == 1 then
      let (p, rng) := genMutPlace rng liveRegs
      (.block (seqList [.takeView p, .readView p]), rng)
    else if kind == 2 then
      (.callExcl pLeftX pLeftY, rng)
    else if kind == 3 then
      (.callReadMut pLeftX pRightX, rng)
    else if kind == 4 then
      let (pr, rng) := randNat rng 1 2
      let live' := (curDepth + 1, pr) :: liveRegs
      let (b, rng) := genSafeBody f (curDepth + 1) nextRoot live' allowRes rng
      (.regionChild pr b, rng)
    else if kind == 5 then
      let live' := (curDepth + 1, nextRoot) :: liveRegs
      let (b, rng) := genSafeBody f (curDepth + 1) (nextRoot + 1) live' allowRes rng
      (.regionFresh b, rng)
    else if kind == 6 then
      let (b1, rng) := genSafeBody f curDepth nextRoot liveRegs allowRes rng
      let (b2, rng) := genSafeBody f curDepth nextRoot liveRegs allowRes rng
      (.seq b1 b2, rng)
    else if kind == 7 then
      let (bit, rng) := randNat rng 0 1
      let (t, rng) := genSafeBody f curDepth nextRoot liveRegs allowRes rng
      let (e, rng) := genSafeBody f curDepth nextRoot liveRegs allowRes rng
      (.ifElse bit t e, rng)
    else if kind == 8 then
      let (iters, rng) := randNat rng 0 2
      let (b, rng) := genSafeBody f curDepth nextRoot liveRegs allowRes rng
      (.loop iters b, rng)
    else if kind == 9 && allowRes then
      let (bit, rng) := randNat rng 0 1
      (.seq .useRes (.tryOp bit), rng)
    else if kind == 10 then
      (.withMut pLeftX (seqList [.mutate pLeftY, .storeReg (1, 1) (1, 1)]), rng)
    else
      (.storeReg (1, 1) (1, 1), rng)

def genAcceptedProgram (seed : Nat) : FixtureCase :=
  let rng := mkStdGen seed
  let (mode, rng) := randNat rng 0 2
  let (body, rng) := genSafeBody 2 1 3 [(1, 1), (1, 2)] (mode ≠ 2) rng
  let stmt :=
    if mode == 0 then
      seqList [.deferClose, body, .useRes]
    else if mode == 1 then
      let (bit, _) := randNat rng 0 1
      seqList [.errDeferClose, body, .tryOp bit, .closeRes]
    else
      seqList [body, .closeRes]
  { name := "gen_ok_" ++ toString seed, stmt }

def genFaultyProgram (seed : Nat) : FixtureCase :=
  let rng := mkStdGen (seed + 20000)
  let (kind, rng) := randNat rng 0 11
  let (body, rng) := genSafeBody 1 1 3 [(1, 1), (1, 2)] false rng
  let stmt :=
    if kind == 0 then
      seqList [.deferClose, .regionFresh (.storeReg (2, 3) (1, 1))]
    else if kind == 1 then
      seqList [.deferClose, .ret (1, 2)]
    else if kind == 2 then
      seqList [.deferClose, .storeReg (1, 2) (1, 1)]
    else if kind == 3 then
      seqList [.deferClose, .callExcl pLeft pLeftX]
    else if kind == 4 then
      seqList [.deferClose, .withMut pLeft (seqList [body, .mutate pLeftX])]
    else if kind == 5 then
      let (p, _) := genMutPlace rng [(1, 1), (1, 2)]
      seqList [.deferClose, .takeView p, body, .mutate p]
    else if kind == 6 then
      seqList [.deferClose, body, .callExcl pLeftX pLeftX]
    else if kind == 7 then
      seqList [body, .tryOp 0, .closeRes]
    else if kind == 8 then
      seqList [.deferClose, body, .closeRes]
    else if kind == 9 then
      seqList [.errDeferClose, body, .deferClose]
    else if kind == 10 then
      seqList [body, .ifElse 0 .closeRes .skip]
    else
      seqList [body, .loop 2 .closeRes]
  { name := "gen_err_" ++ toString seed, stmt }

def allCases : List FixtureCase :=
  curatedCases ++
  (List.range 40).map (fun i => genAcceptedProgram (i + 1)) ++
  (List.range 24).map (fun i => genFaultyProgram (i + 1))

def main : IO Unit := do
  let cases := allCases
  IO.println "{\"note\": \"Generated by lean --run spec/CoreSafety.lean\", \"cases\": ["
  for c in cases, i in [0:cases.length] do
    let tail := if i + 1 < cases.length then "," else ""
    IO.println ("  " ++ c.json.compress ++ tail)
  IO.println "]}"

end Core

def main : IO Unit := Core.main
