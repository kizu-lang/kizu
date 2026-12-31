set shell := ["sh", "-eu", "-c"]

# The compiler the recipes below run: compiler/ built by the pinned seed
# (scripts/bootstrap.sh). It has no library tree next to it, so it reads the
# checkout's.
kizu := "target/seed/stage1/bin/kizu"
export KIZU_LIB_DIR := justfile_directory() / "lib/kizu"

default:
    @just --list

# Build compiler/ with the pinned seed into target/seed/stage1/bin/kizu.
stage1:
    scripts/bootstrap.sh --stage1-only

# Run the full commit gate.
check:
    pre-commit run --all-files
    python3 compiler/tests/check_direct_linker.py {{kizu}} --packed-only
    python3 compiler/tests/check_competitive_examples.py {{kizu}}

# Install VSCode extension dependencies.
vscode-extension-install:
    cd editors/vscode && npm ci

# Compile the VSCode extension.
vscode-extension-build:
    cd editors/vscode && npm run compile

# Package the VSCode extension as a local VSIX.
vscode-extension-package:
    cd editors/vscode && npm ci && npm run compile && npm run package

# Run VSCode extension checks.
vscode-extension-check:
    cd editors/vscode && npm ci && npm run compile

# Install local git hooks.
hooks:
    pre-commit install

# Parse a Kizu file.
parse file="examples/hello.kizu": stage1
    {{kizu}} parse {{file}}

# Type, ownership, and borrow check a Kizu file.
kizu-check file="examples/hello.kizu": stage1
    {{kizu}} check {{file}}

# Check compiler, runtime, and standard library sources, or lint a target.
kizu-lint target="": stage1
    @if [ -n "{{target}}" ]; then {{kizu}} lint "{{target}}"; else scripts/check-lint.sh {{kizu}}; fi

# Print stable formatted Kizu source.
kizu-fmt file="examples/hello.kizu": stage1
    {{kizu}} fmt {{file}}

# Run a Kizu file through the native build path.
run file="examples/hello.kizu": stage1
    {{kizu}} run {{file}}

# Run a Kizu file with one prototype process argument.
run-arg file="examples/std_io_process.kizu" arg="input.kizu": stage1
    KIZU_TEST_ENV=env-ok {{kizu}} run {{file}} -- {{arg}}

# Run a single Kizu test source.
kizu-test file="examples/std_testing.kizu": stage1
    {{kizu}} test {{file}}

# Dump typed SSA IR for a Kizu file.
ir file="examples/hello.kizu": stage1
    {{kizu}} ir {{file}}

# Dump optimized typed SSA IR for a Kizu file.
ir-opt file="examples/hello.kizu": stage1
    {{kizu}} ir --opt {{file}}

# Emit WASI WebAssembly text for a Kizu file.
wasm file="examples/hello.kizu": stage1
    {{kizu}} build --target wasm32-wasi {{file}}

# Emit WASI WebAssembly text from optimized typed SSA IR.
wasm-opt file="examples/hello.kizu": stage1
    {{kizu}} build --target wasm32-wasi --opt {{file}}

# Build a native executable with the direct backend.
native file="examples/hello.kizu": stage1
    {{kizu}} build --target native {{file}}

# Build and run the default native hello artifact.
native-smoke: stage1
    {{kizu}} build --target native examples/hello.kizu
    ./target/native/hello

# Build and run Phase 2 examples with wasmtime.
wasi-smoke:
    scripts/run-wasi-smoke.sh

# Compare native default, --opt, and -g builds against WASI under Wasmtime.
difftest-wasm: stage1
    scripts/difftest-wasm.sh {{kizu}}
    scripts/difftest-generated-wasm.sh {{kizu}}

# Prove with Z3 that --opt and --opt=size keep SSA functions equivalent to the unoptimized IR; CI runs `just tv-ssa --ci --self-test`.
tv-ssa *args: stage1
    scripts/tv-ssa.sh {{kizu}} {{args}}

# Prove with Z3 that the Direct backend's register-allocated MIR and unit objects keep the optimized SSA for four triples; CI runs `just tv-direct --ci --self-test`.
tv-direct *args: stage1
    scripts/tv-direct.sh {{kizu}} {{args}}

