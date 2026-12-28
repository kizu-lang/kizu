#!/usr/bin/env sh
# Builds the darwin-arm64 release archive of a tag on an Apple Silicon Mac,
# the way .github/workflows/release.yml builds the other targets, and
# smoke-tests it from the extracted archive:
#
#   scripts/release-darwin.sh <tag> [--upload]
#
# The Darwin link needs the macOS SDK and Apple's ld, so this target is built
# on a Mac rather than on a GitHub-hosted runner. The tag is cloned fresh from
# GitHub into a temporary directory, so the binary names the tag's revision
# and never says `modified`. The archive is left in target/release/ and its
# digest is printed in the form scripts/seed.txt pins. --upload attaches it to
# the tag's GitHub Release, which release.yml creates; without it nothing
# leaves the machine.
set -eu

repo="kizu-lang/kizu"
usage() {
  echo "usage: $0 <tag> [--upload]" >&2
  exit 2
}

tag=''
upload=''
for arg in "$@"; do
  case "$arg" in
    --upload) upload=1 ;;
    -*) usage ;;
    *)
      if [ -n "$tag" ]; then usage; fi
      tag="$arg"
      ;;
  esac
done
if [ -z "$tag" ]; then usage; fi
if ! echo "$tag" | grep -Eq '^v[0-9]+\.[0-9]+\.[0-9]+$'; then
  echo "error: tag must look like v0.1.2" >&2
  exit 2
fi
if [ "$(uname -s) $(uname -m)" != "Darwin arm64" ]; then
  echo "error: darwin-arm64 is built on an Apple Silicon Mac" >&2
  exit 1
fi

root="$(cd "$(dirname "$0")/.." && pwd)"
work="$(mktemp -d "${TMPDIR:-/tmp}/kizu-release-darwin.XXXXXX")"
trap 'rm -rf "$work"' EXIT
trap 'exit 1' HUP INT TERM

git -c advice.detachedHead=false clone -q --depth 1 --branch "$tag" \
  "https://github.com/$repo.git" "$work/src"
cd "$work/src"

# The oldest macOS the binary loads on; without it the build would target the
# host's macOS.
export MACOSX_DEPLOYMENT_TARGET=15.0
export KIZU_CACHE_DIR="$work/cache"
export KIZU_RELEASE="$tag"
export KIZU_LIB_DIR="$work/src/lib/kizu"
scripts/bootstrap.sh --stage1-only
scripts/gen-selfhost-version.sh
name="kizu-$tag-darwin-arm64"
prefix="dist/$name"
mkdir -p "$prefix/bin" "$prefix/lib"
target/seed/stage1/bin/kizu cache embed-gen --lib-dir lib/kizu --out compiler/src/internal/embedded
target/seed/stage1/bin/kizu build --target native --opt -o "$prefix/bin/kizu" compiler
cp -R lib/kizu "$prefix/lib/kizu"
if grep -rqF "$HOME" "$prefix"; then
  echo "error: the archive names this machine's home directory" >&2
  exit 1
fi
archive="$work/src/dist/$name.tar.gz"
COPYFILE_DISABLE=1 tar --no-mac-metadata --no-xattrs --uid 0 --gid 0 --uname root --gname wheel \
  -C dist -czf "$archive" "$name"

unset KIZU_LIB_DIR
mkdir -p "$work/smoke" "$work/run"
tar -xzf "$archive" -C "$work/smoke"
kizu="$work/smoke/$name/bin/kizu"
hello="$work/src/examples/hello.kizu"
cd "$work/run"
line="$("$kizu" version)"
echo "$line"
case "$line" in
  *modified*) echo "error: the version line says modified" >&2; exit 1 ;;
  "kizu $tag ("*) ;;
  *) echo "error: the version line does not name $tag" >&2; exit 1 ;;
esac
KIZU_EMBED_TRACE_FILE=embedded.trace "$kizu" run "$hello"
grep -Eq '^KZCGPK01 hits=[1-9][0-9]*$' embedded.trace
grep -qx 'KZRT0001 none' embedded.trace
"$kizu" build --target wasm32-browser --emit esm -o browser "$hello"
test -f browser/app.wasm
test -f browser/app.mjs
"$kizu" init demo
"$kizu" run demo

mkdir -p "$root/target/release"
cp "$archive" "$root/target/release/"
echo "sha256 darwin-arm64 $(shasum -a 256 "$archive" | cut -d' ' -f1)"
echo "archive: $root/target/release/$name.tar.gz"
if [ -n "$upload" ]; then
  gh release upload "$tag" "$archive" --clobber -R "$repo"
fi
