#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
set -a; . ../screen/pipeline.env; [ -f wheel.env ] && . ./wheel.env; set +a
exec flock -n .wheel.lock "${PY:-python3}" wheel.py "$@" >> "logs/$(date +%F).log" 2>&1
