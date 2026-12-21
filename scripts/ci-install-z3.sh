#!/usr/bin/env sh
set -eu
venv="${RUNNER_TEMP:?}/z3"
python3 -m venv "$venv"
printf '%s\n' 'z3-solver==5.4.1.0 --hash=sha256:e680ce083683abca5d07c3e55c2f620ff9a29cb91c548eeeea27ae29e8060522' > "$venv/requirements.txt"
"$venv/bin/pip" install --quiet --only-binary=:all: --require-hashes -r "$venv/requirements.txt"
"$venv/bin/z3" --version
echo "$venv/bin" >> "${GITHUB_PATH:?}"
