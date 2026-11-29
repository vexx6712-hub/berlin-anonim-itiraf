# Sorun giderme

## Bot cevap vermiyor

`logs/bot.log` dosyasına bak. `python -m anonim_itiraf.ctl status` sürecin bu projeye ait olup olmadığını söyler. Nabız `run/bot.heartbeat` içindedir.

Telegram `409` verirse aynı token başka bir yerde yoklama yapıyordur. Diğer kopyayı bu projenin durdurma komutuyla kapat. Başka botların süreçlerine dokunma.

## Panel Telegram’da açılmıyor

`MINI_APP_URL` boşsa ve hızlı tünel (`TUNNEL_MODE=quick`) açık değilse menü düğmesi konmaz. `ctl status` ile tünelin çalıştığına bak; açılan adres `logs/tunnel.log` içindedir. Tünel yeniden başlayınca adres değişir; bot sahibin düğmesini en geç 20 saniyede günceller. Telegram eski adresi önbellekte tutarsa sohbeti kapatıp yeniden aç.

Panel “yalnızca bot sahibi” diyorsa giriş yapan hesap `OWNER_TELEGRAM_ID` ile eşleşmiyordur. Bu bilerek böyledir; başka hesaplara panel açılmaz.

## Yönetim kilitli

Sahip kaydı yoksa API yönetim isteklerini reddeder. Özel sohbette `/setup` kullan. Kod `.env` içindeki `SETUP_CODE` değeridir. Beş hatalı denemeden sonra kısa süre kilitlenir.

Sahip kaydını yalnızca bu makinede sıfırlayabilirsin:

```bash
CONFIRM_RESET_OWNER=YES .venv/bin/python -m anonim_itiraf.ctl reset-owner
```

## Özelden bildirim gitmiyor

Kullanıcı bota `/start` demediyse veya botu engellediyse Telegram mesajı iletmez. Bu durumda kayıt başarısız olur. Kullanıcıya gönderilmiş gibi davranılmaz.

## Aynı itiraf iki kez yayımlandı mı

Yayın sırasında süreç kapanırsa kayıt `uncertain` olur ve kendiliğinden tekrar gönderilmez. Yönetici, çift mesaj riskini bilerek yeniden denemeyi seçer.

## Token sızdıysa

BotFather’dan tokenı iptal et, yenisini yalnızca `.env` dosyasına yaz, botu yeniden başlat. Eski tokenu sohbetlerde ve yedeklerde bırakma. `.env` Git’e girmez.

## Geri yükleme

Bot ve API duruyken `restore backups/dosya.db --yes` çalışır. Mevcut veritabanının kopyası `backups/before-restore-...db` olarak kalır. Dosya bütünlük kontrolünden geçmezse değiştirilmez.

## Arayüz 503

`web/dist/index.html` yoksa API arayüzü sunmaz. Bilgisayarda `cd web && npm install && npm run build` çalıştır. Termux’ta Node yoksa derlenmiş `web/dist` klasörünü projeyle birlikte kopyala.
