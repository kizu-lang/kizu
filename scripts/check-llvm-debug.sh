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

for mode in unoptimized optimized; do
    set --
    if [ "$mode" = optimized ]; then set -- --opt; fi
    exe="$tmp/$mode"
    if ! "$kizu" build --target native --backend llvm -g "$@" -o "$exe" "$tmp/debug_lines.kizu" 2>"$tmp/stderr"; then
        cat "$tmp/stderr" >&2
        exit 1
    fi
    if [ -s "$tmp/stderr" ]; then
        cat "$tmp/stderr" >&2
        exit 1
    fi
    output="$("$exe")"
    if [ "$output" != "debug lines" ]; then
        printf 'Unexpected output from %s: %s\n' "$exe" "$output" >&2
        exit 1
    fi
    case "$(uname -s)" in
        Darwin)
            dwarfdump --verify "$exe.dSYM" > "$tmp/verify"
            dwarfdump --debug-info "$exe.dSYM" > "$tmp/info"
            dwarfdump --debug-line "$exe.dSYM" > "$tmp/lines"
            if ! awk '
                /^file_names\[/ { file = $0; gsub(/[^0-9]/, "", file) }
                /name: "debug_lines\.kizu"/ { source = file + 0 }
                /^0x/ && source && $4 == source && $2 == 2 { helper = 1 }
                /^0x/ && source && $4 == source && $2 == 10 { main = 1 }
                END { exit !(helper && main) }
            ' "$tmp/lines"; then
                cat "$tmp/lines" >&2
                exit 1
            fi
            ;;
        Linux)
            readelf --debug-dump=info "$exe" > "$tmp/info"
            readelf --debug-dump=decodedline "$exe" > "$tmp/lines"
            if ! awk '
                $1 ~ /(^|\/)debug_lines[.]kizu$/ && $2 == 2 { helper = 1 }
                $1 ~ /(^|\/)debug_lines[.]kizu$/ && $2 == 10 { main = 1 }
                END { exit !(helper && main) }
            ' "$tmp/lines"; then
                cat "$tmp/lines" >&2
                exit 1
            fi
            ;;
    esac
    if ! grep 'DW_AT_name.*debug_twice' "$tmp/info" || ! grep 'DW_AT_name.*main' "$tmp/info"; then
        cat "$tmp/info" >&2
        exit 1
    fi
    echo "LLVM debug info ($mode): debug_lines.kizu:2 and :10"
done

test "$("$kizu" run -g "$tmp/debug_lines.kizu")" = "debug lines"
cat > "$tmp/debug_test.kizu" <<'KIZU'
import std::testing;

test "debug test binary" {
    testing::expect(2 + 2 == 4);
}
KIZU
test "$("$kizu" test -g "$tmp/debug_test.kizu")" = "test: ok"
if "$kizu" run --backend direct -g "$tmp/debug_lines.kizu" >"$tmp/stdout" 2>"$tmp/stderr"; then
    exit 1
fi
grep -F -- '-g requires the LLVM backend' "$tmp/stderr"
