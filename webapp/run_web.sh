#!/usr/bin/env bash
# Cổng quản lý web: ./webapp/run_web.sh  (mở http://<ip-pi>:8000 trên laptop/điện thoại cùng mạng)
cd "$(dirname "$0")/.."
PY=./venv/bin/python
[ -x "$PY" ] || PY=python3
echo "Mo tren laptop: http://$(hostname -I | awk '{print $1}'):${PORT:-8000}"
exec "$PY" webapp/app.py
