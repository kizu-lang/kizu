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

# Lint Kizu sources for comment rules.
kizu-lint target="compiler": stage1
    #!/usr/bin/env sh
    set -eu
    {{kizu}} lint "{{target}}"
    runtime="$(mktemp -d)"
    trap 'rm -rf "$runtime"' EXIT
    for platform in darwin linux windows; do
        cat compiler/runtime/core.kizu compiler/runtime/os.kizu compiler/runtime/fs.kizu \
            compiler/runtime/spawn.kizu compiler/runtime/net.kizu compiler/runtime/net_poller.kizu \
            compiler/runtime/net_child.kizu compiler/runtime/concurrency.kizu \
            compiler/runtime/tasks.kizu compiler/runtime/thread_pool.kizu \
            compiler/runtime/thread_spawn.kizu \
            "compiler/runtime/$platform.kizu" "compiler/runtime/net_$platform.kizu" > "$runtime/$platform.kizu"
        case "$platform" in
            darwin)
                printf '%s\n' 'const sysconf_page_size = cast<usize>(29);' \
                    'const sysconf_cpu_count = cast<usize>(58);' \
                    'const stat_mode_offset = cast<usize>(4);' \
                    'const stat_size_offset = cast<usize>(96);' \
                    'const dirent_name_offset = cast<usize>(21);' >> "$runtime/$platform.kizu"
                ;;
            linux)
                printf '%s\n' 'const sysconf_page_size = cast<usize>(30);' \
                    'const sysconf_cpu_count = cast<usize>(84);' \
                    'const stat_mode_offset = cast<usize>(24);' \
                    'const poller_event_size = cast<usize>(12);' >> "$runtime/$platform.kizu"
                ;;
        esac
        if [ "$platform" = windows ]; then
            cat compiler/runtime/concurrency_windows.kizu compiler/runtime/console_windows.kizu >> "$runtime/$platform.kizu"
            printf '%s\n' 'const context_is_arm = cast<usize>(0);' 'const context_is_windows = cast<usize>(1);' \
                'const poll_fd_bytes = cast<usize>(16);' >> "$runtime/$platform.kizu"
        else
            cat compiler/runtime/posix.kizu compiler/runtime/net_posix.kizu \
                compiler/runtime/net_poller_posix.kizu compiler/runtime/net_child_posix.kizu \
                compiler/runtime/concurrency_posix.kizu >> "$runtime/$platform.kizu"
            printf '%s\n' 'const context_is_arm = cast<usize>(1);' 'const context_is_windows = cast<usize>(0);' \
                'const poll_fd_bytes = cast<usize>(8);' >> "$runtime/$platform.kizu"
        fi
    done
    {{kizu}} lint "$runtime/darwin.kizu" "$runtime/linux.kizu" "$runtime/windows.kizu"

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

# The gate CI and pre-push run: the pinned seed and the stage1 it builds check
# and test compiler/, then the harness and the direct --opt and debug self-rebuilds.
selfhost:
    scripts/bootstrap.sh

# Run every conformance case in examples/ and tests/behavior with
# stage1. `just selfhost` runs only the behavior part of them.
conformance: stage1
    {{kizu}} run compiler/tests/harness -- conformance {{kizu}}

# The form the commit hook runs: the seed and stage1 only check compiler/.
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

# Regenerate the tables of the TLS specification from std::tls, then check them (spec/README.md).
spec-table: stage1 && spec-verify
    {{kizu}} run spec/tls_machine.kizu | {{kizu}} run scripts/machine-lean/main.kizu -- spec/Tls.lean client server
    {{kizu}} run spec/tls_machine.kizu | {{kizu}} run scripts/machine-tla/main.kizu -- spec/tls_client.tla spec/tls_server.tla

# Check every reachable state of the TLA+ machines with TLC (spec/README.md).
spec-verify:
    scripts/spec-verify.sh

# Check the synchronization TLA+ models and their mutants with TLC.
spec-sync:
    spec/sync/verify.sh

# Check every reachable state of the Kizu v1.0 Core TLA+ spec and its 6 mutants with TLC (spec/README.md).
spec-core:
    spec/core/verify.sh

