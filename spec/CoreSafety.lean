import Lean
/-!
# Kizu Core Memory Safety Specification

This file combines two verification layers for Kizu's memory safety:

1. **Machine-extracted compiler decision tables** (`BorrowTable`, `ResourceTable`):
   generated directly from `compiler::ownership_model` via
   `spec/ownership_machine.kizu` and `scripts/machine-lean/main.kizu`, and kept in
   sync on every `just selfhost` by `scripts/check-sources.sh`.
2. **Arbitrary-depth Core soundness proof** (`Core`):
   a structured core language with arbitrary region nesting depth, lexical freeze,
   MVS exclusive access (`with var`, disjoint mutable arguments), linear
   resources, `defer` / `errdefer` (including retirement on consume), branches,
   and arbitrary-iteration loops. The static checker `Core.check` calls the
   extracted `BorrowTable.post` and `ResourceTable.post` directly, and
   `Core.program_sound` proves that no accepted program can ever trigger any of
   the seven memory/resource safety faults.

Running `lean --run spec/CoreSafety.lean` emits a checked-in JSON fixture of
programs, predicted static diagnostics, and expected runtime traces for
accepted cases, which `compiler/src/core_safety_mbt_test.kizu` replays against
the real Kizu type/ownership checker and Wasm (WASI) backend.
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

namespace Core

/-! ## Core language syntax -/

/-- Places live either in the function frame (depth 1) or in an active child
region at arbitrary depth `d ≥ 1`. -/
inductive Place
  | letBuf
  | fieldA
  | fieldB
  | regBuf (d : Nat)
deriving Repr, DecidableEq

def Place.isMut : Place → Bool
  | .letBuf => false
  | _ => true

def Place.depth : Place → Nat
  | .letBuf => 1
  | .fieldA => 1
  | .fieldB => 1
  | .regBuf d => d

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

/-- Structured statements supporting arbitrary region/block/loop/branch nesting. -/
inductive Stmt
  | skip
  | seq (s1 s2 : Stmt)
  | block (body : Stmt)
  | regionBlk (body : Stmt)
  | withMut (p : Place) (body : Stmt)
  | takeView (p : Place)
  | readView (p : Place)
  | mutate (p : Place)
  | callExcl (p1 p2 : Place)
  | callReadMut (p1 p2 : Place)
  | storeReg (srcDepth : Nat)
  | useRes
  | closeRes
  | deferClose
  | errDeferClose
  | storeResInRegion
  | tryOp (bit : Nat)
  | ifElse (bit : Nat) (t e : Stmt)
  | loop (iters : Nat) (body : Stmt)
  | ret (valDepth : Nat)
deriving Repr, DecidableEq

/-! ## Static checker (executable, backed by the extracted tables) -/

structure StaticEnv where
  regDepth : Nat
  frozen : List Place
  locked : List Place
  views : List Place
  resState : ResourceTable.ResourceState
  scopeHasDefer : Bool
  scopeHasErrDefer : Bool
  diverged : Bool
deriving Repr, DecidableEq

def StaticEnv.init : StaticEnv :=
  { regDepth := 1
    frozen := []
    locked := []
    views := []
    resState := .live
    scopeHasDefer := false
    scopeHasErrDefer := false
    diverged := false }

def placeInScope (Γ : StaticEnv) (p : Place) : Bool :=
  1 ≤ p.depth && p.depth ≤ Γ.regDepth

/-- Maps a place's freeze/lock status into the compiler's extracted `BorrowState`. -/
def placeBorrowState (Γ : StaticEnv) (p : Place) : BorrowTable.BorrowState :=
  if p ∈ Γ.locked then .wholeMut
  else if p ∈ Γ.frozen then .wholeShared
  else .free

def checkPlaceWrite (Γ : StaticEnv) (p : Place) : Except CheckErr Unit :=
  if !placeInScope Γ p then .error .outOfScopePlace
  else if !p.isMut then .error .immutableWrite
  else
    match (BorrowTable.post (placeBorrowState Γ p) .wholeMut).2 with
    | .allowed => .ok ()
    | .rejectWholeSharedForMut => .error .frozenWrite
    | _ => .error .aliasedBorrow

def checkPlaceRead (Γ : StaticEnv) (p : Place) : Except CheckErr Unit :=
  if !placeInScope Γ p then .error .outOfScopePlace
  else
    match (BorrowTable.post (placeBorrowState Γ p) .wholeShared).2 with
    | .allowed => .ok ()
    | _ => .error .aliasedBorrow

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

