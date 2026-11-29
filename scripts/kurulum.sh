#!/usr/bin/env bash
# Termux kurulumu: sanal ortam ve paketler. pip yükseltilmez.
cd "$(dirname "$0")/.."
export ANDROID_API_LEVEL="$(getprop ro.build.version.sdk 2>/dev/null || echo 24)"
export CARGO_BUILD_JOBS=4
mkdir -p logs
{
  echo "baslangic $(date)"
  [ -d .venv ] || python -m venv .venv
  .venv/bin/python -m pip install --no-input -r requirements.txt
  echo "KURULUM_BITTI kod=$? $(date)"
} > logs/kurulum.log 2>&1