# Test the internal/ir models, search them for a broken property, and resample the
# programs compiler/ and internal/ir replay against the lowerer and the optimizer
# (spec/ir/README.md).
spec-ir: stage1
    cd spec/ir && quint test slots_test.qnt && quint test bounds_test.qnt && quint test defer_test.qnt
    cd spec/ir && quint run slots.qnt --backend rust --seed 0x1 --max-samples 2000 --max-steps 20 \
        --invariant soundness
    cd spec/ir && quint run bounds.qnt --backend rust --seed 0x1 --max-samples 1000 --max-steps 20 \
        --invariant soundness
    cd spec/ir && quint run defer.qnt --backend rust --seed 0x1 --max-samples 1000 --max-steps 20 \
        --invariant soundness
    {{kizu}} run scripts/ir-mbt/main.kizu
# Test the ownership model, search it for an unsound acceptance, and resample the
# programs compiler/ and internal/ownership replay against their checkers
# (spec/ownership/README.md).
spec-ownership: stage1
    cd spec/ownership && quint test ownership_test.qnt
    cd spec/ownership && for init in initGuided initOneMistake initFree initTargeted; do \
        quint run ownership.qnt --init $init --backend rust --seed 0x1 --max-samples 3000 \
            --max-steps 25 --invariant soundness --witnesses reachedAccept reachedAcceptNested \
            reachedBorrowed reachedLoopConsume reachedDoubleDefer reachedOnlyBorrowed \
            reachedOnlyDoubleDefer reachedOnlyLoopConsume || exit 1; done
    {{kizu}} run scripts/ownership-mbt/main.kizu

# Test the unsafe marker model, search it for an unsound acceptance, require each
# mutant (one rule broken) to fail the search, and resample the programs
# compiler/ and internal/unsafecap replay against their checkers
# (spec/unsafecap/README.md).
spec-unsafecap: stage1
    cd spec/unsafecap && quint test unsafecap_test.qnt
    cd spec/unsafecap && for init in initGuided initOneMistake initFree; do \
        quint run unsafecap.qnt --main spec --init $init --backend rust --seed 0x1 --max-samples 2000 \
            --max-steps 12 --invariant soundness --witnesses reachedAccept reachedAcceptUnsafeFn \
            reachedAcceptBlock reachedAcceptAway reachedUnused reachedBoundary reachedMismatch || exit 1; done
    cd spec/unsafecap && for mutant in mutantInherit mutantUnsafeFnBody mutantLooseFnTypes asImplemented; do \
        if quint run unsafecap.qnt --main $mutant --init initFree --backend rust --seed 0x2 \
            --max-samples 3000 --max-steps 12 --invariant soundness > /dev/null; then \
            echo "$mutant: no counterexample"; exit 1; fi; done
    {{kizu}} run scripts/unsafecap-mbt/main.kizu

# Test the C header import model, search it for an unsound acceptance, require
# the importer as it is and each mutant (one rule broken) to fail the search, and
# resample the programs compiler/ and internal/cimport replay against their
# importers and checkers (spec/cimport/README.md).
spec-cimport: stage1
    cd spec/cimport && quint test cimport_test.qnt --main cimport_test --backend typescript
    cd spec/cimport && for init in initGuided initOneMistake initFree initReadonly; do \
        quint run cimport.qnt --main spec --init $init --backend typescript --seed 0x1 --max-samples 3000 \
            --max-steps 1 --invariant soundness --witnesses reachedAccept reachedAcceptCall \
            reachedAcceptPtrRet reachedAcceptInnerConst reachedVolatile reachedDiverge reachedCheck \
            reachedUse reachedConstLaundering || exit 1; done
    cd spec/cimport && for mutant in asImplemented mutantConstCollapse mutantDropVolatile mutantRetNonNull \
        mutantUnmarked mutantSign; do \
        if quint run cimport.qnt --main $mutant --init initFree --backend typescript --seed 0x2 \
            --max-samples 3000 --max-steps 1 --invariant soundness > /dev/null; then \
            echo "$mutant: no counterexample"; exit 1; fi; done
    {{kizu}} run scripts/cimport-mbt/main.kizu

# Regenerate the traces from the Lean specifications (spec/README.md).
spec-trace:
    cd spec && lean --run Ledger.lean > ../examples/fixtures/ledger_trace.json
    cd spec && lean --run Agreement.lean > ../examples/fixtures/agreement_trace.json
    cd spec && lean --run Tls.lean > ../examples/fixtures/tls_trace.json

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