/-- Applies the end-of-block effect of any `defer` / `errdefer` registered directly
in that block, restoring outer scope tracking. -/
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
    | .regionBlk body =>
      let inner := { Γ with
        regDepth := Γ.regDepth + 1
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
          if p1 = p2 then .error .aliasedBorrow
          else .ok Γ
    | .callReadMut p1 p2 =>
      match checkPlaceRead Γ p1 with
      | .error e => .error e
      | .ok () =>
        match checkPlaceWrite Γ p2 with
        | .error e => .error e
        | .ok () =>
          if p1 = p2 then .error .aliasedBorrow
          else .ok Γ
    | .storeReg srcDepth =>
      if srcDepth < 1 || srcDepth > Γ.regDepth then .error .outOfScopePlace
      else if srcDepth > 1 then .error .regionEscape
      else .ok Γ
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
    | .ret valDepth =>
      if valDepth < 1 || valDepth > Γ.regDepth then .error .outOfScopePlace
      else if valDepth > 1 then .error .regionEscape
      else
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
  regDepth : Nat
  outerStored : List Nat
  placeGen : Place → Nat
  views : List (List (Place × Nat))
  locked : List Place
  resAlive : Bool
  frames : List CleanupFrame
  trace : List Int

def RuntimeState.init : RuntimeState :=
  { regDepth := 1
    outerStored := []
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

def bumpGen (gen : Place → Nat) (p : Place) : Place → Nat :=
  fun q => if q = p then gen q + 1 else gen q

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

def checkOuterStored (maxDepth : Nat) (ds : List Nat) : Bool :=
  ds.all (fun d => d ≤ maxDepth)

def exitFrameRuntime (σ : RuntimeState) (newRegDepth : Nat) (newLocked : List Place) : Outcome :=
  match σ.frames with
  | [] => .fault .doubleResourceClose
  | f :: rest =>
    if !checkOuterStored newRegDepth σ.outerStored then
      .fault .regionEscape
    else
      match runCloses f.defers σ.resAlive σ.trace with
      | .error flt => .fault flt
      | .ok (alive', tr') =>
        .ok { σ with
          regDepth := newRegDepth
          views := σ.views.tail
          locked := newLocked
          resAlive := alive'
          frames := rest
          trace := tr' }

def exitFunctionNormal (valDepth : Nat) (σ : RuntimeState) : Outcome :=
  if valDepth > 1 then .fault .regionEscape
  else if !checkOuterStored 1 σ.outerStored then .fault .regionEscape
  else
    match runCloses (sumDefers σ.frames) σ.resAlive σ.trace with
    | .error flt => .fault flt
    | .ok (alive', tr') =>
      if alive' then .fault .resourceLeak
      else .returned { σ with resAlive := false, trace := tr' ++ [0] }

def exitFunctionError (σ : RuntimeState) : Outcome :=
  if !checkOuterStored 1 σ.outerStored then .fault .regionEscape
  else
    match runCloses (sumDefers σ.frames) σ.resAlive σ.trace with
    | .error flt => .fault flt
    | .ok (alive1, tr1) =>
      -- Retired errdefers do not run when the resource was already consumed.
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
      match exitFrameRuntime st1 st.regDepth st.locked with
      | .ok st2 => evalLoop runTurn n st2
      | other => other
    | other => other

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
    | .ok σ1 => exitFrameRuntime σ1 σ.regDepth σ.locked
    | other => other
  | .regionBlk body =>
    let σIn := { σ with
      regDepth := σ.regDepth + 1
      views := [] :: σ.views
      frames := { defers := 0, errDefers := 0 } :: σ.frames }
    match eval flag σIn body with
    | .ok σ1 => exitFrameRuntime σ1 σ.regDepth σ.locked
    | other => other
  | .withMut p body =>
    if p.depth < 1 || p.depth > σ.regDepth then .fault .useAfterFree
    else if p ∈ σ.locked then .fault .aliasedMutation
    else
      let σIn := { σ with
        views := [] :: σ.views
        locked := p :: σ.locked
        frames := { defers := 0, errDefers := 0 } :: σ.frames }
      match eval flag σIn body with
      | .ok σ1 => exitFrameRuntime σ1 σ.regDepth σ.locked
      | other => other
  | .takeView p =>
    if p.depth < 1 || p.depth > σ.regDepth then .fault .useAfterFree
    else if p ∈ σ.locked then .fault .aliasedMutation
    else .ok { σ with views := pushView (p, σ.placeGen p) σ.views }
  | .readView p =>
    if p.depth < 1 || p.depth > σ.regDepth then .fault .danglingView
    else
      match lookupView p σ.views with
      | none => .fault .danglingView
      | some g =>
        if g = σ.placeGen p then .ok { σ with trace := σ.trace ++ [2] }
        else .fault .danglingView
  | .mutate p =>
    if p.depth < 1 || p.depth > σ.regDepth then .fault .useAfterFree
    else if p ∈ σ.locked then .fault .aliasedMutation
    else .ok { σ with placeGen := bumpGen σ.placeGen p, trace := σ.trace ++ [3] }
  | .callExcl p1 p2 =>
    if p1.depth < 1 || p1.depth > σ.regDepth || p2.depth < 1 || p2.depth > σ.regDepth then
      .fault .useAfterFree
    else if p1 = p2 || p1 ∈ σ.locked || p2 ∈ σ.locked then
      .fault .aliasedMutation
    else
      let gen1 := bumpGen σ.placeGen p1
      let gen2 := bumpGen gen1 p2
      .ok { σ with placeGen := gen2, trace := σ.trace ++ [4] }
  | .callReadMut p1 p2 =>
    if p1.depth < 1 || p1.depth > σ.regDepth || p2.depth < 1 || p2.depth > σ.regDepth then
      .fault .useAfterFree
    else if p1 = p2 || p1 ∈ σ.locked || p2 ∈ σ.locked then
      .fault .aliasedMutation
    else
      .ok { σ with placeGen := bumpGen σ.placeGen p2, trace := σ.trace ++ [5] }
  | .storeReg srcDepth =>
    if srcDepth < 1 || srcDepth > σ.regDepth then .fault .useAfterFree
    else .ok { σ with outerStored := srcDepth :: σ.outerStored }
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
    | .ok σ1 => exitFrameRuntime σ1 σ.regDepth σ.locked
    | other => other
  | .loop iters body =>
    evalLoop (fun st => eval flag st body) iters σ
  | .ret valDepth =>
    exitFunctionNormal valDepth σ
termination_by s => sizeOf s

def evalProgram (flag : Nat) (s : Stmt) : Outcome :=
  match eval flag RuntimeState.init s with
  | .ok σ => exitFunctionNormal 1 σ
  | other => other

/-! ## Simulation relation and soundness proof (arbitrary depth & loop count) -/

/-- Resource/cleanup invariant linking `ResourceTable.ResourceState` to runtime
liveness and cleanup frame counts across arbitrarily nested scopes. -/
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

/-- View invariant: every statically tracked view is live in `σ.views` with an
up-to-date generation, and every mutable view is lexically frozen in `Γ`. -/
def ViewsInv (Γ : StaticEnv) (σ : RuntimeState) : Prop :=
  ∀ p, p ∈ Γ.views →
    1 ≤ p.depth ∧ p.depth ≤ σ.regDepth ∧
    lookupView p σ.views = some (σ.placeGen p) ∧
    (p.isMut = true → p ∈ Γ.frozen)

/-- Full static-to-runtime simulation invariant. -/
structure Rel (Γ : StaticEnv) (σ : RuntimeState) : Prop where
  depthEq : σ.regDepth = Γ.regDepth
  depthPos : 1 ≤ Γ.regDepth
  outerSafe : checkOuterStored 1 σ.outerStored = true
  lockedSub : ∀ p, p ∈ σ.locked → p ∈ Γ.locked
  viewsOk : ViewsInv Γ σ
  resOk : ResInv Γ σ
  notDiverged : Γ.diverged = false

/-- Post-condition of evaluating a checked statement: never faults, preserves
`Rel` on normal continuation, preserves frozen/immutable generations, and keeps
the outer frame and view stacks intact. -/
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

theorem checkOuterStored_mono {a b : Nat} {ds : List Nat}
    (hab : a ≤ b) (h : checkOuterStored a ds = true) :
    checkOuterStored b ds = true := by
  simp only [checkOuterStored, List.all_eq_true, decide_eq_true_eq] at h ⊢
  intro d hd
  have := h d hd
  omega

theorem checkPlaceWrite_ok {Γ : StaticEnv} {p : Place}
    (h : checkPlaceWrite Γ p = .ok ()) :
    1 ≤ p.depth ∧ p.depth ≤ Γ.regDepth ∧ p.isMut = true ∧
    p ∉ Γ.locked ∧ p ∉ Γ.frozen := by
  unfold checkPlaceWrite at h
  cases hScope : placeInScope Γ p
  · simp [hScope] at h
  · cases hMut : p.isMut
    · simp [hScope, hMut] at h
    · simp only [hScope, hMut, Bool.not_true, Bool.false_eq_true, ↓reduceIte] at h
      have hDepth : 1 ≤ p.depth ∧ p.depth ≤ Γ.regDepth := by
        simpa [placeInScope, Bool.and_eq_true, decide_eq_true_eq] using hScope
      unfold placeBorrowState at h
      by_cases hL : p ∈ Γ.locked
      · simp [hL, BorrowTable.post] at h
      · by_cases hF : p ∈ Γ.frozen
        · simp [hL, hF, BorrowTable.post] at h
        · exact ⟨hDepth.1, hDepth.2, rfl, hL, hF⟩

theorem checkPlaceRead_ok {Γ : StaticEnv} {p : Place}
    (h : checkPlaceRead Γ p = .ok ()) :
    1 ≤ p.depth ∧ p.depth ≤ Γ.regDepth ∧ p ∉ Γ.locked := by
  unfold checkPlaceRead at h
  cases hScope : placeInScope Γ p
  · simp [hScope] at h
  · simp only [hScope, Bool.not_true, Bool.false_eq_true, ↓reduceIte] at h
    have hDepth : 1 ≤ p.depth ∧ p.depth ≤ Γ.regDepth := by
      simpa [placeInScope, Bool.and_eq_true, decide_eq_true_eq] using hScope
    unfold placeBorrowState at h
    by_cases hL : p ∈ Γ.locked
    · simp [hL, BorrowTable.post] at h
    · exact ⟨hDepth.1, hDepth.2, hL⟩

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

theorem tail_pushView (v : Place × Nat) {vss : List (List (Place × Nat))}
    (hne : vss ≠ []) :
    (pushView v vss).tail = vss.tail := by
  cases vss with
  | nil => exact absurd rfl hne
  | cons _ _ => rfl

theorem tail_addTopDefer {fs : List CleanupFrame} (hne : fs ≠ []) :
    (addTopDefer fs).tail = fs.tail := by
  cases fs with
  | nil => exact absurd rfl hne
  | cons _ _ => rfl

theorem tail_addTopErrDefer {fs : List CleanupFrame} (hne : fs ≠ []) :
    (addTopErrDefer fs).tail = fs.tail := by
  cases fs with
  | nil => exact absurd rfl hne
  | cons _ _ => rfl

theorem bumpGen_ne {gen : Place → Nat} {p q : Place} (hne : q ≠ p) :
    bumpGen gen p q = gen q := by
  simp [bumpGen, hne]

theorem exitFunctionNormal_safe {Γ : StaticEnv} {σ : RuntimeState} {valDepth : Nat}
    (hRel : Rel Γ σ)
    (hDepth : valDepth ≤ 1)
    (hExit : (ResourceTable.post Γ.resState .normalExit).2 = .allowed) :
    ∃ σ', exitFunctionNormal valDepth σ = .returned σ' := by
  have hHandled := ResourceTable.normal_exit_requires_handled Γ.resState hExit
  have hOut : checkOuterStored 1 σ.outerStored = true := hRel.outerSafe
  have hRes := hRel.resOk.2.2.2.2.2
  have hGt : ¬(valDepth > 1) := by omega
  rcases hHandled with h | h | h
  · rw [h] at hRes; rcases hRes with ⟨hAlive, hDef, _⟩
    simp only [exitFunctionNormal, hGt, hOut, Bool.not_true, Bool.false_eq_true, ↓reduceIte, hDef, runCloses, hAlive]
    exact ⟨_, rfl⟩
  · rw [h] at hRes; rcases hRes with ⟨hAlive, hDef, _⟩
    simp only [exitFunctionNormal, hGt, hOut, Bool.not_true, Bool.false_eq_true, ↓reduceIte, hDef, runCloses, hAlive]
    exact ⟨_, rfl⟩
  · rw [h] at hRes; rcases hRes with ⟨hAlive, hDef, _⟩
    simp only [exitFunctionNormal, hGt, hOut, Bool.not_true, Bool.false_eq_true, ↓reduceIte, hDef, runCloses, hAlive]
    exact ⟨_, rfl⟩

theorem exitFunctionError_safe {Γ : StaticEnv} {σ : RuntimeState}
    (hRel : Rel Γ σ)
    (hExit : (ResourceTable.post Γ.resState .tryErrorExit).2 = .allowed) :
    ∃ σ', exitFunctionError σ = .errored σ' := by
  have hHandled := ResourceTable.error_exit_requires_handled Γ.resState hExit
  have hOut : checkOuterStored 1 σ.outerStored = true := hRel.outerSafe
  have hRes := hRel.resOk.2.2.2.2.2
  rcases hHandled with h | h | h | h
  · rw [h] at hRes; rcases hRes with ⟨hAlive, hDef, _⟩
    simp only [exitFunctionError, hOut, Bool.not_true, Bool.false_eq_true, ↓reduceIte, hDef, runCloses, hAlive]
    exact ⟨_, rfl⟩
  · rw [h] at hRes; rcases hRes with ⟨hAlive, hDef, hErr⟩
    simp only [exitFunctionError, hOut, Bool.not_true, Bool.false_eq_true, ↓reduceIte, hDef, hErr, runCloses, hAlive]
    exact ⟨_, rfl⟩
  · rw [h] at hRes; rcases hRes with ⟨hAlive, hDef, _⟩
    simp only [exitFunctionError, hOut, Bool.not_true, Bool.false_eq_true, ↓reduceIte, hDef, runCloses, hAlive]
    exact ⟨_, rfl⟩
  · rw [h] at hRes; rcases hRes with ⟨hAlive, hDef, _⟩
    simp only [exitFunctionError, hOut, Bool.not_true, Bool.false_eq_true, ↓reduceIte, hDef, runCloses, hAlive]
    exact ⟨_, rfl⟩

theorem pushFrame_resInv {Γ : StaticEnv} {σ : RuntimeState}
    (hRes : ResInv Γ σ) :
    ResInv { Γ with scopeHasDefer := false, scopeHasErrDefer := false }
      { σ with frames := { defers := 0, errDefers := 0 } :: σ.frames } := by
  rcases hRes with ⟨_, _, _, _, _, hMatch⟩
  refine ⟨by simp, by simp, by simp [topDefers], by simp, by simp [topErrDefers], ?_⟩
  cases hState : Γ.resState <;> simp [hState, sumDefers, sumErrDefers] at hMatch ⊢ <;> exact hMatch

theorem pushFrame_rel {Γ : StaticEnv} {σ : RuntimeState}
    (hRel : Rel Γ σ) (extraDepth : Nat) (extraLocked : List Place) :
    Rel { Γ with
      regDepth := Γ.regDepth + extraDepth
      locked := extraLocked ++ Γ.locked
      scopeHasDefer := false
      scopeHasErrDefer := false }
    { σ with
      regDepth := σ.regDepth + extraDepth
      views := [] :: σ.views
      locked := extraLocked ++ σ.locked
      frames := { defers := 0, errDefers := 0 } :: σ.frames } := by
  refine ⟨?_, ?_, hRel.outerSafe, ?_, ?_, ?_, hRel.notDiverged⟩
  · simp [hRel.depthEq]
  · dsimp; have := hRel.depthPos; omega
  · intro p hp
    simp only [List.mem_append] at hp ⊢
    rcases hp with h | h
    · exact Or.inl h
    · exact Or.inr (hRel.lockedSub p h)
  · intro p hp
    rcases hRel.viewsOk p hp with ⟨h1, h2, h3, h4⟩
    refine ⟨h1, ?_, by simp [lookupView, h3], h4⟩
    dsimp; omega
  · exact pushFrame_resInv hRel.resOk

theorem exitScope_safe
    {ΓOuter ΓInnerOut ΓFinal : StaticEnv} {σOuter σInnerOut : RuntimeState}
    (hOuterRel : Rel ΓOuter σOuter)
    (hInnerRel : Rel ΓInnerOut σInnerOut)
    (hExitStatic : exitScopeStatic ΓOuter ΓInnerOut = .ok ΓFinal)
    (hViewsTail : σInnerOut.views.tail = σOuter.views)
    (hFramesTail : σInnerOut.frames.tail = σOuter.frames)
    (hGenPres : ∀ p, (p ∈ ΓOuter.frozen ∨ p.isMut = false) → σInnerOut.placeGen p = σOuter.placeGen p) :
    SafeOutcome ΓOuter ΓFinal σOuter (exitFrameRuntime σInnerOut σOuter.regDepth σOuter.locked) := by
  have hInnerDiv : ΓInnerOut.diverged = false := hInnerRel.notDiverged
  cases hFrames : σInnerOut.frames with
  | nil => exact absurd hFrames hInnerRel.resOk.1
  | cons top rest =>
    have hRestEq : rest = σOuter.frames := by
      simpa [hFrames] using hFramesTail
    have hOutDepth : checkOuterStored σOuter.regDepth σInnerOut.outerStored = true :=
      checkOuterStored_mono (by rw [hOuterRel.depthEq]; exact hOuterRel.depthPos) hInnerRel.outerSafe
    have hTopD := hInnerRel.resOk.2.1
    have hTopD0 := hInnerRel.resOk.2.2.1
    have hTopE := hInnerRel.resOk.2.2.2.1
    have hTopE0 := hInnerRel.resOk.2.2.2.2.1
    have hInnerMatch := hInnerRel.resOk.2.2.2.2.2
    have hOuterRes := hOuterRel.resOk
    have mkViews : ∀ (st : RuntimeState),
        st.regDepth = σOuter.regDepth →
        st.views = σOuter.views →
        st.placeGen = σInnerOut.placeGen →
        ViewsInv ΓOuter st := by
      intro st hd hv hg p hp
      rcases hOuterRel.viewsOk p hp with ⟨hp1, hp2, hp3, hp4⟩
      have hGenEq : σInnerOut.placeGen p = σOuter.placeGen p := by
        cases hMut : p.isMut
        · exact hGenPres p (Or.inr hMut)
        · exact hGenPres p (Or.inl (hp4 hMut))
      exact ⟨hp1, by rw [hd]; exact hp2, by rw [hv, hg, hGenEq]; exact hp3, hp4⟩
    unfold exitScopeStatic at hExitStatic
    simp only [hInnerDiv, Bool.false_eq_true, ↓reduceIte] at hExitStatic
    cases hSD : ΓInnerOut.scopeHasDefer
    · have htd0 : top.defers = 0 := by simpa [hFrames, topDefers] using hTopD0 hSD
      simp only [hSD, Bool.false_eq_true, ↓reduceIte] at hExitStatic
      cases hSE : ΓInnerOut.scopeHasErrDefer
      · have hte0 : top.errDefers = 0 := by simpa [hFrames, topErrDefers] using hTopE0 hSE
        simp only [hSE, Bool.false_eq_true, ↓reduceIte, Except.ok.injEq] at hExitStatic
        subst hExitStatic
        simp only [exitFrameRuntime, hFrames, hOutDepth, Bool.not_true, Bool.false_eq_true,
          ↓reduceIte, htd0, runCloses, hRestEq, SafeOutcome]
        refine ⟨trivial, ?_, fun _ h => h, hGenPres, by simp [hViewsTail], by simp⟩
        refine ⟨hOuterRel.depthEq, hOuterRel.depthPos, hInnerRel.outerSafe, hOuterRel.lockedSub,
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
          simp only [exitFrameRuntime, hFrames, hOutDepth, Bool.not_true, Bool.false_eq_true,
            ↓reduceIte, htd0, runCloses, hRestEq, SafeOutcome]
          refine ⟨trivial, ?_, fun _ h => h, hGenPres, by simp [hViewsTail], by simp⟩
          refine ⟨hOuterRel.depthEq, hOuterRel.depthPos, hInnerRel.outerSafe, hOuterRel.lockedSub,
            mkViews _ rfl hViewsTail rfl, ?_, rfl⟩
          refine ⟨hOuterRes.1, hOuterRes.2.1, hOuterRes.2.2.1, hOuterRes.2.2.2.1, hOuterRes.2.2.2.2.1, ?_⟩
          exact ⟨hInnerMatch.1, hRestD, hRestE⟩
        · simp [hSt] at hExitStatic
        · simp only [hSt, Except.ok.injEq] at hExitStatic
          subst hExitStatic
          simp only [hSt, hFrames, hRestEq, sumDefers, sumErrDefers, htd0, hte1] at hInnerMatch
          have hRestD : sumDefers σOuter.frames = 0 := by omega
          have hRestE : sumErrDefers σOuter.frames = 0 := by omega
          simp only [exitFrameRuntime, hFrames, hOutDepth, Bool.not_true, Bool.false_eq_true,
            ↓reduceIte, htd0, runCloses, hRestEq, SafeOutcome]
          refine ⟨trivial, ?_, fun _ h => h, hGenPres, by simp [hViewsTail], by simp⟩
          refine ⟨hOuterRel.depthEq, hOuterRel.depthPos, hInnerRel.outerSafe, hOuterRel.lockedSub,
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
        simp only [exitFrameRuntime, hFrames, hOutDepth, Bool.not_true, Bool.false_eq_true,
          ↓reduceIte, htd1, runCloses, hInnerMatch.1, hRestEq, SafeOutcome]
        refine ⟨trivial, ?_, fun _ h => h, hGenPres, by simp [hViewsTail], by simp⟩
        refine ⟨hOuterRel.depthEq, hOuterRel.depthPos, hInnerRel.outerSafe, hOuterRel.lockedSub,
          mkViews _ rfl hViewsTail rfl, ?_, rfl⟩
        refine ⟨hOuterRes.1, hOuterRes.2.1, hOuterRes.2.2.1, hOuterRes.2.2.2.1, hOuterRes.2.2.2.2.1, ?_⟩
        exact ⟨rfl, hRestD, hRestE⟩
      · simp [hSt, ResourceTable.post] at hExitStatic
      · simp [hSt, ResourceTable.post] at hExitStatic
      · simp [hSt, ResourceTable.post] at hExitStatic
      · simp [hSt, ResourceTable.post] at hExitStatic

theorem exitScope_preserves_shape {outer inner out : StaticEnv}
    (h : exitScopeStatic outer inner = .ok out) (hDiv : out.diverged = false) :
    out.regDepth = outer.regDepth ∧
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
        subst h; exact ⟨rfl, rfl, rfl, rfl, rfl, rfl⟩
    · split at h
      · cases hSt : inner.resState <;> simp [hSt] at h
        · subst h; exact ⟨rfl, rfl, rfl, rfl, rfl, rfl⟩
        · subst h; exact ⟨rfl, rfl, rfl, rfl, rfl, rfl⟩
      · cases h; exact ⟨rfl, rfl, rfl, rfl, rfl, rfl⟩

/-! ### Main soundness theorem (by structural induction on `Stmt` and `Nat` for loops) -/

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
        simpa [ΓIn, hRel.notDiverged] using pushFrame_rel hRel 0 []
      have hSafe1 := ih hRelIn h1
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
        exact exitScope_safe hRel hRel1 hOk hVT1 hFT1 hGen1
  | regionBlk body ih =>
    intro Γ Γ' σ hRel hOk
    simp only [check, hRel.notDiverged, Bool.false_eq_true, ↓reduceIte] at hOk
    let ΓIn := { Γ with
      regDepth := Γ.regDepth + 1
      scopeHasDefer := false
      scopeHasErrDefer := false
      diverged := false }
    cases h1 : check ΓIn body with
    | error e => simp [ΓIn, h1] at hOk
    | ok Γ1 =>
      simp only [ΓIn, h1] at hOk
      have hRelIn : Rel ΓIn { σ with
          regDepth := σ.regDepth + 1
          views := [] :: σ.views
          frames := { defers := 0, errDefers := 0 } :: σ.frames } := by
        simpa [ΓIn, hRel.notDiverged] using pushFrame_rel hRel 1 []
      have hSafe1 := ih hRelIn h1
      simp only [eval]
      cases hEv1 : eval flag { σ with
          regDepth := σ.regDepth + 1
          views := [] :: σ.views
          frames := { defers := 0, errDefers := 0 } :: σ.frames } body with
      | fault f => simp [hEv1, SafeOutcome] at hSafe1
      | returned σr => simp [SafeOutcome]
      | errored σe => simp [SafeOutcome]
      | ok σ1 =>
        simp only [hEv1, SafeOutcome] at hSafe1
        rcases hSafe1 with ⟨_, hRel1, _, hGen1, hVT1, hFT1⟩
        exact exitScope_safe hRel hRel1 hOk hVT1 hFT1 hGen1
  | withMut p body ih =>
    intro Γ Γ' σ hRel hOk
    simp only [check, hRel.notDiverged, Bool.false_eq_true, ↓reduceIte] at hOk
    cases hW : checkPlaceWrite Γ p with
    | error e => simp [hW] at hOk
    | ok u =>
      cases u
      simp only [hW] at hOk
      rcases checkPlaceWrite_ok hW with ⟨hD1, hD2, _, hNotL, _⟩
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
          simpa [ΓIn, hRel.notDiverged] using pushFrame_rel hRel 0 [p]
        have hSafe1 := ih hRelIn h1
        have hNoDepthErr : (p.depth < 1 || p.depth > σ.regDepth) = false := by
          rw [hRel.depthEq]; simp; omega
        have hNotLRun : p ∉ σ.locked := fun hm => hNotL (hRel.lockedSub p hm)
        simp only [eval, hNoDepthErr, Bool.false_eq_true, ↓reduceIte, hNotLRun]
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
          exact exitScope_safe hRel hRel1 hOk hVT1 hFT1 hGen1
  | takeView p =>
    intro Γ Γ' σ hRel hOk
    simp only [check, hRel.notDiverged, Bool.false_eq_true, ↓reduceIte] at hOk
    cases hR : checkPlaceRead Γ p with
    | error e => simp [hR] at hOk
    | ok u =>
      cases u
      simp only [hR, Except.ok.injEq] at hOk
      subst hOk
      rcases checkPlaceRead_ok hR with ⟨hD1, hD2, hNotL⟩
      have hNoDepthErr : (p.depth < 1 || p.depth > σ.regDepth) = false := by
        rw [hRel.depthEq]; simp; omega
      have hNotLRun : p ∉ σ.locked := fun hm => hNotL (hRel.lockedSub p hm)
      have hTailEq : (pushView (p, σ.placeGen p) σ.views).tail = σ.views.tail := by
        cases σ.views with
        | nil => rfl
        | cons _ _ => rfl
      rw [eval]; simp only [hNoDepthErr, Bool.false_eq_true, ↓reduceIte, hNotLRun]
      unfold SafeOutcome; dsimp
      refine ⟨rfl, ?_, ?_, fun _ _ => rfl, hTailEq, rfl⟩
      · refine ⟨hRel.depthEq, hRel.depthPos, hRel.outerSafe, hRel.lockedSub, ?_, hRel.resOk, rfl⟩
        intro q hq
        simp only [List.mem_cons] at hq
        rcases hq with rfl | hqOld
        · refine ⟨hD1, by rw [hRel.depthEq]; exact hD2, lookupView_pushView_self q _ _, ?_⟩
          intro hMut; simp [hMut]
        · rcases hRel.viewsOk q hqOld with ⟨hq1, hq2, hq3, hq4⟩
          by_cases hEq : q = p
          · subst hEq
            refine ⟨hq1, hq2, lookupView_pushView_self q _ _, ?_⟩
            intro hMut; simp [hMut]
          · refine ⟨hq1, hq2, by rw [lookupView_pushView_ne hEq]; exact hq3, ?_⟩
            intro hMut
            have := hq4 hMut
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
        rcases hRel.viewsOk p hMem with ⟨hD1, hD2, hLookup, _⟩
        have hNoDepthErr : (p.depth < 1 || p.depth > σ.regDepth) = false := by
          simp; omega
        rw [eval]; simp only [hNoDepthErr, Bool.false_eq_true, ↓reduceIte, hLookup]
        unfold SafeOutcome; dsimp
        exact ⟨hRel.notDiverged,
          ⟨hRel.depthEq, hRel.depthPos, hRel.outerSafe, hRel.lockedSub, hRel.viewsOk, hRel.resOk, hRel.notDiverged⟩,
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
      rcases checkPlaceWrite_ok hW with ⟨hD1, hD2, hMut, hNotL, hNotF⟩
      have hNoDepthErr : (p.depth < 1 || p.depth > σ.regDepth) = false := by
        rw [hRel.depthEq]; simp; omega
      have hNotLRun : p ∉ σ.locked := fun hm => hNotL (hRel.lockedSub p hm)
      have hGenPres : ∀ q, (q ∈ Γ.frozen ∨ q.isMut = false) → bumpGen σ.placeGen p q = σ.placeGen q := by
        intro q hq
        have hne : q ≠ p := by
          intro heq; subst heq
          rcases hq with hf | him
          · exact hNotF hf
          · rw [hMut] at him; cases him
        exact bumpGen_ne hne
      rw [eval]; simp only [hNoDepthErr, Bool.false_eq_true, ↓reduceIte, hNotLRun]
      unfold SafeOutcome; dsimp
      refine ⟨hRel.notDiverged, ?_, fun _ h => h, hGenPres, rfl, rfl⟩
      refine ⟨hRel.depthEq, hRel.depthPos, hRel.outerSafe, hRel.lockedSub, ?_, hRel.resOk, hRel.notDiverged⟩
      intro q hq
      rcases hRel.viewsOk q hq with ⟨hq1, hq2, hq3, hq4⟩
      have hEq : bumpGen σ.placeGen p q = σ.placeGen q := by
        cases hqm : q.isMut
        · exact hGenPres q (Or.inr hqm)
        · exact hGenPres q (Or.inl (hq4 hqm))
      exact ⟨hq1, hq2, by dsimp; rw [hEq]; exact hq3, hq4⟩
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
        by_cases hEq12 : p1 = p2
        · subst hEq12; simp [hW1] at hOk
        · simp only [hW1, hW2, hEq12, ↓reduceIte, Except.ok.injEq] at hOk
          subst hOk
          rcases checkPlaceWrite_ok hW1 with ⟨h1D1, h1D2, h1Mut, h1NotL, h1NotF⟩
          rcases checkPlaceWrite_ok hW2 with ⟨h2D1, h2D2, h2Mut, h2NotL, h2NotF⟩
          have hNoDepthErr : (p1.depth < 1 || p1.depth > σ.regDepth || p2.depth < 1 || p2.depth > σ.regDepth) = false := by
            rw [hRel.depthEq]; simp; omega
          have hNotL1 : p1 ∉ σ.locked := fun hm => h1NotL (hRel.lockedSub p1 hm)
          have hNotL2 : p2 ∉ σ.locked := fun hm => h2NotL (hRel.lockedSub p2 hm)
          have hNoAlias : (decide (p1 = p2) || decide (p1 ∈ σ.locked) || decide (p2 ∈ σ.locked)) = false := by
            simp [hEq12, hNotL1, hNotL2]
          have hGenPres : ∀ q, (q ∈ Γ.frozen ∨ q.isMut = false) →
              bumpGen (bumpGen σ.placeGen p1) p2 q = σ.placeGen q := by
            intro q hq
            have hne1 : q ≠ p1 := by
              intro h; subst h; rcases hq with hf | him
              · exact h1NotF hf
              · rw [h1Mut] at him; cases him
            have hne2 : q ≠ p2 := by
              intro h; subst h; rcases hq with hf | him
              · exact h2NotF hf
              · rw [h2Mut] at him; cases him
            rw [bumpGen_ne hne2, bumpGen_ne hne1]
          rw [eval]; simp only [hNoDepthErr, hNoAlias, Bool.false_eq_true, ↓reduceIte]
          unfold SafeOutcome; dsimp
          refine ⟨hRel.notDiverged, ?_, fun _ h => h, hGenPres, rfl, rfl⟩
          refine ⟨hRel.depthEq, hRel.depthPos, hRel.outerSafe, hRel.lockedSub, ?_, hRel.resOk, hRel.notDiverged⟩
          intro q hq
          rcases hRel.viewsOk q hq with ⟨hq1, hq2, hq3, hq4⟩
          have hEq : bumpGen (bumpGen σ.placeGen p1) p2 q = σ.placeGen q := by
            cases hqm : q.isMut
            · exact hGenPres q (Or.inr hqm)
            · exact hGenPres q (Or.inl (hq4 hqm))
          exact ⟨hq1, hq2, by dsimp; rw [hEq]; exact hq3, hq4⟩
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
        by_cases hEq12 : p1 = p2
        · subst hEq12; simp [hR1, hW2] at hOk
        · simp only [hR1, hW2, hEq12, ↓reduceIte, Except.ok.injEq] at hOk
          subst hOk
          rcases checkPlaceRead_ok hR1 with ⟨h1D1, h1D2, h1NotL⟩
          rcases checkPlaceWrite_ok hW2 with ⟨h2D1, h2D2, h2Mut, h2NotL, h2NotF⟩
          have hNoDepthErr : (p1.depth < 1 || p1.depth > σ.regDepth || p2.depth < 1 || p2.depth > σ.regDepth) = false := by
            rw [hRel.depthEq]; simp; omega
          have hNotL1 : p1 ∉ σ.locked := fun hm => h1NotL (hRel.lockedSub p1 hm)
          have hNotL2 : p2 ∉ σ.locked := fun hm => h2NotL (hRel.lockedSub p2 hm)
          have hNoAlias : (decide (p1 = p2) || decide (p1 ∈ σ.locked) || decide (p2 ∈ σ.locked)) = false := by
            simp [hEq12, hNotL1, hNotL2]
          have hGenPres : ∀ q, (q ∈ Γ.frozen ∨ q.isMut = false) → bumpGen σ.placeGen p2 q = σ.placeGen q := by
            intro q hq
            have hne2 : q ≠ p2 := by
              intro h; subst h; rcases hq with hf | him
              · exact h2NotF hf
              · rw [h2Mut] at him; cases him
            exact bumpGen_ne hne2
          rw [eval]; simp only [hNoDepthErr, hNoAlias, Bool.false_eq_true, ↓reduceIte]
          unfold SafeOutcome; dsimp
          refine ⟨hRel.notDiverged, ?_, fun _ h => h, hGenPres, rfl, rfl⟩
          refine ⟨hRel.depthEq, hRel.depthPos, hRel.outerSafe, hRel.lockedSub, ?_, hRel.resOk, hRel.notDiverged⟩
          intro q hq
          rcases hRel.viewsOk q hq with ⟨hq1, hq2, hq3, hq4⟩
          have hEq : bumpGen σ.placeGen p2 q = σ.placeGen q := by
            cases hqm : q.isMut
            · exact hGenPres q (Or.inr hqm)
            · exact hGenPres q (Or.inl (hq4 hqm))
          exact ⟨hq1, hq2, by dsimp; rw [hEq]; exact hq3, hq4⟩
  | storeReg srcDepth =>
    intro Γ Γ' σ hRel hOk
    simp only [check, hRel.notDiverged, Bool.false_eq_true, ↓reduceIte] at hOk
    split at hOk
    · cases hOk
    · split at hOk
      · cases hOk
      · cases hOk
        rename_i hNotOut hNotGt
        have hRngRun : (srcDepth < 1 || srcDepth > σ.regDepth) = false := by
          rw [hRel.depthEq]
          cases h : (srcDepth < 1 || srcDepth > Γ.regDepth)
          · rfl
          · exact absurd h hNotOut
        have hOut' : checkOuterStored 1 (srcDepth :: σ.outerStored) = true := by
          have hPrev := hRel.outerSafe
          unfold checkOuterStored at hPrev ⊢
          simp [hPrev]; omega
        rw [eval]; simp only [hRngRun, Bool.false_eq_true, ↓reduceIte]
        unfold SafeOutcome; dsimp
        exact ⟨hRel.notDiverged,
          ⟨hRel.depthEq, hRel.depthPos, hOut', hRel.lockedSub, hRel.viewsOk, hRel.resOk, hRel.notDiverged⟩,
          fun _ h => h, fun _ _ => rfl, rfl, rfl⟩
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
        refine ⟨hRel.depthEq, hRel.depthPos, hRel.outerSafe, hRel.lockedSub, hRel.viewsOk,
          ⟨hRes.1, hRes.2.1, hRes.2.2.1, hRes.2.2.2.1, hRes.2.2.2.2.1, ?_⟩, rfl⟩
        dsimp; exact ⟨rfl, hMatch.2.1, hMatch.2.2⟩
      · subst hNext; rw [hSt] at hMatch; dsimp at hMatch
        have hAlive : σ.resAlive = true := hMatch.1
        rw [eval]; simp only [hAlive, ↓reduceIte]; unfold SafeOutcome; dsimp
        refine ⟨rfl, ?_, fun _ h => h, fun _ _ => rfl, rfl, rfl⟩
        refine ⟨hRel.depthEq, hRel.depthPos, hRel.outerSafe, hRel.lockedSub, hRel.viewsOk,
          ⟨hRes.1, hRes.2.1, hRes.2.2.1, hRes.2.2.2.1, hRes.2.2.2.2.1, ?_⟩, rfl⟩
        dsimp; exact ⟨rfl, hMatch.2.1, hMatch.2.2⟩
      · subst hNext; rw [hSt] at hMatch; dsimp at hMatch
        have hAlive : σ.resAlive = true := hMatch.1
        rw [eval]; simp only [hAlive, ↓reduceIte]; unfold SafeOutcome; dsimp
        refine ⟨rfl, ?_, fun _ h => h, fun _ _ => rfl, rfl, rfl⟩
        refine ⟨hRel.depthEq, hRel.depthPos, hRel.outerSafe, hRel.lockedSub, hRel.viewsOk,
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
          ⟨hRel.depthEq, hRel.depthPos, hRel.outerSafe, hRel.lockedSub, hRel.viewsOk,
            ⟨hRes.1, hRes.2.1, hRes.2.2.1, hRes.2.2.2.1, hRes.2.2.2.2.1, ⟨rfl, hDef, hErr⟩⟩, rfl⟩,
          fun _ h => h, fun _ _ => rfl, rfl, rfl⟩
      · subst hNext; rw [hSt] at hMatch
        rcases hMatch with ⟨hAlive, hDef, hErr⟩
        rw [eval]; simp only [hAlive, ↓reduceIte]; unfold SafeOutcome; dsimp
        exact ⟨rfl,
          ⟨hRel.depthEq, hRel.depthPos, hRel.outerSafe, hRel.lockedSub, hRel.viewsOk,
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
        refine ⟨hRel.depthEq, hRel.depthPos, hRel.outerSafe, hRel.lockedSub, hRel.viewsOk, ?_, rfl⟩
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
        refine ⟨hRel.depthEq, hRel.depthPos, hRel.outerSafe, hRel.lockedSub, hRel.viewsOk, ?_, rfl⟩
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
              simpa [branchIn, hRel.notDiverged] using pushFrame_rel hRel 0 []
            rw [eval]
            cases hBit : bitSet flag b
            · simp only [Bool.false_eq_true, ↓reduceIte]
              have hSafeE := ihe hRelIn hE0
              cases hEvE : eval flag { σ with
                  views := [] :: σ.views
                  frames := { defers := 0, errDefers := 0 } :: σ.frames } e with
              | fault f => simp [hEvE, SafeOutcome] at hSafeE
              | returned σr => simp [SafeOutcome]
              | errored σe => simp [SafeOutcome]
              | ok σ1 =>
                simp only [hEvE, SafeOutcome] at hSafeE
                rcases hSafeE with ⟨_, hRel1, _, hGen1, hVT1, hFT1⟩
                have hEx := exitScope_safe hRel hRel1 hE hVT1 hFT1 hGen1
                cases hExE : exitFrameRuntime σ1 σ.regDepth σ.locked with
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
                        rcases hShape with ⟨rfl, rfl, rfl, rfl, rfl, rfl⟩
                        simp [hEDiv]
                      · simp [hAgree] at hOk
                    · simp only [hTDiv, hEDiv, Bool.and_false, Bool.false_eq_true, ↓reduceIte,
                        Except.ok.injEq] at hOk
                      exact hOk.symm
                  subst hFinalEq
                  exact ⟨hEDiv, hRel2, hFroz2, hGen2, hVT2, hFT2⟩
            · simp only [↓reduceIte]
              have hSafeT := iht hRelIn hT0
              cases hEvT : eval flag { σ with
                  views := [] :: σ.views
                  frames := { defers := 0, errDefers := 0 } :: σ.frames } t with
              | fault f => simp [hEvT, SafeOutcome] at hSafeT
              | returned σr => simp [SafeOutcome]
              | errored σe => simp [SafeOutcome]
              | ok σ1 =>
                simp only [hEvT, SafeOutcome] at hSafeT
                rcases hSafeT with ⟨_, hRel1, _, hGen1, hVT1, hFT1⟩
                have hEx := exitScope_safe hRel hRel1 hT hVT1 hFT1 hGen1
                cases hExT : exitFrameRuntime σ1 σ.regDepth σ.locked with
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
                        rcases hShape with ⟨rfl, rfl, rfl, rfl, rfl, rfl⟩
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
            rcases hBShape with ⟨rfl, rfl, rfl, rfl, rfl, rfl⟩
            rw [hBDiv, hBRes, hGD]
          rw [hBeq] at hB
          -- Induction on arbitrary iteration count `iters : Nat`.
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
                simpa [bodyIn, hR.notDiverged] using pushFrame_rel hR 0 []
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
                have hEx := exitScope_safe hR hRel1 hB hVT1 hFT1 hGen1
                cases hExB : exitFrameRuntime st1 st.regDepth st.locked with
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
  | ret valDepth =>
    intro Γ Γ' σ hRel hOk
    simp only [check, hRel.notDiverged, Bool.false_eq_true, ↓reduceIte] at hOk
    split at hOk
    · cases hOk
    · split at hOk
      · cases hOk
      · rename_i _ hNotGt
        cases hStep : stepResource Γ .normalExit with
        | error err => simp [hStep] at hOk
        | ok _ =>
          rcases stepResource_ok hStep with ⟨hAllow, _⟩
          have hLe : valDepth ≤ 1 := by omega
          rcases exitFunctionNormal_safe hRel hLe hAllow with ⟨σr, hRet⟩
          rw [eval, hRet]; simp [SafeOutcome]

theorem init_rel : Rel StaticEnv.init RuntimeState.init := by
  refine ⟨rfl, by decide, by decide, fun _ h => h, ?_, ?_, rfl⟩
  · intro p hp; simp [StaticEnv.init] at hp
  · refine ⟨by simp [RuntimeState.init], by simp [StaticEnv.init], by simp [RuntimeState.init, topDefers],
      by simp [StaticEnv.init], by simp [RuntimeState.init, topErrDefers], ?_⟩
    simp [StaticEnv.init, RuntimeState.init, sumDefers, sumErrDefers]

/-- End-to-end memory & resource safety theorem: for every program accepted by
`checkProgram`, for every runtime branch/error bitmask `flag`, evaluation never
triggers any of the seven faults (no use-after-free, no region escape, no
dangling view, no aliased mutation, no resource leak, no double close, no
resource in region). -/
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
        rcases exitFunctionNormal_safe hRel (Nat.le_refl 1) hAllow with ⟨σr, hRet⟩
        intro f h
        dsimp at h
        rw [hRet] at h
        cases h

/-! ## Fixture generation for compiler replay (static check + Wasm runtime) -/

def Place.token : Place → String
  | .letBuf => "let_buf"
  | .fieldA => "field_a"
  | .fieldB => "field_b"
  | .regBuf d => "reg " ++ toString d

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

def Stmt.toTokens : Stmt → List String
  | .skip => []
  | .seq s1 s2 => s1.toTokens ++ s2.toTokens
  | .block body => ["block"] ++ body.toTokens ++ ["end"]
  | .regionBlk body => ["region"] ++ body.toTokens ++ ["end"]
  | .withMut p body => ["with_mut " ++ p.token] ++ body.toTokens ++ ["end"]
  | .takeView p => ["take_view " ++ p.token]
  | .readView p => ["read_view " ++ p.token]
  | .mutate p => ["mutate " ++ p.token]
  | .callExcl p1 p2 => ["call_excl " ++ p1.token ++ "," ++ p2.token]
  | .callReadMut p1 p2 => ["call_read_mut " ++ p1.token ++ "," ++ p2.token]
  | .storeReg d => ["store_reg " ++ toString d]
  | .useRes => ["use_res"]
  | .closeRes => ["close_res"]
  | .deferClose => ["defer_close"]
  | .errDeferClose => ["errdefer_close"]
  | .storeResInRegion => ["store_res_in_region"]
  | .tryOp b => ["try " ++ toString b]
  | .ifElse b t e => ["if " ++ toString b] ++ t.toTokens ++ ["else"] ++ e.toTokens ++ ["end"]
  | .loop n body => ["loop " ++ toString n] ++ body.toTokens ++ ["end"]
  | .ret d => ["ret " ++ toString d]

def seqList : List Stmt → Stmt
  | [] => .skip
  | [s] => s
  | s :: ss => .seq s (seqList ss)

def evalTrace (flag : Nat) (s : Stmt) : List Int :=
  match evalProgram flag s with
  | .returned σ => σ.trace
  | .errored σ => σ.trace
  | _ => []

structure RunExpect where
  flag : Nat
  trace : List Int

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

/-- Curated boundary cases covering every safety rule, arbitrary region depth
(up to depth 4), arbitrary loop counts (0..3), MVS exclusivity, lexical freeze,
linear resources, `defer` / `errdefer` retirement, and all 6 `kizu_core_v1`
mutant classes. -/
def curatedCases : List FixtureCase := [
  -- Accepted: deep region nesting (depth 3 and depth 4, beyond kizu_core_v1's depth 2)
  { name := "region_depth3_ok"
    stmt := seqList [
      .deferClose,
      .regionBlk (seqList [
        .mutate (.regBuf 2),
        .regionBlk (seqList [
          .mutate (.regBuf 3),
          .takeView (.regBuf 3),
          .readView (.regBuf 3)
        ]),
        .takeView (.regBuf 2),
        .readView (.regBuf 2)
      ]),
      .useRes
    ] },
  { name := "region_depth4_ok"
    stmt := seqList [
      .regionBlk (.regionBlk (.regionBlk (seqList [
        .mutate (.regBuf 4),
        .storeReg 1
      ]))),
      .closeRes
    ] },
  -- Accepted: lexical freeze released at block exit, then mutated
  { name := "lexical_freeze_block_release"
    stmt := seqList [
      .deferClose,
      .block (seqList [.takeView .fieldA, .readView .fieldA]),
      .mutate .fieldA,
      .useRes
    ] },
  -- Accepted: immutable view does not freeze mutable fields, multiple reads ok
  { name := "immutable_view_ok"
    stmt := seqList [
      .takeView .letBuf,
      .readView .letBuf,
      .mutate .fieldA,
      .closeRes
    ] },
  -- Accepted: MVS disjoint calls and with_mut on disjoint fields
  { name := "mvs_disjoint_ok"
    stmt := seqList [
      .deferClose,
      .callExcl .fieldA .fieldB,
      .callReadMut .fieldA .fieldB,
      .withMut .fieldA (seqList [.mutate .fieldB, .useRes]),
      .mutate .fieldA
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
  -- Accepted: errdefer inside inner block expires on normal exit, then outer closeRes
  { name := "errdefer_inner_block_expires"
    stmt := seqList [
      .block (seqList [.errDeferClose, .tryOp 0]),
      .useRes,
      .closeRes
    ] },
  -- Accepted: defer inside inner block closes before outer code continues
  { name := "defer_inner_block_closes"
    stmt := seqList [
      .block (seqList [.deferClose, .useRes]),
      .mutate .fieldA
    ] },
  -- Accepted: if/else both consume
  { name := "if_both_consume"
    stmt := seqList [
      .ifElse 0 (seqList [.useRes, .closeRes]) (seqList [.closeRes]),
      .mutate .fieldA
    ] },
  -- Accepted: if then-branch returns early with defer, else falls through
  { name := "if_one_diverges_with_defer"
    stmt := seqList [
      .deferClose,
      .ifElse 0 (seqList [.useRes, .ret 1]) (seqList [.mutate .fieldA]),
      .useRes
    ] },
  -- Accepted: if then-branch consumes & returns, else leaves live and consumes after
  { name := "if_diverge_asymmetric_consume"
    stmt := seqList [
      .ifElse 0 (seqList [.closeRes, .ret 1]) (seqList [.useRes]),
      .closeRes
    ] },
  -- Accepted: loop 0, 1, 3 turns with inner block view & defer outside
  { name := "loop_zero_turns"
    stmt := seqList [
      .deferClose,
      .loop 0 (seqList [.useRes, .mutate .fieldA])
    ] },
  { name := "loop_three_turns_scoped_view"
    stmt := seqList [
      .deferClose,
      .loop 3 (seqList [
        .block (seqList [.takeView .fieldA, .readView .fieldA]),
        .mutate .fieldA,
        .useRes
      ])
    ] },
  { name := "nested_loop_with_region_and_try"
    stmt := seqList [
      .deferClose,
      .loop 2 (seqList [
        .regionBlk (seqList [
          .loop 2 (seqList [.mutate (.regBuf 2), .tryOp 0, .useRes])
        ])
      ])
    ] },
  -- Rejected: region escape via store (depth 2 and depth 3)
  { name := "reject_region_escape_store_d2"
    stmt := seqList [
      .deferClose,
      .regionBlk (.storeReg 2)
    ] },
  { name := "reject_region_escape_store_d3"
    stmt := seqList [
      .deferClose,
      .regionBlk (.regionBlk (.storeReg 3))
    ] },
  -- Rejected: region escape via return (depth 2 and depth 3)
  { name := "reject_region_escape_ret_d2"
    stmt := seqList [
      .deferClose,
      .regionBlk (.ret 2)
    ] },
  { name := "reject_region_escape_ret_d3"
    stmt := seqList [
      .deferClose,
      .regionBlk (.regionBlk (.ret 3))
    ] },
  -- Rejected: lexical freeze violations (direct mutate, in loop, in callExcl)
  { name := "reject_frozen_mutate"
    stmt := seqList [
      .deferClose,
      .takeView .fieldA,
      .readView .fieldA,
      .mutate .fieldA
    ] },
  { name := "reject_frozen_in_loop"
    stmt := seqList [
      .deferClose,
      .takeView .fieldA,
      .loop 2 (seqList [.readView .fieldA, .mutate .fieldA])
    ] },
  { name := "reject_frozen_call_read_mut"
    stmt := seqList [
      .deferClose,
      .takeView .fieldA,
      .callReadMut .fieldB .fieldA
    ] },
  -- Rejected: immutable write
  { name := "reject_immutable_mutate"
    stmt := seqList [.deferClose, .mutate .letBuf] },
  -- Rejected: MVS aliasing (callExcl, callReadMut, withMut)
  { name := "reject_alias_call_excl"
    stmt := seqList [.deferClose, .callExcl .fieldA .fieldA] },
  { name := "reject_alias_call_read_mut"
    stmt := seqList [.deferClose, .callReadMut .fieldA .fieldA] },
  { name := "reject_alias_with_mut_write"
    stmt := seqList [.deferClose, .withMut .fieldA (.mutate .fieldA)] },
  { name := "reject_alias_with_mut_view"
    stmt := seqList [.deferClose, .withMut .fieldA (.takeView .fieldA)] },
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

/-- Generates random structured programs at arbitrary depth (`depth` up to 3)
to widen coverage beyond the curated cases. -/
def genPlace (rng : StdGen) (regDepth : Nat) : Place × StdGen :=
  let maxChoice := if regDepth ≥ 2 then 2 + (regDepth - 1) else 2
  let (k, rng) := randNat rng 0 maxChoice
  let p :=
    if k == 0 then .letBuf
    else if k == 1 then .fieldA
    else if k == 2 then .fieldB
    else .regBuf (k - 1)
  (p, rng)

def genMutPlace (rng : StdGen) (regDepth : Nat) : Place × StdGen :=
  let maxChoice := if regDepth ≥ 2 then 1 + (regDepth - 1) else 1
  let (k, rng) := randNat rng 0 maxChoice
  let p :=
    if k == 0 then .fieldA
    else if k == 1 then .fieldB
    else .regBuf k
  (p, rng)

def genSafeBody (fuel : Nat) (regDepth : Nat) (allowRes : Bool) (rng : StdGen) : Stmt × StdGen :=
  match fuel with
  | 0 => (.skip, rng)
  | f + 1 =>
    let (kind, rng) := randNat rng 0 10
    if kind == 0 then
      let (p, rng) := genMutPlace rng regDepth
      (.mutate p, rng)
    else if kind == 1 then
      let (p, rng) := genPlace rng regDepth
      (.block (seqList [.takeView p, .readView p]), rng)
    else if kind == 2 then
      (.callExcl .fieldA .fieldB, rng)
    else if kind == 3 then
      (.callReadMut .fieldA .fieldB, rng)
    else if kind == 4 then
      let (b, rng) := genSafeBody f (regDepth + 1) allowRes rng
      (.regionBlk b, rng)
    else if kind == 5 then
      let (b1, rng) := genSafeBody f regDepth allowRes rng
      let (b2, rng) := genSafeBody f regDepth allowRes rng
      (.seq b1 b2, rng)
    else if kind == 6 then
      let (bit, rng) := randNat rng 0 1
      let (t, rng) := genSafeBody f regDepth allowRes rng
      let (e, rng) := genSafeBody f regDepth allowRes rng
      (.ifElse bit t e, rng)
    else if kind == 7 then
      let (iters, rng) := randNat rng 0 2
      let (b, rng) := genSafeBody f regDepth allowRes rng
      (.loop iters b, rng)
    else if kind == 8 && allowRes then
      let (bit, rng) := randNat rng 0 1
      (.seq .useRes (.tryOp bit), rng)
    else if kind == 9 then
      (.withMut .fieldA (seqList [.mutate .fieldB, .storeReg 1]), rng)
    else
      (.storeReg 1, rng)

def genAcceptedProgram (seed : Nat) : FixtureCase :=
  let rng := mkStdGen seed
  let (mode, rng) := randNat rng 0 2
  let (body, rng) := genSafeBody 2 1 (mode ≠ 2) rng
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
  let rng := mkStdGen (seed + 10000)
  let (kind, rng) := randNat rng 0 9
  let (body, rng) := genSafeBody 1 1 false rng
  let stmt :=
    if kind == 0 then
      seqList [.deferClose, .regionBlk (.regionBlk (.storeReg 3))]
    else if kind == 1 then
      seqList [.deferClose, .regionBlk (.ret 2)]
    else if kind == 2 then
      let (p, _) := genMutPlace rng 1
      seqList [.deferClose, .takeView p, body, .mutate p]
    else if kind == 3 then
      seqList [.deferClose, .withMut .fieldA (seqList [body, .mutate .fieldA])]
    else if kind == 4 then
      seqList [.deferClose, body, .callExcl .fieldA .fieldA]
    else if kind == 5 then
      seqList [body, .tryOp 0, .closeRes]
    else if kind == 6 then
      seqList [.deferClose, body, .closeRes]
    else if kind == 7 then
      seqList [.errDeferClose, body, .deferClose]
    else if kind == 8 then
      seqList [body, .ifElse 0 .closeRes .skip]
    else
      seqList [body, .loop 2 .closeRes]
  { name := "gen_err_" ++ toString seed, stmt }

def allCases : List FixtureCase :=
  curatedCases ++
  (List.range 40).map (fun i => genAcceptedProgram (i + 1)) ++
  (List.range 20).map (fun i => genFaultyProgram (i + 1))

def main : IO Unit := do
  let cases := allCases
  IO.println "{\"note\": \"Generated by lean --run spec/CoreSafety.lean\", \"cases\": ["
  for c in cases, i in [0:cases.length] do
    let tail := if i + 1 < cases.length then "," else ""
    IO.println ("  " ++ c.json.compress ++ tail)
  IO.println "]}"

end Core

def main : IO Unit := Core.main
