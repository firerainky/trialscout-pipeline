#!/bin/sh
# Run from the repository root. Scan the current snapshot as well as fork changes.
set -eu
base=9bc5fe91d8d7f6597bbc9ae47c120bffc764cdc5
git merge-base --is-ancestor "$base" HEAD
tmp=$(mktemp -d)
trap 'rm -r "$tmp"' EXIT
mkdir "$tmp/source"
git archive HEAD > "$tmp/head.tar"
tar -xf "$tmp/head.tar" -C "$tmp/source"
gitleaks dir --redact=100 "$tmp/source"
gitleaks git --redact=100 --log-opts="--full-history -m $base..HEAD" .
npm audit --prefix tool --package-lock-only --audit-level=moderate
uv export --project pipeline --locked --no-emit-project --no-header --no-annotate > "$tmp/python.txt"
uvx --python 3.12 pip-audit==2.10.1 --disable-pip --require-hashes -r "$tmp/python.txt"
