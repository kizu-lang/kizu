#!/usr/bin/env sh
set -eu

kizu="$1"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
export KIZU_CACHE_DIR="$tmp/cache"
export KIZU_LIB_DIR="$(pwd)/lib/kizu"

cat > "$tmp/debug_lines.kizu" <<'KIZU'
export "c" fn debug_twice(n: i64) -> i64 {
    return n + n;
}

fn main() {
    let n = debug_twice(21);
    if n == 42 {
        print("debug lines");
    }
    return;
}
KIZU

verify_debug() (
    exe="$1"
    case "$(uname -s)" in
        Darwin)
            dwarfdump --verify "$exe.dSYM"
            dwarfdump --debug-info "$exe.dSYM" > "$tmp/info"
            dwarfdump --debug-line "$exe.dSYM" > "$tmp/lines"
            if ! awk '
                /^file_names\[/ { file = $0; gsub(/[^0-9]/, "", file) }
                /name: "([^"]*\/)?debug_lines\.kizu"/ { source = file + 0 }
                /^0x/ && source && $4 == source && $2 == 2 && !/end_sequence/ { helper = 1 }
                /^0x/ && source && $4 == source && $2 == 10 && !/end_sequence/ { main = 1 }
                END { exit !(helper && main) }
            ' "$tmp/lines"; then
                cat "$tmp/lines" >&2
                return 1
            fi
            ;;
        Linux)
            dwarfdump_tool="$(command -v llvm-dwarfdump || true)"
            if [ -z "$dwarfdump_tool" ]; then
                for candidate in /usr/bin/llvm-dwarfdump-*; do
                    if [ -x "$candidate" ]; then dwarfdump_tool="$candidate"; fi
                done
            fi
            "${dwarfdump_tool:?llvm-dwarfdump is required}" --verify "$exe"
            readelf --debug-dump=info "$exe" > "$tmp/info"
            readelf --debug-dump=decodedline "$exe" > "$tmp/lines"
            if ! awk '
                $1 ~ /(^|\/)debug_lines[.]kizu$/ && $2 == 2 { helper = 1 }
                $1 ~ /(^|\/)debug_lines[.]kizu$/ && $2 == 10 { main = 1 }
                END { exit !(helper && main) }
            ' "$tmp/lines"; then
                cat "$tmp/lines" >&2
                return 1
            fi
            ;;
    esac
    if ! grep -E 'DW_AT_name.*("debug_twice"\)|: debug_twice)$' "$tmp/info" ||
        ! grep -E 'DW_AT_name.*("main"\)|: main)$' "$tmp/info"; then
        cat "$tmp/info" >&2
        return 1
    fi
)

build_debug() (
    exe="$1"
    shift
    if ! "$kizu" build --target native -g "$@" -o "$exe" "$tmp/debug_lines.kizu" 2>"$tmp/stderr"; then
        cat "$tmp/stderr" >&2
        return 1
    fi
    if [ -s "$tmp/stderr" ]; then
        cat "$tmp/stderr" >&2
        return 1
    fi
)

for backend in llvm direct; do
    for mode in unoptimized optimized; do
        set -- --backend "$backend"
        if [ "$mode" = optimized ]; then set -- "$@" --opt; fi
        exe="$tmp/$backend-$mode"
        build_debug "$exe" "$@"
        test "$("$exe")" = "debug lines"
        verify_debug "$exe"
        echo "$backend debug info ($mode): debug_lines.kizu:2 and :10"
        if [ "$backend" = direct ] && [ "$(uname -s):$(uname -m)" = Darwin:arm64 ]; then
            build_debug "$exe-x86_64" "$@" --triple x86_64-apple-darwin
            verify_debug "$exe-x86_64"
        fi
    done
done

"$kizu" build --target native -g --emit unit-obj -o "$tmp/default.o" "$tmp/debug_lines.kizu"
"$kizu" build --target native --backend direct -g --emit unit-obj -o "$tmp/direct.o" "$tmp/debug_lines.kizu"
cmp "$tmp/default.o" "$tmp/direct.o"

"$kizu" build --target native --backend direct --emit unit-obj -o "$tmp/no-debug.o" "$tmp/debug_lines.kizu"
case "$(uname -s)" in
    Darwin) otool -l "$tmp/no-debug.o" > "$tmp/sections" ;;
    Linux) readelf --sections "$tmp/no-debug.o" > "$tmp/sections" ;;
esac
if grep -E '(__|[.])debug_(line|abbrev|info)' "$tmp/sections"; then
    exit 1
fi

if [ -n "${KIZU_DEBUG_BASELINE:-}" ]; then
    for mode in unoptimized optimized; do
        set --
        if [ "$mode" = optimized ]; then set -- --opt; fi
        "$KIZU_DEBUG_BASELINE" build --target native --backend direct "$@" --emit unit-obj -o "$tmp/base.o" "$tmp/debug_lines.kizu"
        "$kizu" build --target native --backend direct "$@" --emit unit-obj -o "$tmp/current.o" "$tmp/debug_lines.kizu"
        cmp "$tmp/base.o" "$tmp/current.o"
        echo "Direct object without -g ($mode) is byte-identical to baseline"
    done
fi

test "$("$kizu" run -g "$tmp/debug_lines.kizu")" = "debug lines"
cat > "$tmp/debug_test.kizu" <<'KIZU'
import std::testing;

test "debug test binary" {
    testing::expect(2 + 2 == 4);
}
KIZU
test "$("$kizu" test -g "$tmp/debug_test.kizu")" = "test: ok"
if [ "$(uname -s)" = Darwin ]; then
    set -- "$KIZU_CACHE_DIR"/*.out.dwarf
    test -f "$1"
    for sidecar do
        dwarfdump --verify "$sidecar"
    done
fi