# The gate CI and pre-push run: the pinned seed and the stage1 it builds check
# and test compiler/, then the harness and the direct --opt and debug self-rebuilds.
selfhost:
    scripts/bootstrap.sh

# Run every conformance case in examples/ and tests/behavior with
# stage1. `just selfhost` runs only the behavior part of them.
conformance: stage1
    {{kizu}} run compiler/tests/harness -- conformance {{kizu}}

# Run the commit hook checks with the seed and stage1.
selfhost-check:
    scripts/bootstrap.sh --check-only

# Show local Kizu build cache status.
cache-status: stage1
    {{kizu}} cache status

# Prune the local Kizu build cache.
cache-prune: stage1
    {{kizu}} cache prune

# Regenerate the tables of std::unicode and its conformance files from the
# Unicode version named here. Changing the version is how std::unicode moves.
unicode-tables: stage1
    mkdir -p target/ucd
    for file in UnicodeData.txt DerivedNormalizationProps.txt DerivedCoreProperties.txt NormalizationTest.txt auxiliary/GraphemeBreakProperty.txt auxiliary/GraphemeBreakTest.txt emoji/emoji-data.txt; do \
        curl -fsS -o "target/ucd/$(basename "$file")" "https://www.unicode.org/Public/18.0.0/ucd/$file"; \
    done
    {{kizu}} run scripts/unicode-tables/main.kizu -- target/ucd lib/kizu/std/src/unicode
    cp target/ucd/NormalizationTest.txt target/ucd/GraphemeBreakTest.txt tests/unicode/src/

# Regenerate every table-derived koto module spec/registry.txt lists, then check the TLS machines with koto (spec/README.md).
spec-table: stage1 && (spec-verify "tls")
    scripts/spec-tables.sh {{kizu}}

# Check the koto models in spec/suite.txt, or those of the named targets, with their witnesses and mutants (spec/README.md).
spec-verify *targets: stage1
    KIZU={{kizu}} scripts/spec-verify.sh {{targets}}

# Check the HTTP/2 connection model, witnesses, and mutants with koto.
spec-http2: (spec-verify "http2")

# Check the HTTP/3 connection model, witnesses, and mutants with koto.
spec-http3: (spec-verify "http3")

# Check the QUIC transport model, witnesses, and mutants with koto.
spec-quic: (spec-verify "quic")

# Check the synchronization koto models and their mutants.
spec-sync: (spec-verify "sync")

# Check every reachable state of the Kizu v1.0 Core koto spec and its 6 mutants (spec/README.md).
spec-core: (spec-verify "core")

# Check the slab allocator koto model, witnesses, and mutants.
spec-mem: (spec-verify "mem")

# Verify every CIC proof module listed in spec/registry.txt with koto prove (spec/README.md).
spec-prove: stage1
    koto_env="$(scripts/ensure-koto.sh {{kizu}})" && eval "$koto_env" && \
    rows=$(awk '$1 == "prove" { if (NF < 3) exit 2; print $3 }' spec/registry.txt) && \
    [ -n "$rows" ] && \
    printf '%s\n' "$rows" | while read -r spec; do \
        "$KOTO" prove "$spec" || exit 1; done

