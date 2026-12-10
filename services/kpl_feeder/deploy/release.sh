#!/usr/bin/env bash
set -euo pipefail
repo="$(git -C "$(dirname "$0")" rev-parse --show-toplevel)"
root=/home/exedev/services/kpl-feeder
version="$(date +%Y%m%d)_$(git -C "$repo" rev-parse --short HEAD)"
dest="$root/releases/$version"
mkdir -p "$root/releases"
mkdir "$dest"
git -C "$repo" archive HEAD services/kpl_feeder | tar -x -C "$dest" --strip-components=2
ln -s "releases/$version" "$root/.current-$version"
mv -Tf "$root/.current-$version" "$root/current"
printf 'Released %s\n' "$dest"
