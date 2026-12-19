#!/usr/bin/env sh
set -eu

root="$(cd "$(dirname "$0")/.." && pwd)"
cd "$root"

if [ "$#" -ge 1 ]; then
  kizu="$1"
else
  kizu="$root/target/seed/stage1/bin/kizu"
fi

case "$kizu" in
  /*) ;;
  *) kizu="$root/$kizu" ;;
esac

if [ ! -x "$kizu" ]; then
  echo "check-incremental-soundness: missing executable $kizu" >&2
  exit 1
fi

export KIZU_LIB_DIR="$root/lib/kizu"

tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT

pkg="$tmp/app"
warm_cache="$tmp/cache-warm"
mkdir -p "$pkg/src/users" "$pkg/src/visits" "$pkg/src/report" "$warm_cache" "$tmp/warm" "$tmp/cold"
for leaf in 0 1 2 3 4 5 6 7; do
  mkdir -p "$pkg/src/leaf$leaf"
  cat > "$pkg/src/leaf$leaf/leaf$leaf.kizu" <<EOF
pub fn value() -> i64 {
    return $leaf;
}
EOF
done

hash_file() {
  if command -v sha256sum >/dev/null 2>&1; then
    sha256sum "$1" | awk '{ print $1 }'
  else
    shasum -a 256 "$1" | awk '{ print $1 }'
  fi
}

cat > "$pkg/kizu.toml" <<'EOF'
[package]
name = "app"
version = "0.1.0"

[modules]
paths = ["src"]
EOF

write_users() {
  cat > "$pkg/src/users/users.kizu" <<EOF
pub const LIMIT: i64 = $1;

pub struct User {
    pub id: i64,
    pub visits: i64,$2
}

pub enum Role {
    Admin,
    Member,$3
}

pub fn label() -> []u8 {
    return "$4";
}

pub fn largest<T>(a: T, b: T) -> T {
    if a > b {
        return $5;
    }
    return b;
}

pub fn make(id: i64$6) -> User {
    return User { id: id, visits: $7$8 };
}
EOF
}

write_visits() {
  cat > "$pkg/src/visits/visits.kizu" <<EOF
import app::users;

pub fn total(alice: users::User, bob: users::User) -> i64 {
    var sum = alice.visits + bob.visits;
    for 0..users::LIMIT |i| {
        sum = sum + i;
    }
    return $1;
}

pub fn weight(role: users::Role) -> i64 {
    match role {
        Admin => return 10,
        Member => return 1,
    }
}
EOF
}

write_report() {
  cat > "$pkg/src/report/report.kizu" <<EOF
import app::users;
import app::visits;

pub fn score() -> i64 {
    let alice = users::make(1$1);
    let bob = users::make(2$1);
    let both = visits::total(alice, bob);
    let best = users::largest<i64>(alice.visits, bob.visits);
    return both + best + visits::weight(users::Role::Admin)$2;
}

pub fn name() -> []u8 {
    return users::label();
}
EOF
}

cat > "$pkg/src/main.kizu" <<'EOF'
import app::leaf0;
import app::leaf1;
import app::leaf2;
import app::leaf3;
import app::leaf4;
import app::leaf5;
import app::leaf6;
import app::leaf7;
import app::report;
import std::mem;

pub fn main() -> void {
    let shown = report::name();
    print(report::score());
    print(mem::len(shown));
    print(leaf0::value() + leaf1::value() + leaf2::value() + leaf3::value() + leaf4::value() + leaf5::value() + leaf6::value() + leaf7::value());
    return;
}
EOF

base_state() {
  write_users 3 "" "" "alice" "a" "" "id * 2" ""
  write_visits "sum"
  write_report "" ""
}

run_cmd() {
  mode="$1"
  label="$2"
  shift 2
  out="$tmp/$mode/$label"
  set +e
  if [ "$mode" = "warm" ]; then
    KIZU_CACHE_DIR="$warm_cache" "$kizu" "$@" >"$out.stdout" 2>"$out.stderr"
  else
    rm -rf "$tmp/cache-cold"
    mkdir -p "$tmp/cache-cold"
    for seed in "$warm_cache"/compiler-digest-*.v1 "$warm_cache"/darwin-sdk-*.v1; do
      [ -f "$seed" ] && cp "$seed" "$tmp/cache-cold/"
    done
    KIZU_CACHE_DIR="$tmp/cache-cold" "$kizu" "$@" >"$out.stdout" 2>"$out.stderr"
  fi
  echo "$?" >"$out.code"
  set -e
  for stream in stdout stderr; do
    sed "s#$tmp/$mode/#OUT/#g" "$out.$stream" >"$out.$stream.tmp"
    mv "$out.$stream.tmp" "$out.$stream"
  done
}

run_all() {
  mode="$1"
  run_cmd "$mode" check check "$pkg"
  run_cmd "$mode" check-again check "$pkg"
  run_cmd "$mode" ir ir "$pkg"
  rm -f "$tmp/$mode/unit.o" "$tmp/$mode/app"
  run_cmd "$mode" unit build --target native --emit unit-obj -o "$tmp/$mode/unit.o" "$pkg"
  run_cmd "$mode" exe build --target native -o "$tmp/$mode/app" "$pkg"
  run_cmd "$mode" exe-again build --target native -o "$tmp/$mode/app" "$pkg"
}

same_file() {
  if ! cmp -s "$1" "$2"; then
    echo "check-incremental-soundness: MISMATCH in $3: $1 differs from $2" >&2
    diff "$1" "$2" >&2 || true
    exit 1
  fi
}

compare_state() {
  state="$1"
  run_all warm
  run_all cold
  for label in check check-again ir unit exe exe-again; do
    same_file "$tmp/warm/$label.code" "$tmp/cold/$label.code" "$state $label exit code"
    same_file "$tmp/warm/$label.stdout" "$tmp/cold/$label.stdout" "$state $label stdout"
    same_file "$tmp/warm/$label.stderr" "$tmp/cold/$label.stderr" "$state $label stderr"
  done
  for artifact in unit.o app; do
    if [ -f "$tmp/cold/$artifact" ] || [ -f "$tmp/warm/$artifact" ]; then
      if [ ! -f "$tmp/cold/$artifact" ] || [ ! -f "$tmp/warm/$artifact" ]; then
        echo "check-incremental-soundness: MISMATCH in $state: $artifact exists on one side only" >&2
        exit 1
      fi
      warm_hash="$(hash_file "$tmp/warm/$artifact")"
      cold_hash="$(hash_file "$tmp/cold/$artifact")"
      if [ "$warm_hash" != "$cold_hash" ]; then
        echo "check-incremental-soundness: MISMATCH in $state: $artifact warm $warm_hash cold $cold_hash" >&2
        exit 1
      fi
    fi
  done
  echo "check-incremental-soundness: $state ok ($(cat "$tmp/cold/check.code") $(tr -d '\n' <"$tmp/cold/check.stdout"))"
}

expect_check_code() {
  got="$(cat "$tmp/cold/check.code")"
  if [ "$got" != "$2" ]; then
    echo "check-incremental-soundness: $1 expected check exit $2, got $got" >&2
    cat "$tmp/cold/check.stderr" >&2
    exit 1
  fi
}

corrupt_records() {
  for record in "$warm_cache"/mod-v1/check-*.v1; do
    [ -f "$record" ] || continue
    case "$1" in
      truncate)
        head -c 40 "$record" >"$record.tmp"
        mv "$record.tmp" "$record"
        ;;
      flip)
        sed 's/app::users/app::usert/' "$record" >"$record.tmp"
        mv "$record.tmp" "$record"
        ;;
      version)
        sed '1s/.*/kizu-modcache-check-v0/' "$record" >"$record.tmp"
        mv "$record.tmp" "$record"
        ;;
      empty)
        : >"$record"
        ;;
    esac
  done
  if [ -f "$warm_cache/size-ledger.v1" ]; then
    printf 'kizu-cache-size-v1 x' >"$warm_cache/size-ledger.v1"
  fi
}

