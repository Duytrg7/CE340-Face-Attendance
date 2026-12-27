#!/usr/bin/env bash
# Màn hình điểm danh: ./scripts/run_kiosk.sh  (chạy trên màn hình nối với Pi; Esc để thoát)
cd "$(dirname "$0")/.."
PY=./venv/bin/python
[ -x "$PY" ] || PY=python3
export DISPLAY="${DISPLAY:-:0}"
exec "$PY" scripts/kiosk.py "$@"
