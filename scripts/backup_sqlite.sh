#!/bin/sh
# Run inside the agent container or pass a local database and destination directory.
set -eu
umask 077
db=${1:-/data/db.sqlite3}
out=${2:-/data/backups}
[ -f "$db" ] || { echo "SQLite source missing" >&2; exit 1; }
mkdir -p "$out"
out=$(cd "$out" && pwd -P)
case "$out" in *"'"*) echo "Invalid backup path" >&2; exit 1;; esac
temp=$(mktemp "$out/.snapshot.XXXXXX")
trap 'rm -f "$temp" "$temp.gz"' EXIT
trap 'exit 1' HUP INT TERM
sqlite3 -readonly -bail "$db" ".timeout 15000" ".backup '$temp'"
[ "$(sqlite3 -readonly "$temp" 'PRAGMA quick_check;')" = ok ]
gzip -c "$temp" > "$temp.gz"
gzip -t "$temp.gz"
target="$out/lead-desk-$(date -u +%Y%m%dT%H%M%SZ)-$$.sqlite3.gz"
mv "$temp.gz" "$target"
find "$out" -maxdepth 1 -type f -name 'lead-desk-????????T??????Z-*.sqlite3.gz' -mmin +10080 -delete
printf '%s\n' "$target"
