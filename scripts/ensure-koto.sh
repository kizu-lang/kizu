#!/usr/bin/env bash
set -euo pipefail
unset CDPATH

fail() {
    echo "ensure-koto: $*" >&2
    exit 1
}

sh_quote() {
    printf "'%s'" "$(printf '%s' "$1" | sed "s/'/'\\\\''/g")"
}

abs_path() {
    local p=$1
    if [ -d "$p" ]; then
        (cd -- "$p" && pwd)
    else
        local d b
        d=$(cd -- "$(dirname -- "$p")" && pwd)
        b=$(basename -- "$p")
        if [ "$d" = "/" ]; then
            printf '/%s\n' "$b"
        else
            printf '%s/%s\n' "$d" "$b"
        fi
    fi
}

emit_env() {
    printf 'KOTO=%s\n' "$(sh_quote "$1")"
    printf 'KOTO_LIB_DIR=%s\n' "$(sh_quote "$2")"
    printf 'export KOTO KOTO_LIB_DIR\n'
}

root=$(cd -- "$(dirname -- "$0")/.." && pwd)

if [ -n "${KOTO_LIB_DIR:-}" ] && [ ! -d "$KOTO_LIB_DIR" ]; then
    fail "KOTO_LIB_DIR is not a directory: $KOTO_LIB_DIR"
fi

if [ -n "${KOTO:-}" ]; then
    koto_bin=$KOTO
    if [ ! -f "$koto_bin" ] || [ ! -x "$koto_bin" ]; then
        koto_bin=$(command -v "$KOTO" 2>/dev/null || true)
    fi
    [ -n "$koto_bin" ] && [ -f "$koto_bin" ] && [ -x "$koto_bin" ] || fail "KOTO is not an executable file: $KOTO"
    koto_bin=$(abs_path "$koto_bin")
    koto_lib=${KOTO_LIB_DIR:-}
    if [ -z "$koto_lib" ]; then
        koto_dir=$(dirname -- "$koto_bin")
        if [ -d "$koto_dir/lib" ]; then
            koto_lib=$(abs_path "$koto_dir/lib")
        elif [ -d "$koto_dir/../lib" ]; then
            koto_lib=$(abs_path "$koto_dir/../lib")
        elif [ -d "$koto_dir/../src/lib" ]; then
            koto_lib=$(abs_path "$koto_dir/../src/lib")
        fi
    else
        [ -d "$koto_lib" ] || fail "KOTO_LIB_DIR is not a directory: $koto_lib"
        koto_lib=$(abs_path "$koto_lib")
    fi
    emit_env "$koto_bin" "$koto_lib"
    exit 0
fi

[ "$#" -eq 1 ] || fail "usage: scripts/ensure-koto.sh <kizu>"
kizu_arg=$1
if [ ! -f "$kizu_arg" ] || [ ! -x "$kizu_arg" ]; then
    kizu_arg=$(command -v "$kizu_arg" 2>/dev/null || true)
fi
[ -n "$kizu_arg" ] && [ -f "$kizu_arg" ] && [ -x "$kizu_arg" ] || fail "kizu binary not found: $1"
kizu_abs=$(abs_path "$kizu_arg")

rev_file=$root/scripts/koto-rev.txt
[ -f "$rev_file" ] || fail "missing $rev_file"
repo=$(awk '$1 == "repo" { print $2; exit }' "$rev_file")
rev=$(awk '$1 == "rev" { print $2; exit }' "$rev_file")
[ -n "$repo" ] && [ -n "$rev" ] || fail "invalid $rev_file"
[[ "$rev" =~ ^[0-9a-f]{40}$ ]] || fail "invalid koto rev: $rev"

kizu_ver=$("$kizu_abs" version) || fail "failed to read kizu version: $kizu_abs"
[ -n "$kizu_ver" ] || fail "empty kizu version: $kizu_abs"
expected_stamp=$(printf '%s\n%s' "$rev" "$kizu_ver")

src_dir=$root/target/koto/src
bin_dir=$root/target/koto/bin
bin_path=$bin_dir/koto
rev_stamp=$bin_dir/.rev
lib_dir=$src_dir/lib

if [ -f "$bin_path" ] && [ -x "$bin_path" ] && [ -d "$lib_dir" ] && [ -f "$rev_stamp" ] &&
   [ "$(cat "$rev_stamp")" = "$expected_stamp" ] &&
   [ ! "$kizu_abs" -nt "$bin_path" ] &&
   [ -d "$src_dir/.git" ] &&
   [ "$(git -C "$src_dir" rev-parse HEAD 2>/dev/null || true)" = "$rev" ] &&
   [ -z "$(git -C "$src_dir" status --porcelain 2>/dev/null || echo dirty)" ]; then
    emit_env "$bin_path" "$lib_dir"
    exit 0
fi

mkdir -p "$bin_dir"
if [ ! -d "$src_dir/.git" ]; then
    rm -rf "$src_dir"
    git init -q "$src_dir" >&2
    git -C "$src_dir" remote add origin "$repo" >&2
else
    git -C "$src_dir" remote set-url origin "$repo" >&2
fi

if ! git -C "$src_dir" rev-parse --verify "${rev}^{commit}" >/dev/null 2>&1; then
    git -C "$src_dir" fetch --depth 1 origin "$rev" >&2 || git -C "$src_dir" fetch origin >&2
fi
git -C "$src_dir" checkout --detach --force "$rev" >&2
git -C "$src_dir" clean -fdx -q >&2
actual_rev=$(git -C "$src_dir" rev-parse HEAD)
[ "$actual_rev" = "$rev" ] || fail "commit mismatch: expected $rev, got $actual_rev"
[ -d "$lib_dir" ] || fail "missing koto stdlib directory: $lib_dir"

rm -f "$rev_stamp"
export KIZU_LIB_DIR=${KIZU_LIB_DIR:-$root/lib/kizu}
(cd -- "$src_dir" && "$kizu_abs" build --target native --opt -o "$bin_path" .) >&2
[ -f "$bin_path" ] && [ -x "$bin_path" ] || fail "failed to build $bin_path"
printf '%s\n' "$expected_stamp" > "$rev_stamp"

emit_env "$bin_path" "$lib_dir"
