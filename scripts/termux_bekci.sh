#!/usr/bin/env bash
# tmux içinde çalışır. Her 10 saniyede kodu kontrol eder: dosyalar değiştiyse yedek alıp bot ile API'yi
# yeni kodla yeniden başlatır (tünel ve panel adresi değişmez). Her dakika düşen süreci kaldırır.
# Gövde fonksiyon içinde: bash dosyayı baştan okuyup bitirir, betik çalışırken güncellenince bozulmaz.
ana() {
  cd "$(dirname "$0")/.." || exit 1
  export PYTHONPATH="$PWD/src"
  local PY=.venv/bin/python LOG=logs/bekci.log IZ=run/calisan_kod BEN=scripts/termux_bekci.sh
  mkdir -p logs run
  command -v termux-wake-lock >/dev/null 2>&1 && termux-wake-lock

  yaz() { echo "[$(date '+%F %T')] $*" >> "$LOG"; }
  parmak_izi() {
    {
      find src web/dist -type f \( -name '*.py' -o -name '*.sql' -o -name '*.js' -o -name '*.css' -o -name '*.html' \) \
        -not -path '*/__pycache__/*' -print0 | sort -z | xargs -0 md5sum
      md5sum .env requirements.txt
    } 2>/dev/null | md5sum | cut -d' ' -f1
  }

  local ben_ilk tur=0 simdi
  ben_ilk=$(md5sum "$BEN" | cut -d' ' -f1)
  yaz "bekçi açıldı"
  while true; do
    simdi=$(parmak_izi)
    if [ "$simdi" != "$(cat "$IZ" 2>/dev/null)" ]; then
      sleep 3
      if [ "$(parmak_izi)" != "$simdi" ]; then
        continue
      fi
      yaz "güncelleme algılandı"
      if ! "$PY" -m compileall -q src >/dev/null 2>&1; then
        yaz "YENİ KOD DERLENMEDİ; çalışan sürüme dokunulmadı"
        echo "$simdi" > "$IZ"
      else
        if [ requirements.txt -nt run/pip_tamam ]; then
          "$PY" -m pip install -q -r requirements.txt >> "$LOG" 2>&1 && touch run/pip_tamam
        fi
        "$PY" -m anonim_itiraf.ctl backup >> "$LOG" 2>&1
        "$PY" -m anonim_itiraf.ctl reload >> "$LOG" 2>&1
        echo "$simdi" > "$IZ"
        yaz "yeni kod devrede"
      fi
    fi
    if [ "$(md5sum "$BEN" | cut -d' ' -f1)" != "$ben_ilk" ]; then
      yaz "bekçi güncellendi, kendini yeniden açıyor"
      exec bash "$PWD/$BEN"
    fi
    if [ $((tur % 6)) -eq 0 ]; then
      "$PY" -m anonim_itiraf.ctl start 2>&1 | grep -v 'zaten çalışıyor\|^API:\|^Mini App:\|^Panel' >> "$LOG"
    fi
    tur=$((tur + 1))
    sleep 10
  done
}
ana "$@"
exit
