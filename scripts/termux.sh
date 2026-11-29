#!/usr/bin/env bash
# Termux yönetimi: ./scripts/termux.sh baslat|durdur|yeniden|durum|log
# Yalnızca "anonim-itiraf" tmux oturumunu ve bu projenin süreçlerini yönetir.
cd "$(dirname "$0")/.."
export PYTHONPATH="$PWD/src"
SESSION="anonim-itiraf"
PY=".venv/bin/python"

baslat() {
  if tmux has-session -t "$SESSION" 2>/dev/null; then
    echo "zaten çalışıyor"
  else
    tmux new-session -d -s "$SESSION" "bash $PWD/scripts/termux_bekci.sh"
    echo "başlatıldı"
  fi
  sleep 8
  durum
}

durdur() {
  tmux kill-session -t "$SESSION" 2>/dev/null
  "$PY" -m anonim_itiraf.ctl stop
}

durum() {
  "$PY" -m anonim_itiraf.ctl status
}

case "${1:-durum}" in
  baslat) baslat ;;
  durdur) durdur ;;
  yeniden) durdur; sleep 2; baslat ;;
  durum) durum ;;
  log) tail -n 40 logs/bot.log ;;
  *) echo "kullanım: $0 baslat|durdur|yeniden|durum|log"; exit 1 ;;
esac
