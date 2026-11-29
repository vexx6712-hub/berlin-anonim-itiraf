from __future__ import annotations

import re

from anonim_itiraf.security import escape_html

WELCOME = (
    "Anonim İtiraf Botu’na hoş geldin! "
    "İtiraflarını seçtiğin Telegram grubunda anonim veya isimli paylaşabilir, "
    "itiraflarına gelen yanıtları özel sohbetinden takip edebilirsin."
)


BOT_NAME = "Anonim İtiraf Botu"

BOT_SHORT_DESCRIPTION = (
    "Düşünceler özgür, kimlik gizli. İtirafını seçtiğin grupta anonim paylaş, yanıtları özelden takip et."
)

BOT_DESCRIPTION = (
    "Anonim İtiraf Botu’na hoş geldin!\n\n"
    "İtiraflarını bağlı olduğun Telegram grubunda anonim veya isimli paylaşabilir, "
    "gelen yanıtları özel sohbetinden takip edebilirsin.\n\n"
    "• Her grup kendi ayarlarıyla çalışır\n"
    "• Anonim ya da isimli paylaşım senin seçimin\n"
    "• İtirafına gelen yanıtlar sana özelden bildirilir\n"
    "• Özelden cevap yaz, bot grupta anonim yayımlasın\n\n"
    "Başlamak için BAŞLAT düğmesine dokun."
)


NO_GROUP_TEXT = (
    "Bağlı ve yayına açık grubun yok.\n"
    "Botun bulunduğu grupta /itiraf yaz veya grup mesajındaki “Anonim itiraf gönder” düğmesine bas. "
    "Üyeliğin Telegram’dan kontrol edilir ve o gruba otomatik bağlanırsın."
)


def group_entry_text() -> str:
    return (
        "<b>Anonim İtiraf Botu bu gruba bağlandı.</b>\n\n"
        "İtirafını kimliğin gizli kalarak bu gruba gönderebilirsin. Aşağıdaki düğmeye bas; "
        "bot seni özelden karşılar ve bu gruba otomatik bağlar. İtirafın yalnızca bu grupta yayımlanır.\n\n"
        "Düğmeyi yeniden görmek için grupta /itiraf yaz."
    )


def format_no(number: int) -> str:
    if 0 <= number < 10000:
        return f"#{number:04d}"
    return f"#{number}"


def how_it_works() -> str:
    return (
        "<b>Nasıl çalışır?</b>\n"
        "1. Bir grup seç.\n"
        "2. İtirafını yaz.\n"
        "3. Anonim veya isimli paylaşım seç.\n"
        "4. Önizle ve onayla.\n"
        "5. İtirafın grubun yayın ayarına göre yayımlansın.\n"
        "6. İtirafına yanıt gelirse bot sana özelden bildirim göndersin.\n"
        "7. İstersen bildirimden cevap yaz; bot cevabını gruba anonim olarak iletsin."
    )


def privacy_text() -> str:
    return (
        "<b>Gizlilik ve güvenlik</b>\n"
        "Anonim paylaşımda grubun gördüğü mesajı bot gönderir. Adın, kullanıcı adın, "
        "profil fotoğrafın ve hesap bağlantın o mesaja eklenmez.\n\n"
        "Bu anonimlik grup üyelerine karşıdır. Botu çalıştıran kişi ve bot sahibi, "
        "sistemin işlemesi, kötüye kullanımın incelenmesi ve yasal talepler için "
        "veritabanındaki Telegram kullanıcı kimliğini, itiraf metnini ve yanıtları "
        "teknik olarak görebilir. Bunu gizlemiyoruz.\n\n"
        "İsimli paylaşımda yalnızca senin onayladığın görünen ad yazılır. Kullanıcı adın "
        "ve profil bağlantın eklenmez. Mesaj senin hesabından gönderilmiş gibi yapılmaz.\n\n"
        "Botu başlatmadıysan veya engellediysen özelden bildirim ulaşamaz. "
        "Telegram’ın kendi kayıtları ve cihazın ağ kayıtları bu botun dışında olabilir. "
        "Mutlak anonimlik yoktur."
    )


