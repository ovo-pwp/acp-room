#!/usr/bin/env bash
set -eu
cd -- "$(dirname -- "$0")"
if [ -x .venv/bin/python ]; then
  py=".venv/bin/python"
elif command -v python3 >/dev/null; then
  py=python3
elif command -v python >/dev/null; then
  py=python
else
  echo '请安装 Python 3.10 或更高版本（含 venv 和 pip）后重试。' >&2
  exit 1
fi
exec "$py" -B -X utf8 quickstart.py "$@"