# Test the internal/ir models, check soundness and mutants, and resample the
# programs compiler/ replays against the lowerer and optimizer (spec/ir/README.md).
spec-ir: stage1
    koto_env="$(scripts/ensure-koto.sh {{kizu}})" && eval "$koto_env" && \
    "$KOTO" test spec/ir/slots_test.koto && \
    "$KOTO" test spec/ir/bounds_test.koto && \
    "$KOTO" test spec/ir/defer_test.koto && \
    "$KOTO" sim spec/ir/slots.koto --seed 0x1 --max-samples 2000 --max-steps 20 --invariant soundness --witnesses reachedNameDiffers reachedLentReceiver && \
    "$KOTO" sim spec/ir/bounds.koto --seed 0x1 --max-samples 1000 --max-steps 20 --invariant soundness --witnesses reachedAnsweredAccess reachedOutOfRange && \
    "$KOTO" sim spec/ir/defer.koto --seed 0x1 --max-samples 1000 --max-steps 20 --invariant soundness --witnesses reachedErrorExit && \
    for pair in spec/ir/slots.koto:initByName:2000 spec/ir/bounds.koto:initKeep:3000 spec/ir/defer.koto:initFallthroughOnly:2000 spec/ir/defer.koto:initErrDeferAlways:2000; do \
        spec="${pair%%:*}"; rest="${pair#*:}"; init="${rest%%:*}"; samples="${rest#*:}"; \
        if out=$("$KOTO" sim "$spec" --init "$init" --seed 0x2 --max-samples "$samples" --max-steps 20 --invariant soundness 2>&1); then \
            echo "$spec ($init): no counterexample" >&2; exit 1; \
        elif ! printf '%s\n' "$out" | grep -Fq "first_violation  soundness"; then \
            echo "$spec ($init): failed without soundness violation" >&2; printf '%s\n' "$out" >&2; exit 1; fi; done && \
    {{kizu}} run --opt scripts/ir-mbt/main.kizu

# Test the ownership model, search it for an unsound acceptance, and resample
# the programs compiler/ replays against its checker (spec/ownership/README.md).
spec-ownership: stage1
    koto_env="$(scripts/ensure-koto.sh {{kizu}})" && eval "$koto_env" && \
    "$KOTO" test spec/ownership/ownership_test.koto && \
    "$KOTO" sim spec/ownership/ownership.koto --init initGuided --seed 0x1 --max-samples 3000 --max-steps 25 --invariant soundness --witnesses reachedAccept reachedAcceptWithLoop reachedAcceptNested && \
    "$KOTO" sim spec/ownership/ownership.koto --init initOneMistake --seed 0x1 --max-samples 3000 --max-steps 25 --invariant soundness --witnesses reachedAccept reachedAcceptNested reachedBorrowed reachedLoopConsume reachedDoubleDefer reachedOnlyBorrowed reachedOnlyDoubleDefer reachedOnlyLoopConsume && \
    "$KOTO" sim spec/ownership/ownership.koto --init initFree --seed 0x1 --max-samples 3000 --max-steps 25 --invariant soundness --witnesses reachedAccept reachedAcceptNested reachedBorrowed reachedLoopConsume reachedDoubleDefer reachedOnlyBorrowed reachedOnlyDoubleDefer reachedOnlyLoopConsume && \
    "$KOTO" sim spec/ownership/ownership.koto --init initTargeted --seed 0x1 --max-samples 3000 --max-steps 25 --invariant soundness --witnesses reachedBorrowed reachedLoopConsume reachedDoubleDefer reachedOnlyBorrowed reachedOnlyDoubleDefer reachedOnlyLoopConsume && \
    "$KOTO" sim spec/ownership/ownership.koto --init initExtended --seed 0x1 --max-samples 3000 --max-steps 25 --invariant soundness --witnesses reachedSelfVarAlias reachedMutBorrowAccept reachedMutBorrowConflict reachedBranchAccept reachedBranchMismatch && \
    {{kizu}} run --opt scripts/ownership-mbt/main.kizu

# Test the unsafe marker model, search it for an unsound acceptance, require
# each mutant to fail the search, and resample the programs compiler/ replays
# against its checker (spec/unsafecap/README.md).
spec-unsafecap: stage1
    koto_env="$(scripts/ensure-koto.sh {{kizu}})" && eval "$koto_env" && \
    "$KOTO" test spec/unsafecap/unsafecap_test.koto && \
    "$KOTO" sim spec/unsafecap/unsafecap.koto --init initGuided --seed 0x1 --max-samples 2000 --max-steps 12 --invariant soundness --witnesses reachedAccept reachedAcceptUnsafeFn reachedAcceptBlock reachedAcceptAway && \
    for init in initOneMistake initFree; do \
        "$KOTO" sim spec/unsafecap/unsafecap.koto --init "$init" --seed 0x1 --max-samples 2000 --max-steps 12 --invariant soundness --witnesses reachedAccept reachedAcceptUnsafeFn reachedAcceptBlock reachedAcceptAway reachedUnused reachedBoundary reachedMismatch || exit 1; done && \
    for mutant in mutantInherit mutantUnsafeFnBody mutantLooseFnTypes asImplemented; do \
        if out=$("$KOTO" sim spec/unsafecap/unsafecap.koto --mutant "$mutant" --init initFree --seed 0x2 --max-samples 3000 --max-steps 12 --invariant soundness 2>&1); then \
            echo "$mutant: no counterexample" >&2; exit 1; \
        elif ! printf '%s\n' "$out" | grep -Fq "first_violation  soundness"; then \
            echo "$mutant: failed without soundness violation" >&2; printf '%s\n' "$out" >&2; exit 1; fi; done && \
    {{kizu}} run --opt scripts/unsafecap-mbt/main.kizu

