#!/usr/bin/env bash
# Chạy app: http://localhost:8770 (đổi cổng: PORT=9000 ./run.sh)
cd "$(dirname "$0")" && exec uv run --no-dev server.py
