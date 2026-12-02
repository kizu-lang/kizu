#!/usr/bin/env sh
set -eu

kizu="$1"
windows=false
case "$(uname -s)" in
    MINGW*|MSYS*|CYGWIN*)
        windows=true
        tmp="$(mktemp -d ./kizu-codeview.XXXXXXXX)"
        export KIZU_CACHE_DIR="$(cygpath -m "$tmp")/cache"
        export KIZU_LIB_DIR="$(cygpath -m "$PWD/lib/kizu")"
        ;;
    *)
        tmp="$(mktemp -d)"
        export KIZU_CACHE_DIR="$tmp/cache"
        export KIZU_LIB_DIR="$PWD/lib/kizu"
        ;;
esac
trap 'rm -rf "$tmp"' EXIT

cat > "$tmp/debug_lines.kizu" <<'KIZU'
export "c" fn debug_twice(input: i64) -> i64 {
    let doubled = input + input;
    return doubled;
}

fn main() {
    let value = debug_twice(21);
    if value == 42 {
        let text = "debug lines";
        print(text);
    }
}
KIZU

build() (
    set -- "$kizu" build --target native "$@"
    if ! "$windows"; then set -- "$@" --triple x86_64-w64-windows-gnu; fi
    "$@" "$tmp/debug_lines.kizu" 2>"$tmp/stderr" || { cat "$tmp/stderr" >&2; return 1; }
    if [ -s "$tmp/stderr" ]; then cat "$tmp/stderr" >&2; return 1; fi
)

for mode in unoptimized optimized; do
    set --
    if [ "$mode" = optimized ]; then set -- --opt; fi
    exe="$tmp/$mode.exe"
    build "$@" --backend direct -g -o "$exe"
    test -s "$exe"
    test -s "$exe.pdb"
    if "$windows"; then test "$("$exe" | tr -d '\r')" = "debug lines"; fi

    llvm-pdbutil dump --symbols --types -l "$exe.pdb" > "$tmp/pdb"
    grep -E 'S_[GL]PROC32 .* `debug_twice`$' "$tmp/pdb"
    grep -E 'S_[GL]PROC32 .* `main`$' "$tmp/pdb"
    if ! awk '
        /^Mod / { source = 0 }
        /debug_lines[.]kizu \(/ { source = 1; print }
        /[.]kizu \(/ && !/debug_lines[.]kizu \(/ { source = 0 }
        source && /^[[:space:]]+[0-9]+ [0-9A-Fa-f]{8} / {
            for (i = 1; i < NF; i += 2) {
                if ($i == 2) helper = 1
                if ($i == 10) main = 1
            }
            if ($0 ~ /(^| +)(2|10) /) print
        }
        /S_LOCAL .* `input`$/ { binding = "input"; print; next }
        /S_LOCAL .* `doubled`$/ { binding = "doubled"; print; next }
        binding != "" && /S_DEFRANGE_FRAMEPOINTER_REL/ {
            print
            if (getline && /offset = -[0-9]+, range = \[/) { found[binding] = 1; print }
            binding = ""
        }
        /S_END/ { binding = "" }
        END { exit !(helper && main && found["input"] && found["doubled"]) }
    ' "$tmp/pdb"; then
        cat "$tmp/pdb" >&2
        exit 1
    fi

    build "$@" -g --emit unit-obj -o "$tmp/default.obj"
    build "$@" --backend direct -g --emit unit-obj -o "$tmp/direct.obj"
    cmp "$tmp/default.obj" "$tmp/direct.obj"
    build "$@" --backend direct --emit unit-obj -o "$tmp/no-debug.obj"
    llvm-readobj --sections "$tmp/no-debug.obj" > "$tmp/sections"
    if grep -F '.debug$' "$tmp/sections"; then exit 1; fi
    if [ -n "${KIZU_DEBUG_BASELINE:-}" ]; then
        "$KIZU_DEBUG_BASELINE" build --target native --triple x86_64-w64-windows-gnu \
            --backend direct "$@" --emit unit-obj -o "$tmp/base.obj" "$tmp/debug_lines.kizu"
        cmp "$tmp/base.obj" "$tmp/no-debug.obj"
        echo "COFF without -g ($mode) is byte-identical to the PR base"
    fi
done

if "$windows"; then
    test "$("$kizu" run -g "$tmp/debug_lines.kizu" | tr -d '\r')" = "debug lines"
    test "$("$kizu" run -g "$tmp/debug_lines.kizu" | tr -d '\r')" = "debug lines"
    cat > "$tmp/debug_test.kizu" <<'KIZU'
import std::testing;

test "debug test binary" {
    testing::expect(2 + 2 == 4);
}
KIZU
    test "$("$kizu" test -g "$tmp/debug_test.kizu" | tr -d '\r')" = "test: ok"
    set -- "$KIZU_CACHE_DIR"/*.out.pdb
    test "$#" -eq 2
    for pdb do
        test -s "$pdb"
        test -s "${pdb%.pdb}"
        llvm-pdbutil dump --summary "$pdb"
    done
fi