base_state
compare_state base
expect_check_code base 0

write_report "" " + 1"
compare_state body-edit
expect_check_code body-edit 0
compare_state body-edit-again

write_users 3 "" "" "alice" "a" ", start: i64" "id * 2 + start" ""
compare_state signature-edit
expect_check_code signature-edit 1
write_report ", 5" " + 1"
compare_state signature-fixed
expect_check_code signature-fixed 0

write_users 3 "
    pub level: i64," "" "alice" "a" ", start: i64" "id * 2 + start" ", level: 0"
compare_state struct-layout
expect_check_code struct-layout 0
write_users 3 "
    pub level: i64," "
    Guest," "alice" "a" ", start: i64" "id * 2 + start" ", level: 0"
compare_state enum-variant
expect_check_code enum-variant 1
write_users 3 "
    pub level: i64," "" "alice" "a" ", start: i64" "id * 2 + start" ", level: 0"
compare_state enum-restored
expect_check_code enum-restored 0

write_users 7 "
    pub level: i64," "" "alice" "a" ", start: i64" "id * 2 + start" ", level: 0"
compare_state const-edit
write_users 7 "
    pub level: i64," "" "alice" "a + a" ", start: i64" "id * 2 + start" ", level: 0"
compare_state generic-body-edit
write_users 7 "
    pub level: i64," "" "bob" "a + a" ", start: i64" "id * 2 + start" ", level: 0"
compare_state static-view-edit
expect_check_code static-view-edit 0

write_visits "sum + true"
compare_state error-introduced
expect_check_code error-introduced 1
compare_state error-again
write_visits "sum * 2"
compare_state error-recovered
expect_check_code error-recovered 0

for damage in truncate flip version empty; do
  corrupt_records "$damage"
  compare_state "corrupt-$damage"
  expect_check_code "corrupt-$damage" 0
  write_report ", 5" " + 3"
  compare_state "corrupt-$damage-edit"
  write_report ", 5" " + 1"
done

echo "check-incremental-soundness: ok"