check-cimport-headers: stage1
    python3 compiler/tests/check_cimport_headers.py {{kizu}}

# Test the C header import model, search it for an unsound acceptance, require
# each mutant to fail the search, and resample the programs compiler/ replays
# against its importer and checker (spec/cimport/README.md).
spec-cimport: stage1
    koto_env="$(scripts/ensure-koto.sh {{kizu}})" && eval "$koto_env" && \
    "$KOTO" test spec/cimport/cimport_test.koto && \
    "$KOTO" sim spec/cimport/cimport.koto --init initGuided --seed 0x1 --max-samples 3000 --max-steps 1 --invariant soundness --witnesses reachedAccept reachedAcceptCall reachedAcceptPtrRet reachedAcceptInnerConst reachedDefinition && \
    "$KOTO" sim spec/cimport/cimport.koto --init initOneMistake --seed 0x1 --max-samples 3000 --max-steps 1 --invariant soundness --witnesses reachedAccept reachedAcceptCall reachedAcceptPtrRet reachedAcceptInnerConst reachedVolatile reachedSymbolSkip reachedPartial reachedUse reachedDefinition && \
    "$KOTO" sim spec/cimport/cimport.koto --init initFree --seed 0x1 --max-samples 3000 --max-steps 1 --invariant soundness --witnesses reachedAccept reachedAcceptPtrRet reachedAcceptInnerConst reachedVolatile reachedSymbolSkip reachedPartial reachedUse reachedDefinition && \
    "$KOTO" sim spec/cimport/cimport.koto --init initReadonly --seed 0x1 --max-samples 3000 --max-steps 1 --invariant soundness --witnesses reachedAccept reachedAcceptCall reachedAcceptPtrRet reachedAcceptInnerConst reachedUse reachedDefinition && \
    "$KOTO" sim spec/cimport/cimport.koto --init initDependencies --seed 0x2 --max-samples 32 --max-steps 1 --invariant soundness --witnesses reachedPartial reachedDefinition && \
    "$KOTO" sim spec/cimport/cimport.koto --init initAbi --seed 0x2 --max-samples 128 --max-steps 1 --invariant soundness --witnesses reachedLP64 reachedLLP64 reachedILP32 reachedPartial reachedMarkedCallback reachedUnmarkedCallback && \
    "$KOTO" sim spec/cimport/cimport.koto --init initOrigins --seed 0x2 --max-samples 64 --max-steps 1 --invariant soundness --witnesses reachedTransitiveTypes reachedExtraRoot reachedPartial && \
    for pair in mutantConstCollapse:soundness mutantDropVolatile:soundness mutantRetNonNull:soundness mutantUnmarked:soundness mutantSign:soundness DropBitfield:recordIntegrity KeepBrokenDependency:dependencyClosure StopOnFirstSkip:isolatedSkips HideSkip:reportedSkips LongAlways64:widthIntegrity CollapseOpaque:tagIntegrity DropCallbackNullable:callbackIntegrity FlattenArray:recordIntegrity MacroValueSubstitution:expansionIntegrity KeepOpaqueValue:opaqueUse LeakIncludedSymbols:originClosed DropTransitiveTypes:originClosed; do \
        mutant="${pair%:*}"; inv="${pair#*:}"; init=initFree; limit=3000; \
        case "$mutant" in LeakIncludedSymbols|DropTransitiveTypes) init=initOrigins; limit=64;; DropBitfield|KeepBrokenDependency|StopOnFirstSkip|HideSkip) init=initDependencies; limit=32;; mutant*) ;; *) init=initAbi; limit=128;; esac; \
        if out=$("$KOTO" sim spec/cimport/cimport.koto --mutant "$mutant" --init "$init" --seed 0x2 --max-samples "$limit" --max-steps 1 --invariant "$inv" 2>&1); then \
            echo "$mutant: no counterexample" >&2; exit 1; \
        elif ! printf '%s\n' "$out" | grep -Fq "first_violation  $inv"; then \
            echo "$mutant: failed without $inv violation" >&2; printf '%s\n' "$out" >&2; exit 1; fi; \
        echo "$mutant: $inv counterexample"; done && \
    {{kizu}} run --opt scripts/cimport-mbt/main.kizu
    {{kizu}} test --filter "C import" compiler

