#!/usr/bin/env bash
set -euo pipefail
export PYTHONPATH="${ENGINE_CORE_SRC:-/home/exedev/repos/engine_core/src}${PYTHONPATH:+:$PYTHONPATH}"
exec "${ENGINE_PYTHON:-/home/exedev/services/engine-next/shared/venv/bin/python}" -m engine_core.market_feed_switch "$@"
