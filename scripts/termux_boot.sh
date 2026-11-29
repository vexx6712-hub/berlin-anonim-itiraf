#!/data/data/com.termux/files/usr/bin/bash
# ~/.termux/boot/anonim_itiraf.sh olarak kopyalanır; telefon açılınca botu başlatır.
termux-wake-lock 2>/dev/null
sleep 20
bash "$HOME/anonim-itiraf/scripts/termux.sh" baslat >> "$HOME/anonim-itiraf/logs/boot.log" 2>&1