# Regenerate the traces from the CIC specifications with koto eval-cic (spec/README.md).
spec-trace: stage1
    koto_env="$(scripts/ensure-koto.sh {{kizu}})" && eval "$koto_env" && \
    rows=$(awk '$1 == "trace" { if (NF < 5) exit 2; print $3, $4, $5 }' spec/registry.txt) && \
    [ -n "$rows" ] && \
    printf '%s\n' "$rows" | while read -r spec expr out; do \
        "$KOTO" eval-cic "$spec" "$expr" -o "$out" || exit 1; done

# Run every formal specification check, proof, trace, and MBT generator.
spec-all: spec-table spec-verify spec-prove spec-trace spec-ir spec-ownership spec-unsafecap spec-cimport

# Record the TLS fixtures under examples/fixtures/tls/ again, every one of
# them, against the devShell's node (scripts/record-tls-fixtures/record.mjs).
tls-fixtures: stage1
    node scripts/record-tls-fixtures/record.mjs {{kizu}}

# Run the broad baseline timing script.
perf:
    scripts/measure-baseline.sh

# Run cache-specific cold, warm, no-op, and single-file edit timings.
perf-cache:
    scripts/measure-cache.sh

# Run cache checks against an isolated temporary cache directory.
perf-cache-isolated:
    @tmp="$(mktemp -d)"; \
    trap 'rm -rf "$tmp"' EXIT; \
    KIZU_CACHE_DIR="$tmp/cache" scripts/measure-cache.sh

perf-rss:
    scripts/measure-rss.sh

# Exercise opt-in IR optimization through IR and build commands.
opt-smoke file="examples/arithmetic.kizu": stage1
    {{kizu}} ir --opt {{file}} >/dev/null
    {{kizu}} build --target wasm32-wasi --opt {{file}} >/dev/null
    {{kizu}} build --target native --opt {{file}} >/dev/null

# Run the everyday local validation sequence.
verify: check selfhost

# Cut a release: tag main and push the tag. CI builds and attaches binaries.
release version:
    @echo "{{version}}" | grep -Eq '^v[0-9]+\.[0-9]+\.[0-9]+$' || { echo "error: version must look like v0.1.2" >&2; exit 1; }; \
    test "$(git branch --show-current)" = main || { echo "error: release from main" >&2; exit 1; }; \
    test -z "$(git status --porcelain)" || { echo "error: working tree is not clean" >&2; exit 1; }; \
    git fetch origin main; \
    test "$(git rev-parse HEAD)" = "$(git rev-parse origin/main)" || { echo "error: main is not in sync with origin/main" >&2; exit 1; }; \
    git tag "{{version}}"; \
    git push origin "{{version}}"

# Regenerate the deterministic Node HTTP wire transcripts.
h2-fixtures:
    node scripts/record-h2-fixtures/record.mjs

# Exercise live HTTP/2 and HTTP/1.1 fallback against Node and HTTP/2-capable curl.
interop-h2: stage1
    node scripts/record-h2-fixtures/interop.mjs {{kizu}}

# Run live HTTP/3 tests with aioquic installed in the selected Python environment.
interop-h3: stage1
    "${KIZU_INTEROP_PYTHON:-python3}" scripts/interop-http3/interop.py {{kizu}}