def rules_text() -> str:
    return (
        "<b>Kurallar</b>\n"
        "• Başkasının adresini, telefonunu, hesabını veya özel bilgisini paylaşma.\n"
        "• Tehdit, nefret, taciz ve çocuklara yönelik içerik yasaktır.\n"
        "• Spam ve reklam grup sınırlarına takılır.\n"
        "• Anonimlik, başkasına zarar verme hakkı vermez.\n"
        "• İhlaller silinir ve hesap geçici olarak kısıtlanabilir."
    )


def help_text() -> str:
    return (
        "<b>Yardım</b>\n"
        "/start — karşılama\n"
        "/confess — itiraf gönder\n"
        "/myconfessions — kendi itirafların\n"
        "/notifications — yanıt bildirimlerini aç veya kapat\n"
        "/report — şikâyet veya itiraz\n"
        "/help — bu liste\n"
        "/groups — yöneticiler için gruplar\n"
        "/settings — yöneticiler için ayar özeti\n"
        "/admin — yönetim menüsü\n"
        "/setup — yalnızca ilk sahip kurulumu\n\n"
        "İtiraz için özel sohbette <code>/report itiraz metnin</code> yaz.\n"
        "Başka birinin itirafları bu komutlarla gösterilmez."
    )


def start_text(first_visit: bool) -> str:
    if not first_visit:
        return WELCOME
    return f"{WELCOME}\n\n{how_it_works()}\n\nAyrıntıları aşağıdaki düğmelerden tekrar açabilirsin."


DIVIDER = "━━━━━━━━━━━━━━"


def quote(body: str) -> str:
    tag = "blockquote expandable" if len(body) > 350 or body.count("\n") > 6 else "blockquote"
    return f"<{tag}>{escape_html(body.strip())}</blockquote>"


def render_confession(number: int, body: str, identity: str, display_name: str | None) -> str:
    if identity == "named" and display_name:
        who = f"✍️ <b>{escape_html(display_name)}</b>"
    else:
        who = "🎭 <b>Anonim</b>"
    return (
        f"🕯 <b>İTİRAF {format_no(number)}</b>\n"
        f"{DIVIDER}\n"
        f"{quote(body)}\n"
        f"{who}\n"
        "<i>↩️ Yanıtla; itiraf sahibine gizlice iletilir.</i>"
    )


def render_author_reply(number: int, body: str) -> str:
    return (
        f"💬 <b>İTİRAF {format_no(number)} · SAHİBİNDEN YANIT</b>\n"
        f"{DIVIDER}\n"
        f"{quote(body)}\n"
        "🎭 <b>Anonim</b> · <i>itiraf sahibi</i>"
    )


def visible_length(html: str) -> int:
    text = re.sub(r"<[^>]+>", "", html)
    return len(text.replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&"))


def render_reply_notification(number: int, reply_body: str, group_title: str) -> str:
    return (
        "🔔 <b>İTİRAFINA YENİ YANIT</b>\n"
        f"{DIVIDER}\n"
        f"🕯 İtiraf {format_no(number)} · {escape_html(group_title)}\n"
        f"{quote(reply_body)}\n"
        "<i>Yanıtı yazanın kimliği bu bildirimde yer almaz.</i>"
    )


def render_preview(group_title: str, body: str, identity: str, display_name: str | None) -> str:
    who = "🎭 <b>Anonim</b>" if identity != "named" else f"✍️ <b>{escape_html(display_name or '')}</b>"
    return (
        f"👁 <b>ÖNİZLEME</b> · {escape_html(group_title)}\n"
        f"{DIVIDER}\n"
        f"{quote(body)}\n"
        f"{who}\n\n"
        "Gruba bu düzende düşecek. Onaylarsan grubun yayın ayarına göre işlenir."
    )


def message_link(chat_id: int, message_id: int, username: str | None) -> str:
    if username:
        return f"https://t.me/{username}/{message_id}"
    internal = str(chat_id)
    if internal.startswith("-100"):
        internal = internal[4:]
    else:
        internal = str(abs(chat_id))
    return f"https://t.me/c/{internal}/{message_id}"
