#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."

if [[ ! -d .venv ]]; then
  python3 -m venv .venv
  .venv/bin/pip install -r requirements.txt
fi

if [[ ! -f .env ]]; then
  echo ".env yok. .env.example dosyasını kopyalayıp doldur."
  exit 1
fi

if [[ ! -f web/dist/index.html ]] && command -v npm >/dev/null 2>&1; then
  (cd web && npm install && npm run build)
fi

export PYTHONPATH="${PWD}/src${PYTHONPATH:+:$PYTHONPATH}"
exec .venv/bin/python -m anonim_itiraf.ctl start
