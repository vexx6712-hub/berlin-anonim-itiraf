# Anonim İtiraf Botu

Telegram içinde anonim veya isimli itiraf paylaşan bot ve yönetim paneli. Bot Python ile, panel Telegram Mini App olarak çalışır. Veriler ilk sürümde SQLite dosyasında durur.

## Tek başlangıç

Termux:

```bash
bash scripts/start.sh
```

Windows:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\start.ps1
```

Durdurmak için aynı klasörde `bash scripts/stop.sh` veya `powershell -ExecutionPolicy Bypass -File scripts\stop.ps1`. Bu komutlar yalnızca bu projenin kendi PID dosyasındaki süreci kapatır. Komut satırında bu proje yolu ve `anonim_itiraf.bot` veya `anonim_itiraf.api` yoksa sürece dokunulmaz.

## İlk kurulum

1. `.env.example` dosyasını `.env` yap.
2. `BOT_TOKEN` değerini BotFather’dan aldığın token ile doldur. Tokenu sohbete, koda veya loga yazma.
3. `SETUP_CODE` ve `SESSION_SECRET` için uzun rastgele değerler koy.
4. Botu başlat. Sahip kimliği boşsa panel yönetim işlemlerine kapalı kalır.
5. Telegram’da bota özelden `/setup` yaz. `.env` içindeki `SETUP_CODE` değerini gir. İlk doğru kodu giren kişi bot sahibi olur. Başka kimseye otomatik sahiplik verilmez.
6. Botu gruba ekle (paneldeki “Grup Ekle” düğmesi botu yönetici izinleriyle ekler). Bağlanma otomatiktir:
   - Sen veya `group_admin` rolündeki bir yönetici eklerse grup hemen aktif olur. Yönetici eklediyse o grup kendi yetki alanına da eklenir.
   - Başka biri eklerse grup kapalı kalır ve sana özelden “Onayla / Reddet” sorulur.
   - Aktif olan gruba “Anonim itiraf gönder” düğmeli bir mesaj gönderilir. Grupta `/itiraf` yazınca düğme tekrar gelir.
7. Üyeler kendiliğinden bağlanır. Grupta yazan veya gruba katılan kişi o gruba kaydedilir. Düğmeye basan veya özelden `/confess` yazan kişinin üyeliği Telegram’dan kontrol edilir. Her itiraf yalnızca seçilen grupta yayımlanır; gruplar birbirinin itirafını, ayarını ve yöneticisini görmez.

Botun gruptaki her mesajı görmesi için yönetici olması gerekir (Telegram’ın gizlilik modu). Yönetici değilse üyeler yine düğme veya `/confess` ile bağlanır.

Komut menüleri:

- Bot sahibi: tüm yönetim komutları ve “Panel” düğmesi.
- Panelden eklenen aktif yöneticiler: `/admin`, `/groups`, `/settings`. Panel düğmesi yok.
- Diğer kullanıcılar: yalnızca `/start`, `/confess`, `/myconfessions`, `/notifications`, `/report`, `/help`.
- Grup içinde herkes: yalnızca `/itiraf` ve `/report`.

Yöneticiyi pasif yapınca yönetim komutları en geç 20 saniyede menüsünden kalkar. Yetki her işlemde sunucuda ayrıca kontrol edilir.

## Mini App

Telegram Mini App yalnızca HTTPS adresiyle açılır.

Panel yalnızca bot sahibine açıktır (`MINI_APP_OWNER_ONLY=1`). Sahip `.env` içindeki `OWNER_TELEGRAM_ID` ile belirlenir; bu kurulumda sahip @your_support_handle hesabıdır. `Panel` menü düğmesi sadece sahibin özel sohbetine konur. Diğer kullanıcılar menüde yalnızca komut listesini görür ve yönetim komutları onlara listelenmez. Biri panel adresini başka yoldan açsa bile API, Telegram imzasını doğrular ve sahip değilse oturum vermez (403).

Hızlı tünel: `TUNNEL_MODE=quick` ve `MINI_APP_URL` boşken `ctl start`, `cloudflared` ile bir `https://…trycloudflare.com` adresi açar. Bot bu adresi her 20 saniyede kontrol edip sahibin düğmesini günceller. Adres her yeniden başlatmada değişir ve bu ücretsiz tünelin çalışma süresi garantisi yoktur. Kalıcı bir alan adın varsa onu `MINI_APP_URL` içine `https://` ile yaz; o zaman tünel başlatılmaz.

`cloudflared` kurulumu:

- Termux: `pkg install cloudflared`
- Windows: `cloudflared.exe` dosyasını proje içindeki `tools/` klasörüne koy (git dışında tutulur).

Tünel yokken menü düğmesi eklenmez; komutlar yine çalışır.

`HOST` Termux’ta `127.0.0.1` kalmalı. Render gibi bir platformda `HOST=0.0.0.0` ve platformun verdiği `PORT` kullanılır.

## Komutlar

`/start` `/help` `/setup` `/settings` `/groups` `/confess` `/myconfessions` `/notifications` `/report` `/admin`

Kullanıcı yalnızca kendi itiraflarını görür. Yönetici işlemleri sunucuda izinle kontrol edilir.

## İçerik filtresi

İtiraf metni, görünen ad ve anonim cevaplar +18 ve çocuk istismarı kelimelerine karşı taranır; eşleşen içerik kabul edilmez. Reşit olmayanla birlikte taciz/istismar geçen metinler (mağdur anlatımı olabilir) engellenmez, yönetici onayına düşer. Fotoğraf ve videolu itiraflar her zaman yönetici onayına gider; yöneticiye medyanın kendisi gönderilir. Bot sahibi kendi yasaklı kelimelerini özelden `/yasak ekle kelime` ve `/yasak sil kelime` ile yönetir.

Grup yöneticileri (o grubun onaylayıcıları) kendi gruplarında sınırsız ve onaysız paylaşır. Yayımlanan her itiraf, yazarı dışındaki yöneticilere ve bot sahibine “🗑 Sil” düğmesiyle özelden düşer.

## Bot profili

```bash
.venv/bin/python -m anonim_itiraf.ctl brand
```

Bot adını, açıklamayı, kısa açıklamayı (bio) ve `assets/brand/avatar.jpg` profil fotoğrafını Telegram’a yazar. Metinler `src/anonim_itiraf/texts.py` içindedir.

## Yedek

```bash
.venv/bin/python -m anonim_itiraf.ctl backup
.venv/bin/python -m anonim_itiraf.ctl restore backups/dosya.db --yes
```

Geri yüklemeden önce bot ve API durmuş olmalıdır. Yedekler `backups/` içindedir ve web kökünden sunulmaz.

## Sınırlar

Termux kapanırsa veya Android arka planı süreci keserse bot durur. Açılışta otomatik başlama için Termux:Boot ayrıca kurulmalıdır; bu depo onu varsaymaz. Aynı bot tokenı aynı anda tek yerde uzun yoklama yapabilir. Bu bilgisayarda çalışan kopyayı durdurmadan telefonda başlatma.
