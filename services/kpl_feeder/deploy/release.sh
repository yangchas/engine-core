#!/usr/bin/env bash
set -euo pipefail
repo="$(git -C "$(dirname "$0")" rev-parse --show-toplevel)"
root="${KPL_FEEDER_ROOT:-/home/exedev/services/kpl-feeder}"
version="$(date +%Y%m%d)_$(git -C "$repo" rev-parse --short HEAD)"
dest="$root/releases/$version"
mkdir -p "$root/releases"
mkdir "$dest"
git -C "$repo" archive HEAD services/kpl_feeder | tar -x -C "$dest" --strip-components=2
if ! (cd "$dest" && "${KPL_FEEDER_VENV_PY:-/home/exedev/services/kpl-feeder/venv/bin/python}" -c 'import py_compile; py_compile.compile("kpl_feeder_daemon.py", doraise=True); import kpl_feeder_daemon, proto.schema_pb2, redis, taos; from kaipanla_plate import socket_proto; assert socket_proto.PROTOCOL_API_VERSION == "1"'); then
    rm -rf -- "$dest"
    echo "Release smoke check failed" >&2
    exit 1
fi
ln -s "releases/$version" "$root/.current-$version"
mv -Tf "$root/.current-$version" "$root/current"
printf 'Released %s\n' "$dest"
