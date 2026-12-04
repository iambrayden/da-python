#!/bin/bash
set -euo pipefail

root="$(cd "$(dirname "$0")" && pwd)"
src="$root/pyapps"
out="$root/pyapps.tar.gz"
stage="$(mktemp -d)"
trap 'rm -rf "$stage"' EXIT

cp -R "$src/." "$stage/"
find "$stage" -name '__pycache__' -prune -exec rm -rf {} +
rm -rf "$stage/spool"
find "$stage" -type d -exec chmod 0755 {} +
find "$stage" -type f -exec chmod 0644 {} +
chmod 0755 "$stage"/user/* "$stage"/admin/* "$stage"/hooks/*.sh "$stage"/scripts/*.sh "$stage/helper/pyappsd"

tar --sort=name --owner=0 --group=0 --numeric-owner --mtime='2026-01-01 00:00:00' \
    -C "$stage" -czf "$out" .
printf 'built %s (%s bytes)\n' "$out" "$(stat -c %s "$out")"
