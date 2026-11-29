import { useEffect, useMemo, useState } from "react";
import { ApiError, Confession, Group, Profile, api, authorName, authToken, openSession, setToken } from "./api";
import { BrandAvatar, GroupAvatar, Icon, IconBox, Toggle, ago } from "./ui";

type Route = { name: string; id?: number };
type Notify = (text: string, bad?: boolean) => void;

const STATUS: Record<string, string> = {
  all: "Tümü",
  pending: "Onay bekliyor",
  queued: "Kuyrukta",
  publishing: "Yayımlanıyor",
  published: "Yayımlandı",
  rejected: "Reddedildi",
  deleted: "Silindi",
  uncertain: "Doğrulanamadı",
  reviewing: "İnceleniyor",
  resolved: "Çözüldü",
  auto: "Otomatik yayın",
  approval: "Yönetici onayı",
  anonymous: "Anonim",
  named: "İsimli",
  stored: "Kaydedildi",
};

const ROLES = [
  ["group_admin", "Grup yöneticisi"],
  ["content_moderator", "İçerik moderatörü"],
  ["report_officer", "Şikâyet sorumlusu"],
  ["stats_viewer", "İstatistik görüntüleyici"],
] as const;

const ACTIVITY_STYLE: Record<string, [string, string]> = {
  confession: ["chat", "tone-green"],
  reply: ["reply", "tone-pink"],
  group: ["users", "tone-blue"],
  report: ["alert", "tone-red"],
  user: ["user", "tone-purple"],
  admin: ["shield", "tone-gold"],
  owner: ["crown", "tone-gold"],
  system: ["database", "tone-blue"],
};

function can(profile: Profile, permission: string) {
  return profile.permissions.includes(permission);
}

function readRoute(): Route {
  const parts = location.hash.replace(/^#\/?/, "").split("/").filter(Boolean);
  const id = parts[1] ? Number(parts[1]) : undefined;
  return { name: parts[0] || "welcome", id: Number.isFinite(id) ? id : undefined };
}

function go(name: string, id?: number) {
  location.hash = id ? `#/${name}/${id}` : `#/${name}`;
}

function openTelegram(url: string) {
  const webApp = window.Telegram?.WebApp;
  if (webApp?.openTelegramLink) webApp.openTelegramLink(url);
  else window.open(url, "_blank", "noopener");
}

function Loading({ text = "Yükleniyor…" }: { text?: string }) {
  return <p className="muted center pad">{text}</p>;
}

function Failure({ text }: { text: string }) {
  return <p className="error pad">{text}</p>;
}

export function App() {
  const [profile, setProfile] = useState<Profile | null>(null);
  const [bootError, setBootError] = useState("");
  const [route, setRoute] = useState<Route>(readRoute());
  const [toast, setToast] = useState<{ text: string; bad?: boolean } | null>(null);
  const notify: Notify = (text, bad = false) => setToast({ text, bad });

  useEffect(() => {
    const onHash = () => setRoute(readRoute());
    window.addEventListener("hashchange", onHash);
    openSession()
      .then((next) => {
        setToken(next.token);
        setProfile(next);
      })
      .catch((error: Error) => setBootError(error.message));
    return () => window.removeEventListener("hashchange", onHash);
  }, []);

  useEffect(() => {
    if (!toast) return;
    const timer = window.setTimeout(() => setToast(null), 3200);
    return () => window.clearTimeout(timer);
  }, [toast]);

  if (!profile) {
    return (
      <main className="app">
        <div className="sheet locked">
          <BrandAvatar size={120} />
          <h1>Anonim İtiraf Botu</h1>
          <p className="muted">Düşünceler özgür, kimlik gizli…</p>
          {bootError ? (
            <div className="banner"><Icon name="lock" /> {bootError}</div>
          ) : (
            <Loading text="Telegram kimliği doğrulanıyor…" />
          )}
        </div>
      </main>
    );
  }

  const admin = profile.role !== "user";
  const active = (names: string[]) => (names.includes(route.name) ? "on" : "");

  return (
    <main className="app">
      <div className="sheet">
        {route.name !== "welcome" && <TopBar profile={profile} route={route} />}
        {profile.setup_required && (
          <div className="banner">Bot sahibi henüz belirlenmedi. Yönetim kilitli. Özel sohbette /setup yaz.</div>
        )}
        {route.name === "welcome" && <Welcome profile={profile} admin={admin} />}
        {route.name === "home" && <Home profile={profile} admin={admin} />}
        {route.name === "groups" && <Groups />}
        {route.name === "group" && route.id && <GroupSettings id={route.id} notify={notify} />}
        {route.name === "confess" && <Confess profile={profile} notify={notify} />}
        {route.name === "inbox" && <Inbox notify={notify} />}
        {route.name === "reply" && route.id && <PrivateReply id={route.id} notify={notify} />}
        {route.name === "mine" && <Mine />}
        {route.name === "confessions" && <Confessions notify={notify} />}
        {route.name === "confession" && route.id && <ConfessionDetail id={route.id} notify={notify} />}
        {route.name === "users" && <Users notify={notify} />}
        {route.name === "reports" && <Reports notify={notify} />}
        {route.name === "stats" && <Stats />}
        {route.name === "system" && <System notify={notify} />}
        {route.name === "admins" && <Admins notify={notify} />}
        {route.name === "settings" && <Settings profile={profile} admin={admin} notify={notify} />}
      </div>
      {toast && <div className={toast.bad ? "toast bad" : "toast"} role="status">{toast.text}</div>}
      <nav className="nav">
        <button className={active(["welcome", "home"])} onClick={() => go("home")}><Icon name="home" /><span>Ana Sayfa</span></button>
        {admin ? (
          <button className={active(["groups", "group"])} onClick={() => go("groups")}><Icon name="users" /><span>Gruplar</span></button>
        ) : (
          <button className={active(["confess"])} onClick={() => go("confess")}><Icon name="chat" /><span>İtiraf</span></button>
        )}
        {admin ? (
          <button className={active(["stats"])} onClick={() => go("stats")}><Icon name="chart" /><span>İstatistik</span></button>
        ) : (
          <button className={active(["inbox", "reply"])} onClick={() => go("inbox")}><Icon name="bell" /><span>Yanıtlar</span></button>
        )}
        <button className={active(["settings", "system", "admins", "users", "reports", "confessions", "confession", "mine"])} onClick={() => go("settings")}>
          <Icon name="gear" /><span>Ayarlar</span>
        </button>
      </nav>
    </main>
  );
}

function TopBar({ profile, route }: { profile: Profile; route: Route }) {
  const root = ["home", "groups", "stats", "settings", "confess", "inbox"].includes(route.name);
  return (
    <header className="top">
      {root ? <BrandAvatar size={44} /> : <button className="back" onClick={() => history.back()} aria-label="Geri"><span>‹</span></button>}
      <div className="brand">
        <h1>{profile.role === "owner" ? <><Icon name="crown" size={15} /> {profile.user.first_name || "Bot sahibi"}</> : "Anonim İtiraf Botu"}</h1>
        <p>{profile.role_label}{profile.preview ? " · yerel önizleme" : ""}</p>
      </div>
      <span className="online"><i /> Online</span>
    </header>
  );
}

function Welcome({ profile, admin }: { profile: Profile; admin: boolean }) {
  return (
    <section className="welcome">
      <div className="welcome-glow">
        <BrandAvatar size={168} />
      </div>
      <h2>Anonim İtiraf Botu</h2>
      <p className="muted">Düşünceler özgür, kimlik gizli…</p>
      {profile.role === "owner" && (
        <div className="owner-badge">
          <Icon name="crown" size={26} />
          <span>BOT SAHİBİ</span>
          <b>{profile.user.first_name || profile.user.username || "Sahip"}</b>
        </div>
      )}
      <button className="panel-card" onClick={() => go(admin ? "home" : "confess")}>
        <IconBox name={admin ? "gear" : "chat"} tone="tone-red" />
        <span className="grow">
          <strong>{admin ? "Yönetici Paneli" : "İtiraf Gönder"}</strong>
          <small>{admin ? "Tüm gruplarınızı ve botunuzu yönetin" : "Bağlı olduğun grupta paylaş"}</small>
        </span>
        <Icon name="chevron" />
      </button>
    </section>
  );
}

function Home({ profile, admin }: { profile: Profile; admin: boolean }) {
  const [data, setData] = useState<Record<string, unknown> | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    api("/api/dashboard").then(setData).catch((err: Error) => setError(err.message));
  }, []);
  if (error) return <Failure text={error} />;
  if (!data) return <Loading />;
  if (!admin || data.mode !== "admin") {
    const groups = (data.linked_groups as Profile["linked_groups"]) || [];
    const replies = (data.recent_replies as Array<Record<string, string>>) || [];
    return (
      <>
        <div className="stats">
          <Stat icon="chat" tone="tone-blue" label="İtirafların" value={data.confessions} />
          <Stat icon="reply" tone="tone-pink" label="Gelen yanıt" value={data.replies} />
        </div>
        <section className="card">
          <div className="section-head"><h3>Bağlı grupların</h3></div>
          {groups.length === 0 && <p className="empty">Henüz grup bağlantın yok.</p>}
          {groups.map((group) => (
            <div className="list-row" key={group.id}>
              <GroupAvatar id={group.id} title={group.title} />
              <div className="grow"><strong>{group.title}</strong><small>{group.is_active ? "Açık" : "Kapalı"}</small></div>
            </div>
          ))}
        </section>
        <section className="card">
          <div className="section-head"><h3>Son yanıtlar</h3><button className="link" onClick={() => go("inbox")}>Tümünü Gör</button></div>
          {replies.length === 0 && <p className="empty">Henüz yanıt yok.</p>}
          {replies.map((item) => (
            <button className="list-row" key={item.id} onClick={() => go("reply", Number(item.confession_id))}>
              <IconBox name="reply" tone="tone-pink" />
              <div className="grow"><strong>{item.label}</strong><small>{item.body}</small></div>
              <time>{ago(item.created_at)}</time>
            </button>
          ))}
        </section>
      </>
    );
  }
  const activity = (data.activity as Array<Record<string, string>>) || [];
  const pending = Number(data.pending || 0);
  return (
    <>
      <div className="stats">
        <Stat icon="users" tone="tone-purple" label="Toplam Grup" value={data.groups} />
        <Stat icon="chat" tone="tone-blue" label="Toplam İtiraf" value={data.confessions} />
        <Stat icon="reply" tone="tone-pink" label="Toplam Yanıt" value={data.replies} />
        <Stat icon="user" tone="tone-cyan" label="Aktif Kullanıcı" value={data.active_users} hint="son 7 gün" />
      </div>
      {pending > 0 && (
        <button className="alert-row" onClick={() => go("confessions")}>
          <IconBox name="clock" tone="tone-gold" />
          <span className="grow"><strong>{pending} itiraf onay bekliyor</strong><small>İncelemek için dokun</small></span>
          <Icon name="chevron" />
        </button>
      )}
      <section className="card">
        <div className="section-head"><h3>Son Aktiviteler</h3><span className="muted small">{Number(data.active_groups || 0)} aktif grup</span></div>
        {activity.length === 0 && <p className="empty">Henüz kayıt yok.</p>}
        {activity.map((item, index) => {
          const [icon, tone] = ACTIVITY_STYLE[item.action.split(".")[0]] || ["chat", "tone-blue"];
          return (
            <div className="list-row" key={`${item.created_at}-${index}`}>
              <IconBox name={icon} tone={tone} />
              <div className="grow"><strong>{item.text}</strong><small>{item.group_title || "Sistem"}</small></div>
              <time>{ago(item.created_at)}</time>
            </div>
          );
        })}
      </section>
      <section className="card">
        <div className="section-head"><h3>Hızlı İşlemler</h3></div>
        <div className="quick">
          {can(profile, "confessions.moderate") && <QuickButton icon="clock" tone="tone-gold" label="Onaylar" onClick={() => go("confessions")} />}
          {can(profile, "users.manage") && <QuickButton icon="user" tone="tone-purple" label="Kullanıcılar" onClick={() => go("users")} />}
          {can(profile, "reports.manage") && <QuickButton icon="alert" tone="tone-red" label="Şikâyetler" onClick={() => go("reports")} />}
          {can(profile, "system.read") && <QuickButton icon="shield" tone="tone-blue" label="Sistem" onClick={() => go("system")} />}
        </div>
      </section>
    </>
  );
}

function Stat({ icon, tone, label, value, hint }: { icon: string; tone: string; label: string; value: unknown; hint?: string }) {
  return (
    <article className="stat">
      <IconBox name={icon} tone={tone} />
      <div>
        <span>{label}</span>
        <b>{Number(value || 0).toLocaleString("tr-TR")}</b>
        {hint && <small>{hint}</small>}
      </div>
    </article>
  );
}

function QuickButton({ icon, tone, label, onClick }: { icon: string; tone: string; label: string; onClick: () => void }) {
  return (
    <button className="quick-button" onClick={onClick}>
      <IconBox name={icon} tone={tone} />
      <span>{label}</span>
    </button>
  );
}

function Groups() {
  const [groups, setGroups] = useState<Group[] | null>(null);
  const [botName, setBotName] = useState("");
  const [error, setError] = useState("");
  useEffect(() => {
    api("/api/groups").then((data) => setGroups(data.groups)).catch((err: Error) => setError(err.message));
    api("/api/system").then((data) => setBotName(data.bot_username || "")).catch(() => undefined);
  }, []);
  function addGroup() {
    if (botName) openTelegram(`https://t.me/${botName}?startgroup=itiraf&admin=post_messages+delete_messages+pin_messages`);
  }
  if (error) return <Failure text={error} />;
  if (!groups) return <Loading text="Gruplar yükleniyor…" />;
  return (
    <section>
      <div className="title-row">
        <div>
          <h2 className="screen-title">Grup Yönetimi</h2>
          <p className="muted small">Tüm gruplarınızı buradan yönetin</p>
        </div>
        <button className="btn small" disabled={!botName} onClick={addGroup}><Icon name="plus" size={16} /> Grup Ekle</button>
      </div>
      {groups.length === 0 && <p className="empty card">Kayıtlı grup yok. “Grup Ekle” ile botu bir gruba yönetici olarak ekle.</p>}
      <div className="card flush">
        {groups.map((group) => (
          <button className="list-row group-row" key={group.id} onClick={() => go("group", group.id)}>
            <GroupAvatar id={group.id} title={group.title} />
            <div className="grow">
              <strong>{group.title}</strong>
              <small>{group.username ? `@${group.username}` : "Gizli grup"}</small>
              <small>{group.confession_count} itiraf · {group.reply_count} yanıt</small>
            </div>
            <span className={group.is_active ? "badge ok" : "badge bad"}>{group.is_active ? "Aktif" : "Pasif"}</span>
            <span className="row-icon"><Icon name="gear" size={18} /></span>
          </button>
        ))}
      </div>
    </section>
  );
}

function Stepper({ value, min, max, step = 1, onChange }: { value: number; min: number; max: number; step?: number; onChange: (next: number) => void }) {
  return (
    <span className="stepper">
      <button onClick={() => onChange(Math.max(min, value - step))} aria-label="Azalt">−</button>
      <b>{value}</b>
      <button onClick={() => onChange(Math.min(max, value + step))} aria-label="Artır">+</button>
    </span>
  );
}

function GroupSettings({ id, notify }: { id: number; notify: Notify }) {
  const [group, setGroup] = useState<Group | null>(null);
  const [error, setError] = useState("");
  const [link, setLink] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    api("/api/groups")
      .then((data) => {
        const found = (data.groups as Group[]).find((item) => item.id === id);
        if (!found) setError("Grup bulunamadı.");
        else setGroup(found);
      })
      .catch((err: Error) => setError(err.message));
  }, [id]);
  async function run(action: () => Promise<void>, fallback: string) {
    setBusy(true);
    try {
      await action();
    } catch (err) {
      notify(err instanceof Error ? err.message : fallback, true);
    } finally {
      setBusy(false);
    }
  }
  const save = () =>
    run(async () => {
      if (!group) return;
      const data = await api(`/api/groups/${id}`, {
        method: "PATCH",
        body: JSON.stringify({
          is_active: Boolean(group.is_active),
          publish_mode: group.publish_mode,
          allow_anonymous: Boolean(group.allow_anonymous),
          allow_named: Boolean(group.allow_named),
          allow_photo: Boolean(group.allow_photo),
          allow_voice: Boolean(group.allow_voice),
          allow_video: Boolean(group.allow_video),
          daily_limit: Number(group.daily_limit),
          hourly_limit: Number(group.hourly_limit),
          reply_hourly_limit: Number(group.reply_hourly_limit),
          max_text_length: Number(group.max_text_length),
          review_batch: Number(group.review_batch),
        }),
      });
      setGroup({ ...group, ...data.group });
      notify("Ayarlar kaydedildi.");
    }, "Kaydedilemedi.");
  const makeLink = () =>
    run(async () => {
      const data = await api(`/api/groups/${id}/links`, { method: "POST" });
      setLink(data.url || data.start_payload);
      notify("Bağlantı oluşturuldu. 7 gün geçerli.");
    }, "Bağlantı üretilemedi.");
  const revoke = () =>
    run(async () => {
      await api(`/api/groups/${id}/links/revoke`, { method: "POST" });
      setLink("");
      notify("Eski bağlantılar iptal edildi.");
    }, "İptal edilemedi.");
  const archive = () =>
    run(async () => {
      if (!window.confirm("Grup arşivlensin mi? Yeni itiraf alınmaz.")) return;
      await api(`/api/groups/${id}/archive`, { method: "POST" });
      notify("Grup arşivlendi.");
      go("groups");
    }, "Arşivlenemedi.");
  async function copyLink() {
    try {
      await navigator.clipboard.writeText(link);
      notify("Bağlantı kopyalandı.");
    } catch {
      notify("Kopyalanamadı. Bağlantıyı basılı tutup kopyala.", true);
    }
  }
  if (error) return <Failure text={error} />;
  if (!group) return <Loading text="Ayarlar yükleniyor…" />;
  const set = (patch: Partial<Group>) => setGroup({ ...group, ...patch });
  return (
    <section>
      <h2 className="screen-title"><span className="gold"><Icon name="shield" size={18} /></span> Grup Ayarları</h2>
      <div className="card group-head">
        <GroupAvatar id={group.id} title={group.title} />
        <div className="grow">
          <strong>{group.title}</strong>
          <small>{group.username ? `@${group.username}` : "Gizli grup"} · {group.confession_count} itiraf</small>
          <span className={group.is_active ? "badge ok" : "badge bad"}>{group.is_active ? "Aktif" : "Pasif"}</span>
        </div>
      </div>
      {!group.bot_can_post && <div className="banner">Botun bu grupta mesaj izni yok. Botu yönetici yap; yoksa yayın yapılmaz.</div>}
      {group.bot_can_post && !group.bot_is_admin && (
        <div className="banner">Bot bu grupta yönetici değil. Grubun üye listesi gizliyse Telegram üyelik doğrulamasına izin vermez ve üyeler “grup üyeliğin doğrulanamadı” uyarısı alır. Botu yönetici yap.</div>
      )}
      <div className="card flush settings">
        <div className="setting"><IconBox name="check" tone="tone-green" /><span className="grow">Grup aktif</span><Toggle label="Grup aktif" on={Boolean(group.is_active)} onChange={(next) => set({ is_active: next })} /></div>
        <div className="setting">
          <IconBox name="send" tone="tone-blue" />
          <span className="grow">Yayın modu</span>
          <span className="segmented">
            <button className={group.publish_mode === "auto" ? "on" : ""} onClick={() => set({ publish_mode: "auto" })}>Otomatik</button>
            <button className={group.publish_mode === "approval" ? "on" : ""} onClick={() => set({ publish_mode: "approval" })}>Onaylı</button>
          </span>
        </div>
        {group.publish_mode === "approval" && (
          <div className="setting">
            <IconBox name="bell" tone="tone-red" />
            <span className="grow"><strong>Bildirim eşiği</strong><small>{group.review_batch === 1 ? "Her itiraf anında sana ve onaylayıcılara özelden gider" : `${group.review_batch} itiraf birikince sana ve onaylayıcılara bildirim gider`}</small></span>
            <Stepper value={group.review_batch} min={1} max={50} onChange={(next) => set({ review_batch: next })} />
          </div>
        )}
        <div className="setting"><IconBox name="eye" tone="tone-purple" /><span className="grow">Anonim paylaşım</span><Toggle label="Anonim" on={Boolean(group.allow_anonymous)} onChange={(next) => set({ allow_anonymous: next })} /></div>
        <div className="setting"><IconBox name="user" tone="tone-purple" /><span className="grow">İsimli paylaşım</span><Toggle label="İsimli" on={Boolean(group.allow_named)} onChange={(next) => set({ allow_named: next })} /></div>
        <div className="setting"><IconBox name="image" tone="tone-cyan" /><span className="grow">Fotoğraf</span><Toggle label="Fotoğraf" on={Boolean(group.allow_photo)} onChange={(next) => set({ allow_photo: next })} /></div>
        <div className="setting"><IconBox name="mic" tone="tone-cyan" /><span className="grow">Ses</span><Toggle label="Ses" on={Boolean(group.allow_voice)} onChange={(next) => set({ allow_voice: next })} /></div>
        <div className="setting"><IconBox name="video" tone="tone-cyan" /><span className="grow">Video</span><Toggle label="Video" on={Boolean(group.allow_video)} onChange={(next) => set({ allow_video: next })} /></div>
        <div className="setting"><IconBox name="clock" tone="tone-gold" /><span className="grow">Günlük itiraf limiti</span><Stepper value={group.daily_limit} min={1} max={100} onChange={(next) => set({ daily_limit: next })} /></div>
        <div className="setting"><IconBox name="clock" tone="tone-gold" /><span className="grow">Saatlik limit</span><Stepper value={group.hourly_limit} min={1} max={50} onChange={(next) => set({ hourly_limit: next })} /></div>
        <div className="setting"><IconBox name="reply" tone="tone-pink" /><span className="grow">Yanıt saatlik limiti</span><Stepper value={group.reply_hourly_limit} min={1} max={50} onChange={(next) => set({ reply_hourly_limit: next })} /></div>
        <div className="setting"><IconBox name="chat" tone="tone-blue" /><span className="grow">En fazla karakter</span><Stepper value={group.max_text_length} min={50} max={4000} step={50} onChange={(next) => set({ max_text_length: next })} /></div>
        <button className="setting" disabled={busy} onClick={makeLink}><IconBox name="link" tone="tone-green" /><span className="grow">Grup bağlantısı</span><span className="muted small">Bağlantı oluştur</span><Icon name="chevron" /></button>
      </div>
      {link && (
        <div className="card">
          <p className="mono">{link}</p>
          <div className="actions">
            <button className="btn ghost small" onClick={copyLink}>Kopyala</button>
            <button className="btn ghost small" disabled={busy} onClick={revoke}>Eskileri iptal et</button>
          </div>
        </div>
      )}
      <Approvers groupId={id} notify={notify} />
      <div className="stack">
        <button className="btn" disabled={busy} onClick={save}><Icon name="check" size={18} /> Ayarları Kaydet</button>
        <button className="btn ghost" disabled={busy} onClick={archive}>Grubu arşivle</button>
      </div>
    </section>
  );
}

type Approver = { telegram_id: number; is_active: boolean; username: string | null; first_name: string | null };

function Approvers({ groupId, notify }: { groupId: number; notify: Notify }) {
  const [rows, setRows] = useState<Approver[] | null>(null);
  const [telegramId, setTelegramId] = useState("");
  const [busy, setBusy] = useState(false);
  const load = () =>
    api(`/api/groups/${groupId}/approvers`)
      .then((data) => setRows(data.approvers))
      .catch((err: Error) => notify(err.message, true));
  useEffect(() => { void load(); }, [groupId]);
  async function add() {
    setBusy(true);
    try {
      await api(`/api/groups/${groupId}/approvers`, { method: "POST", body: JSON.stringify({ telegram_id: Number(telegramId) }) });
      notify("Onaylayıcı eklendi. Bota özelden /start yazmış olmalı.");
      setTelegramId("");
      await load();
    } catch (err) {
      notify(err instanceof Error ? err.message : "Eklenemedi.", true);
    } finally {
      setBusy(false);
    }
  }
  async function remove(id: number) {
    if (!window.confirm(`${id} onaylayıcılıktan çıkarılsın mı?`)) return;
    try {
      await api(`/api/groups/${groupId}/approvers/${id}`, { method: "DELETE" });
      notify("Onaylayıcı çıkarıldı.");
      await load();
    } catch (err) {
      notify(err instanceof Error ? err.message : "Çıkarılamadı.", true);
    }
  }
  const active = (rows || []).filter((row) => row.is_active);
  return (
    <section className="card">
      <div className="section-head"><h3><span className="gold"><Icon name="shield" size={16} /></span> Onaylayıcılar</h3><span className="muted small">{active.length} kişi</span></div>
      <p className="muted small">ID’sini yazdığın kişiler bekleyen itirafları bot üzerinden “Paylaş / Paylaşma” düğmeleriyle onaylar. Paylaşılan itiraf gruba düşer. Sen her zaman onaylayabilirsin.</p>
      {rows === null && <p className="empty">Yükleniyor…</p>}
      {active.length === 0 && rows !== null && <p className="empty">Henüz onaylayıcı yok.</p>}
      {active.map((row) => (
        <div className="list-row plain" key={row.telegram_id}>
          <GroupAvatar id={row.telegram_id} title={row.first_name || String(row.telegram_id)} />
          <span className="grow"><strong>{row.first_name || "Kullanıcı"}{row.username ? ` · @${row.username}` : ""}</strong><small>ID {row.telegram_id}</small></span>
          <button className="btn ghost small" onClick={() => remove(row.telegram_id)}><Icon name="trash" size={14} /></button>
        </div>
      ))}
      <div className="search">
        <input inputMode="numeric" placeholder="Telegram ID" value={telegramId} onChange={(event) => setTelegramId(event.target.value.replace(/\D/g, ""))} />
        <button className="btn small" disabled={busy || !telegramId} onClick={add}><Icon name="plus" size={16} /> Ekle</button>
      </div>
    </section>
  );
}

function Confess({ profile, notify }: { profile: Profile; notify: Notify }) {
  const groups = profile.linked_groups;
  const [step, setStep] = useState(1);
  const [groupId, setGroupId] = useState(groups[0]?.id || 0);
  const [body, setBody] = useState("");
  const [mode, setMode] = useState<"anonymous" | "named">("anonymous");
  const [name, setName] = useState("");
  const [upload, setUpload] = useState<{ id: string; kind: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState<Confession | null>(null);
  const key = useMemo(() => crypto.randomUUID(), []);
  const group = groups.find((item) => item.id === groupId);
  async function sendFile(file: File) {
    const form = new FormData();
    form.append("file", file);
    setBusy(true);
    try {
      const response = await fetch("/api/uploads", { method: "POST", headers: { Authorization: `Bearer ${authToken()}` }, body: form });
      const data = await response.json();
      if (!response.ok) throw new ApiError(response.status, data.code || "error", data.message || "Dosya alınamadı.");
      setUpload({ id: data.upload_id, kind: data.kind });
      notify("Dosya eklendi.");
    } catch (err) {
      notify(err instanceof Error ? err.message : "Dosya alınamadı.", true);
    } finally {
      setBusy(false);
    }
  }
  async function submit() {
    setBusy(true);
    try {
      const data = await api("/api/my/confessions", {
        method: "POST",
        body: JSON.stringify({
          group_id: groupId,
          body,
          identity_mode: mode,
          display_name: mode === "named" ? name : null,
          upload_id: upload?.id || null,
          client_key: key,
        }),
      });
      setDone(data.confession);
    } catch (err) {
      notify(err instanceof Error ? err.message : "Gönderilemedi.", true);
    } finally {
      setBusy(false);
    }
  }
  if (done) {
    return (
      <section className="done">
        <span className="done-mark"><Icon name="check" size={34} /></span>
        <h2>İtirafınız Gönderildi!</h2>
        <p className="muted">{done.status === "pending" ? "Yönetici onayından sonra yayımlanacak." : "İtirafınız ilgili grupta paylaşıldı."}</p>
        <div className="card">
          <div className="kv"><span>Grup</span><b>{group?.title}</b></div>
          <div className="kv"><span>Mod</span><b>{STATUS[group?.publish_mode || ""] || ""}</b></div>
          <div className="kv"><span>Kimlik</span><b>{STATUS[done.identity_mode]}</b></div>
          <div className="quote"><b>İtiraf {done.label}</b><p>“{done.body}”</p></div>
        </div>
        <button className="btn ghost" onClick={() => window.location.reload()}>Başka İtiraf Gönder</button>
      </section>
    );
  }
  return (
    <section>
      <h2 className="screen-title">Yeni İtiraf Gönder</h2>
      <div className="steps-bar">
        {["İçerik", "Kimlik", "Onay"].map((label, index) => (
          <span key={label} className={step >= index + 1 ? "on" : ""}><b>{index + 1}</b>{label}</span>
        ))}
      </div>
      {groups.length === 0 && <p className="empty card">Bağlı grubun yok. Grup bağlantısını özel sohbette bota gönder.</p>}
      {step === 1 && groups.length > 0 && (
        <div className="card">
          <label className="field">İtirafınız
            <textarea maxLength={group?.max_text_length || 1000} value={body} onChange={(event) => setBody(event.target.value)} placeholder="Buraya itirafını yaz…" />
          </label>
          <p className="muted small right">{body.length}/{group?.max_text_length || 1000}</p>
          <label className="file-pick">
            <Icon name="image" size={18} /> {upload ? `Eklendi: ${upload.kind}` : "Fotoğraf, ses veya video ekle"}
            <input type="file" accept="image/jpeg,image/png,image/webp,audio/ogg,video/mp4" onChange={(event) => {
              const file = event.target.files?.[0];
              if (file) void sendFile(file);
            }} />
          </label>
          <label className="field">Hangi gruba gönderilsin?
            <select value={groupId} onChange={(event) => setGroupId(Number(event.target.value))}>
              {groups.map((item) => <option key={item.id} value={item.id}>{item.title}</option>)}
            </select>
          </label>
          <button className="btn" disabled={busy || body.trim().length < 1} onClick={() => setStep(2)}>Sonraki</button>
        </div>
      )}
      {step === 2 && (
        <div className="stack">
          <h3 className="screen-title">Kimliğinizi Seçin</h3>
          <button className={mode === "anonymous" ? "choice on" : "choice"} disabled={!group?.allow_anonymous} onClick={() => setMode("anonymous")}>
            <BrandAvatar size={48} />
            <span className="grow"><strong>Anonim Paylaşım</strong><small>Adınız görünmez · Bot adına paylaşılır</small></span>
            <i className="radio" />
          </button>
          <button className={mode === "named" ? "choice on" : "choice"} disabled={!group?.allow_named} onClick={() => setMode("named")}>
            <span className="icon-box tone-blue big"><Icon name="user" size={24} /></span>
            <span className="grow"><strong>İsimli Paylaşım</strong><small>Seçtiğiniz ad görünür · Kullanıcı adınız gösterilmez</small></span>
            <i className="radio" />
          </button>
          {mode === "named" && (
            <label className="field">Görünen adınız
              <input value={name} maxLength={30} onChange={(event) => setName(event.target.value)} placeholder="İsim (örn. Ahmet)" />
            </label>
          )}
          <button className="btn" disabled={mode === "named" && name.trim().length < 2} onClick={() => setStep(3)}>Onayla</button>
        </div>
      )}
      {step === 3 && (
        <div className="card">
          <h3>Son onay</h3>
          <div className="kv"><span>Grup</span><b>{group?.title}</b></div>
          <div className="kv"><span>Kimlik</span><b>{mode === "named" ? name : "Anonim"}</b></div>
          <div className="quote"><p>“{body}”</p></div>
          <div className="stack">
            <button className="btn" disabled={busy} onClick={submit}><Icon name="send" size={18} /> Gönder</button>
            <button className="btn ghost" onClick={() => setStep(1)}>Düzenle</button>
          </div>
        </div>
      )}
    </section>
  );
}

function Inbox({ notify }: { notify: Notify }) {
  const [items, setItems] = useState<Array<Record<string, string>> | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    api("/api/my/inbox").then((data) => setItems(data.items)).catch((err: Error) => setError(err.message));
  }, []);
  async function mute(id: number) {
    try {
      await api(`/api/my/confessions/${id}/notifications`, { method: "POST", body: JSON.stringify({ enabled: false }) });
      notify("Bu itirafın bildirimleri kapatıldı.");
    } catch (err) {
      notify(err instanceof Error ? err.message : "Kapatılamadı.", true);
    }
  }
  async function report(id: number) {
    const reason = window.prompt("Şikâyet nedeni");
    if (!reason) return;
    try {
      await api("/api/reports", { method: "POST", body: JSON.stringify({ confession_id: id, reason, kind: "confession" }) });
      notify("Şikâyet kaydedildi.");
    } catch (err) {
      notify(err instanceof Error ? err.message : "Şikâyet kaydedilemedi.", true);
    }
  }
  if (error) return <Failure text={error} />;
  if (!items) return <Loading text="Yanıtlar yükleniyor…" />;
  return (
    <section>
      <h2 className="screen-title"><span className="red"><Icon name="bell" size={18} /></span> Yanıt Bildirimi</h2>
      {items.length === 0 && <p className="empty card">Gelen yanıt yok.</p>}
      {items.map((item) => (
        <article className="card" key={item.id}>
          <div className="notice"><span className="gold"><Icon name="bell" size={22} /></span><b>İtirafına yeni bir yanıt geldi!</b></div>
          <div className="quote"><b>İtiraf {item.label} · {item.group_title}</b><p>“{item.body}”</p></div>
          <p className="muted small">Yanıtı yazan: Anonim · {ago(item.created_at)}</p>
          <button className="btn" onClick={() => go("reply", Number(item.confession_id))}><Icon name="reply" size={18} /> Yanıt ver</button>
          <div className="actions">
            <button className="btn ghost small" onClick={() => report(Number(item.confession_id))}>Bildir</button>
            <button className="btn ghost small" onClick={() => mute(Number(item.confession_id))}>Bildirimleri kapat</button>
          </div>
        </article>
      ))}
    </section>
  );
}

function PrivateReply({ id, notify }: { id: number; notify: Notify }) {
  const [body, setBody] = useState("");
  const [busy, setBusy] = useState(false);
  const [sent, setSent] = useState("");
  const key = useMemo(() => crypto.randomUUID(), [id]);
  async function submit() {
    setBusy(true);
    try {
      const data = await api(`/api/my/confessions/${id}/reply`, { method: "POST", body: JSON.stringify({ body, client_key: key }) });
      setSent(data.status || "published");
    } catch (err) {
      notify(err instanceof Error ? err.message : "Cevap gönderilemedi.", true);
    } finally {
      setBusy(false);
    }
  }
  if (sent) {
    return (
      <section className="done">
        <span className="done-mark"><Icon name="check" size={34} /></span>
        <h2>Cevabın işlendi</h2>
        <p className="muted">Durum: {STATUS[sent] || sent}. Grupta adın görünmez.</p>
      </section>
    );
  }
  return (
    <section className="card">
      <h3><span className="red"><Icon name="reply" size={18} /></span> Yanıta Cevap Ver</h3>
      <p className="muted small">Cevabını yaz; bot grupta anonim olarak yayımlar.</p>
      <label className="field">
        <textarea value={body} maxLength={500} onChange={(event) => setBody(event.target.value)} placeholder="Cevap yazın…" />
      </label>
      <p className="muted small right">{body.length}/500</p>
      <button className="btn" disabled={busy || body.trim().length < 1} onClick={submit}>Gönder</button>
    </section>
  );
}

function Mine() {
  const [rows, setRows] = useState<Confession[] | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    api("/api/my/confessions").then((data) => setRows(data.confessions)).catch((err: Error) => setError(err.message));
  }, []);
  if (error) return <Failure text={error} />;
  if (!rows) return <Loading text="İtirafların yükleniyor…" />;
  return (
    <section>
      <h2 className="screen-title">İtiraflarım</h2>
      {rows.length === 0 && <p className="empty card">Henüz itirafın yok.</p>}
      <div className="card flush">
        {rows.map((row) => (
          <div className="list-row" key={row.id}>
            <IconBox name="chat" tone="tone-blue" />
            <div className="grow"><strong>{row.label} · {STATUS[row.status] || row.status}</strong><small>{row.body || "Metin saklama süresi dolduğu için temizlendi."}</small></div>
          </div>
        ))}
      </div>
    </section>
  );
}

function Confessions({ notify }: { notify: Notify }) {
  const [status, setStatus] = useState("pending");
  const [rows, setRows] = useState<Confession[] | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    setRows(null);
    api(status === "all" ? "/api/confessions" : `/api/confessions?status=${status}`).then((data) => setRows(data.confessions)).catch((err: Error) => setError(err.message));
  }, [status]);
  async function act(id: number, action: "approve" | "reject" | "retry") {
    try {
      if (action === "reject") {
        await api(`/api/confessions/${id}/reject`, { method: "POST", body: JSON.stringify({ reason: "Yönetici paylaşmadı" }) });
      } else {
        if (action === "retry" && !window.confirm("Telegram'a ulaşıp ulaşmadığı bilinmiyor. Yeniden göndermek çift mesaj oluşturabilir. Devam edilsin mi?")) return;
        await api(`/api/confessions/${id}/${action}`, { method: "POST" });
      }
      notify(action === "approve" ? "Paylaşıldı, gruba düştü." : action === "reject" ? "Paylaşılmadı." : "İşlem kaydedildi.");
      setRows((current) => current?.filter((row) => row.id !== id) || null);
    } catch (err) {
      notify(err instanceof Error ? err.message : "İşlem yapılamadı.", true);
    }
  }
  async function notifyNow() {
    try {
      const data = await api("/api/confessions/notify-pending", { method: "POST" });
      notify(data.sent ? `${data.sent} bildirim gönderildi.` : "Yeni bildirilecek itiraf yok; hepsi daha önce bildirildi.");
    } catch (err) {
      notify(err instanceof Error ? err.message : "Bildirim gönderilemedi.", true);
    }
  }
  return (
    <section>
      <h2 className="screen-title">İtiraflar</h2>
      <div className="tabs">
        {["all", "pending", "published", "rejected", "uncertain", "deleted"].map((item) => (
          <button key={item} className={status === item ? "on" : ""} onClick={() => setStatus(item)}>{STATUS[item]}</button>
        ))}
      </div>
      {error && <Failure text={error} />}
      {!rows && !error && <Loading />}
      {status === "pending" && rows && rows.length > 0 && (
        <button className="btn ghost" onClick={notifyNow}><Icon name="bell" size={18} /> Onaylayıcılara şimdi bildir</button>
      )}
      {rows && rows.length === 0 && <p className="empty card">Bu durumda kayıt yok.</p>}
      {rows?.map((row) => (
        <article className="card" key={row.id}>
          <button className="list-row plain" onClick={() => go("confession", row.id)}>
            <IconBox name="chat" tone="tone-blue" />
            <span className="grow"><strong>İtiraf {row.label}</strong><small>{STATUS[row.identity_mode]} · {status === "all" ? `${STATUS[row.status]} · ` : ""}{row.group_title ? `${row.group_title} · ` : ""}{ago(row.created_at)}</small></span>
            <Icon name="chevron" />
          </button>
          {row.author && (
            <div className="author-line"><Icon name="user" size={16} /> <b>{authorName(row)}</b> <small>ID {row.author.telegram_id}</small></div>
          )}
          <p className="body-text">{row.body || "Metin yok."}</p>
          <div className="actions">
            {row.status === "pending" && <button className="btn small" onClick={() => act(row.id, "approve")}><Icon name="check" size={16} /> Paylaş</button>}
            {row.status === "pending" && <button className="btn ghost small" onClick={() => act(row.id, "reject")}>Paylaşma</button>}
            {row.status === "uncertain" && <button className="btn gold small" onClick={() => act(row.id, "retry")}>Yeniden dene</button>}
          </div>
        </article>
      ))}
    </section>
  );
}

function ConfessionDetail({ id, notify }: { id: number; notify: Notify }) {
  const [data, setData] = useState<{ confession: Confession; replies: Array<Record<string, string | number>> } | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    api(`/api/confessions/${id}`).then(setData).catch((err: Error) => setError(err.message));
  }, [id]);
  async function remove() {
    if (!window.confirm("İtiraf ve bağlı yanıtlar silinsin mi?")) return;
    try {
      await api(`/api/confessions/${id}`, { method: "DELETE" });
      notify("Silindi.");
      go("confessions");
    } catch (err) {
      notify(err instanceof Error ? err.message : "Silinemedi.", true);
    }
  }
  if (error) return <Failure text={error} />;
  if (!data) return <Loading />;
  const c = data.confession;
  return (
    <section>
      <div className="card">
        <h3>İtiraf {c.label}</h3>
        <div className="kv"><span>Durum</span><b>{STATUS[c.status]}</b></div>
        <div className="kv"><span>Kimlik</span><b>{STATUS[c.identity_mode]}{c.display_name ? ` · ${c.display_name}` : ""}</b></div>
        {c.author && <div className="kv"><span>Gönderen</span><b>{authorName(c)}</b></div>}
        {c.author_telegram_id && <div className="kv"><span>Gönderen ID</span><b>{c.author_telegram_id}</b></div>}
        <div className="quote"><p>{c.body || "Metin temizlenmiş."}</p></div>
      </div>
      <div className="card flush">
        <div className="section-head pad-x"><h3>Yanıtlar</h3></div>
        {data.replies.length === 0 && <p className="empty">Yanıt yok.</p>}
        {data.replies.map((reply) => (
          <div className="list-row" key={String(reply.id)}>
            <IconBox name="reply" tone={reply.kind === "author_private" ? "tone-gold" : "tone-pink"} />
            <div className="grow"><strong>{reply.kind === "author_private" ? "İtiraf sahibinin cevabı" : "Grup yanıtı"}</strong><small>{String(reply.body || "")}</small></div>
          </div>
        ))}
      </div>
      <button className="btn" onClick={remove}><Icon name="trash" size={18} /> İtirafı sil</button>
    </section>
  );
}

function Users({ notify }: { notify: Notify }) {
  const [query, setQuery] = useState("");
  const [tab, setTab] = useState<"all" | "banned">("all");
  const [rows, setRows] = useState<Array<Record<string, unknown>> | null>(null);
  const [error, setError] = useState("");
  async function load(next = query) {
    setError("");
    try {
      const data = await api(`/api/users?q=${encodeURIComponent(next)}`);
      setRows(data.users);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Liste alınamadı.");
    }
  }
  useEffect(() => { void load(""); }, []);
  async function ban(id: number) {
    const reason = window.prompt("Kısıtlama gerekçesi");
    if (!reason) return;
    const hours = Number(window.prompt("Kaç saat?", "24") || "24");
    try {
      await api(`/api/users/${id}/ban`, { method: "POST", body: JSON.stringify({ hours, reason, group_id: null }) });
      notify("Kısıtlama kaydedildi.");
      void load();
    } catch (err) {
      notify(err instanceof Error ? err.message : "Kısıtlanamadı.", true);
    }
  }
  async function unban(id: number) {
    try {
      await api(`/api/users/${id}/unban`, { method: "POST", body: JSON.stringify({ group_id: null }) });
      notify("Kısıtlama kaldırıldı.");
      void load();
    } catch (err) {
      notify(err instanceof Error ? err.message : "Kaldırılamadı.", true);
    }
  }
  const shown = (rows || []).filter((user) => tab === "all" || user.restriction);
  const bannedCount = (rows || []).filter((user) => user.restriction).length;
  return (
    <section>
      <h2 className="screen-title"><span className="red"><Icon name="users" size={18} /></span> Kullanıcı Yönetimi</h2>
      <div className="tabs">
        <button className={tab === "all" ? "on" : ""} onClick={() => setTab("all")}>Tüm Kullanıcılar</button>
        <button className={tab === "banned" ? "on" : ""} onClick={() => setTab("banned")}>Engellenenler ({bannedCount})</button>
      </div>
      <div className="search">
        <input value={query} placeholder="Ad, @kullanıcı veya ID" onChange={(event) => setQuery(event.target.value)} onKeyDown={(event) => { if (event.key === "Enter") void load(); }} />
        <button className="btn small" onClick={() => load()}>Ara</button>
      </div>
      {error && <Failure text={error} />}
      {!rows && !error && <Loading />}
      {rows && shown.length === 0 && <p className="empty card">Kullanıcı yok. Kullanıcılar bir gruba bağlandığında görünür.</p>}
      <div className="card flush">
        {shown.map((user) => {
          const id = Number(user.telegram_id);
          const restriction = user.restriction as Record<string, string> | null;
          return (
            <div className="list-row" key={id}>
              <GroupAvatar id={id} title={String(user.first_name || user.username || "?")} />
              <div className="grow">
                <strong>{user.username ? `@${user.username}` : String(user.first_name || id)}</strong>
                <small>Son giriş: {ago(String(user.last_seen_at || ""))}</small>
              </div>
              <span className={restriction ? "badge bad" : "badge ok"}>{restriction ? "Engellendi" : "Aktif"}</span>
              {restriction ? (
                <button className="btn ghost small" onClick={() => unban(id)}>Kaldır</button>
              ) : (
                <button className="btn ghost small" onClick={() => ban(id)}>Kısıtla</button>
              )}
            </div>
          );
        })}
      </div>
    </section>
  );
}

function Reports({ notify }: { notify: Notify }) {
  const [status, setStatus] = useState("pending");
  const [rows, setRows] = useState<Array<Record<string, unknown>> | null>(null);
  const [error, setError] = useState("");
  function load() {
    api("/api/reports").then((data) => setRows(data.reports)).catch((err: Error) => setError(err.message));
  }
  useEffect(load, []);
  async function resolve(id: number, next: string) {
    const resolution = next === "reviewing" ? "" : window.prompt("Sonuç notu") || "";
    if (next !== "reviewing" && !resolution) return;
    try {
      await api(`/api/reports/${id}/resolve`, { method: "POST", body: JSON.stringify({ status: next, resolution }) });
      notify("Şikâyet güncellendi.");
      load();
    } catch (err) {
      notify(err instanceof Error ? err.message : "Güncellenemedi.", true);
    }
  }
  const count = (key: string) => (rows || []).filter((row) => row.status === key).length;
  const shown = (rows || []).filter((row) => (status === "resolved" ? row.status === "resolved" || row.status === "rejected" : row.status === status));
  return (
    <section>
      <h2 className="screen-title"><span className="red"><Icon name="alert" size={18} /></span> Şikâyetler</h2>
      <div className="tabs">
        <button className={status === "pending" ? "on" : ""} onClick={() => setStatus("pending")}>Bekleyen ({count("pending")})</button>
        <button className={status === "reviewing" ? "on" : ""} onClick={() => setStatus("reviewing")}>İnceleniyor ({count("reviewing")})</button>
        <button className={status === "resolved" ? "on" : ""} onClick={() => setStatus("resolved")}>Çözüldü</button>
      </div>
      {error && <Failure text={error} />}
      {!rows && !error && <Loading />}
      {rows && shown.length === 0 && <p className="empty card">Bu durumda şikâyet yok.</p>}
      <div className="card flush">
        {shown.map((report) => (
          <div className="list-row" key={String(report.id)}>
            <IconBox name={report.kind === "appeal" ? "flag" : "alert"} tone="tone-red" />
            <div className="grow">
              <strong>#{String(report.id)} · {String(report.reason)}</strong>
              <small>{report.kind === "appeal" ? "Kısıtlama itirazı" : `İtiraf #${String(report.confession_id || "")}`} · {ago(String(report.created_at || ""))}</small>
              {report.resolution ? <small>Sonuç: {String(report.resolution)}</small> : null}
            </div>
            {status === "pending" && <button className="btn small" onClick={() => resolve(Number(report.id), "reviewing")}>İncele</button>}
            {status === "reviewing" && (
              <span className="row-actions">
                <button className="btn small" onClick={() => resolve(Number(report.id), "resolved")}>Çöz</button>
                <button className="btn ghost small" onClick={() => resolve(Number(report.id), "rejected")}>Reddet</button>
              </span>
            )}
          </div>
        ))}
      </div>
    </section>
  );
}

function Stats() {
  const [days, setDays] = useState(7);
  const [data, setData] = useState<Record<string, unknown> | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    setData(null);
    api(`/api/stats?days=${days}`).then(setData).catch((err: Error) => setError(err.message));
  }, [days]);
  if (error) return <Failure text={error} />;
  const labels = (data?.days as string[]) || [];
  const confessions = (data?.confessions as number[]) || [];
  const replies = (data?.replies as number[]) || [];
  const top = (data?.top_groups as Array<{ id: number; title: string; confessions: number }>) || [];
  const max = Math.max(1, ...confessions, ...replies);
  const topMax = Math.max(1, ...top.map((group) => group.confessions));
  const x = (index: number) => (labels.length <= 1 ? 160 : 24 + (index / (labels.length - 1)) * 284);
  const y = (value: number) => 110 - (value / max) * 92;
  const path = (values: number[]) => values.map((value, index) => `${index ? "L" : "M"}${x(index)},${y(value)}`).join(" ");
  const sum = (values: number[]) => values.reduce((total, value) => total + value, 0);
  const step = Math.max(1, Math.ceil(labels.length / 7));
  return (
    <section>
      <div className="title-row">
        <h2 className="screen-title"><span className="red"><Icon name="chart" size={18} /></span> İstatistikler</h2>
        <select className="mini-select" value={days} onChange={(event) => setDays(Number(event.target.value))}>
          <option value={7}>Son 7 Gün</option>
          <option value={14}>Son 14 Gün</option>
          <option value={30}>Son 30 Gün</option>
        </select>
      </div>
      {!data ? (
        <Loading />
      ) : (
        <>
          <div className="stats three">
            <article className="stat"><div><span>Toplam İtiraf</span><b>{sum(confessions)}</b></div></article>
            <article className="stat"><div><span>Toplam Yanıt</span><b>{sum(replies)}</b></div></article>
            <article className="stat"><div><span>Grup</span><b>{top.length}</b></div></article>
          </div>
          <section className="card">
            <div className="section-head">
              <h3>İtiraf ve Yanıt Grafiği</h3>
              <span className="legend"><i className="red-dot" />İtiraf <i className="blue-dot" />Yanıt</span>
            </div>
            <svg className="chart" viewBox="0 0 320 132" role="img" aria-label="İtiraf ve yanıt grafiği">
              {[0, 1, 2, 3].map((line) => <line key={line} x1="20" x2="312" y1={18 + line * 30.6} y2={18 + line * 30.6} stroke="rgba(120,160,230,.14)" />)}
              <path d={path(replies)} fill="none" stroke="#5b8cff" strokeWidth="2" />
              <path d={path(confessions)} fill="none" stroke="#ff2a3c" strokeWidth="2.2" />
              {confessions.map((value, index) => <circle key={`c${index}`} cx={x(index)} cy={y(value)} r="2.6" fill="#ff2a3c" />)}
              {replies.map((value, index) => <circle key={`r${index}`} cx={x(index)} cy={y(value)} r="2.2" fill="#5b8cff" />)}
              {labels.map((label, index) => index % step === 0 && <text key={label} x={x(index)} y="128" textAnchor="middle" fontSize="8.5" fill="#8b97ad">{label}</text>)}
            </svg>
          </section>
          <div className="stats three">
            <article className="stat"><div><span>Reddedilen</span><b>{Number(data.rejected || 0)}</b></div></article>
            <article className="stat"><div><span>Ulaşmayan bildirim</span><b>{Number(data.failed_notifications || 0)}</b></div></article>
            <article className="stat"><div><span>Çözülen şikâyet</span><b>{Number(data.resolved_reports || 0)}</b></div></article>
          </div>
          <section className="card">
            <div className="section-head"><h3>En Aktif Gruplar</h3></div>
            {top.length === 0 && <p className="empty">Grup kaydı yok.</p>}
            {top.map((group, index) => (
              <div className="bar-row" key={group.id ?? group.title}>
                <GroupAvatar id={group.id ?? index} title={group.title} />
                <span className="grow">{group.title}</span>
                <span className="bar"><i style={{ width: `${(group.confessions / topMax) * 100}%` }} className={index === 0 ? "gold-bar" : ""} /></span>
                <b>{group.confessions}</b>
              </div>
            ))}
          </section>
        </>
      )}
    </section>
  );
}

function System({ notify }: { notify: Notify }) {
  const [data, setData] = useState<Record<string, unknown> | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  function load() {
    api("/api/system").then(setData).catch((err: Error) => setError(err.message));
  }
  useEffect(load, []);
  async function backup() {
    setBusy(true);
    try {
      const result = await api("/api/system/backup", { method: "POST" });
      notify(`Yedek alındı: ${result.file}`);
      load();
    } catch (err) {
      notify(err instanceof Error ? err.message : "Yedek alınamadı.", true);
    } finally {
      setBusy(false);
    }
  }
  async function restart() {
    if (!window.confirm("Yalnızca bu projenin bot, API ve tünel süreçleri yeniden başlasın mı? Tünel adresi değişebilir; panel düğmesi kendini günceller.")) return;
    try {
      const result = await api("/api/system/restart", { method: "POST" });
      notify(result.message);
    } catch (err) {
      notify(err instanceof Error ? err.message : "İstek gönderilemedi.", true);
    }
  }
  if (error) return <Failure text={error} />;
  if (!data) return <Loading text="Sistem durumu yükleniyor…" />;
  const beats = (data.heartbeats || {}) as Record<string, { time?: string } | null>;
  const errors = (data.errors as Array<Record<string, string>>) || [];
  const backups = (data.backups as string[]) || [];
  const fresh = (beat?: { time?: string } | null) => Boolean(beat?.time && Date.now() - new Date(beat.time).getTime() < 90_000);
  return (
    <section>
      <h2 className="screen-title"><span className="red"><Icon name="gear" size={18} /></span> Sistem Ayarları</h2>
      <div className="card flush settings">
        <div className="setting"><IconBox name="send" tone="tone-blue" /><span className="grow"><strong>Bot bağlantısı</strong><small>{data.bot_username ? `@${data.bot_username}` : "Bilinmiyor"} · {fresh(beats.bot) ? `nabız ${ago(beats.bot?.time)}` : "nabız yok"}</small></span><span className={fresh(beats.bot) ? "badge ok" : "badge bad"}>{fresh(beats.bot) ? "Çalışıyor" : "Durmuş"}</span></div>
        <div className="setting"><IconBox name="refresh" tone="tone-cyan" /><span className="grow"><strong>API</strong><small>{fresh(beats.api) ? `nabız ${ago(beats.api?.time)}` : "nabız yok"}</small></span><span className={fresh(beats.api) ? "badge ok" : "badge bad"}>{fresh(beats.api) ? "Çalışıyor" : "Durmuş"}</span></div>
        <div className="setting"><IconBox name="database" tone="tone-purple" /><span className="grow"><strong>Veritabanı</strong><small>SQLite WAL · saklama {String(data.retention_days)} gün</small></span><span className={data.database_ok ? "badge ok" : "badge bad"}>{data.database_ok ? "Sağlıklı" : "Hata"}</span></div>
        <div className="setting"><IconBox name="lock" tone="tone-gold" /><span className="grow"><strong>Güvenlik</strong><small>{data.mini_app_owner_only ? "Panel yalnızca bot sahibine açık" : "Panel yöneticilere açık"} · Telegram imza doğrulaması</small></span><Icon name="shield" /></div>
        <div className="setting"><IconBox name="link" tone="tone-green" /><span className="grow"><strong>Mini App adresi</strong><small className="mono">{String(data.mini_app_url || "HTTPS tüneli yok")}</small></span></div>
        <div className="setting"><IconBox name="chat" tone="tone-blue" /><span className="grow"><strong>Uygulama</strong><small>Sürüm {String(data.version || "1.0.0")}</small></span></div>
      </div>
      <section className="card">
        <div className="section-head"><h3>Yedekler</h3><span className="muted small">{backups.length} dosya</span></div>
        {backups.length === 0 && <p className="empty">Yedek yok.</p>}
        {backups.slice(0, 4).map((name) => <p className="mono" key={name}>{name}</p>)}
        <button className="btn ghost" disabled={busy} onClick={backup}><Icon name="database" size={18} /> Yedek al</button>
      </section>
      <section className="card">
        <div className="section-head"><h3>Son Hatalar</h3></div>
        {errors.length === 0 && <p className="empty">Kayıtlı hata yok.</p>}
        {errors.slice(0, 8).map((item) => <p className="small" key={item.id}><b>{item.source}</b> · {item.message} <span className="muted">{ago(item.created_at)}</span></p>)}
      </section>
      <button className="btn" onClick={restart}><Icon name="refresh" size={18} /> Botu Yeniden Başlat</button>
    </section>
  );
}

function Admins({ notify }: { notify: Notify }) {
  const [rows, setRows] = useState<Array<Record<string, unknown>> | null>(null);
  const [groups, setGroups] = useState<Group[]>([]);
  const [telegramId, setTelegramId] = useState("");
  const [role, setRole] = useState("group_admin");
  const [picked, setPicked] = useState<number[]>([]);
  const [error, setError] = useState("");
  function load() {
    api("/api/admins").then((data) => setRows(data.admins)).catch((err: Error) => setError(err.message));
    api("/api/groups").then((data) => setGroups(data.groups)).catch(() => undefined);
  }
  useEffect(load, []);
  async function add() {
    try {
      await api("/api/admins", { method: "POST", body: JSON.stringify({ telegram_id: Number(telegramId), role, group_ids: picked }) });
      notify("Yönetici eklendi.");
      setTelegramId("");
      setPicked([]);
      load();
    } catch (err) {
      notify(err instanceof Error ? err.message : "Eklenemedi.", true);
    }
  }
  async function setActive(id: number, next: boolean) {
    try {
      await api(`/api/admins/${id}`, { method: "PATCH", body: JSON.stringify({ is_active: next }) });
      notify(next ? "Yönetici etkinleştirildi." : "Yönetici pasifleştirildi.");
      load();
    } catch (err) {
      notify(err instanceof Error ? err.message : "Güncellenemedi.", true);
    }
  }
  return (
    <section>
      <h2 className="screen-title"><span className="gold"><Icon name="shield" size={18} /></span> Yönetici ve Roller</h2>
      {error && <Failure text={error} />}
      <div className="card flush">
        {rows && rows.length === 0 && <p className="empty">Atanmış yönetici yok.</p>}
        {rows?.map((admin) => {
          const id = Number(admin.telegram_id);
          return (
            <div className="list-row" key={id}>
              <GroupAvatar id={id} title={String(id)} />
              <div className="grow">
                <strong>{id}</strong>
                <small>{ROLES.find((item) => item[0] === admin.role)?.[1] || String(admin.role)} · grup {(admin.group_ids as number[]).join(", ") || "yok"}</small>
              </div>
              <Toggle label="Etkin" on={Boolean(admin.is_active)} onChange={(next) => setActive(id, next)} />
            </div>
          );
        })}
      </div>
      <section className="card">
        <h3>Yönetici ekle</h3>
        <p className="muted small">Mini App şu an yalnızca sana açık. Eklediğin yöneticiler bot komutlarıyla çalışır.</p>
        <label className="field">Telegram kullanıcı ID
          <input inputMode="numeric" value={telegramId} onChange={(event) => setTelegramId(event.target.value.replace(/\D/g, ""))} />
        </label>
        <label className="field">Rol
          <select value={role} onChange={(event) => setRole(event.target.value)}>
            {ROLES.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
          </select>
        </label>
        {groups.map((group) => (
          <div className="setting" key={group.id}>
            <GroupAvatar id={group.id} title={group.title} />
            <span className="grow">{group.title}</span>
            <Toggle label={group.title} on={picked.includes(group.id)} onChange={(next) => setPicked(next ? [...picked, group.id] : picked.filter((item) => item !== group.id))} />
          </div>
        ))}
        <button className="btn" disabled={!telegramId || picked.length === 0} onClick={add}><Icon name="plus" size={18} /> Yönetici ekle</button>
      </section>
    </section>
  );
}

function Settings({ profile, admin, notify }: { profile: Profile; admin: boolean; notify: Notify }) {
  const [enabled, setEnabled] = useState(profile.notifications_enabled);
  const [help, setHelp] = useState(false);
  async function toggle(next: boolean) {
    try {
      await api("/api/my/notifications", { method: "POST", body: JSON.stringify({ enabled: next }) });
      setEnabled(next);
      notify(next ? "Bildirimler açıldı." : "Bildirimler kapatıldı.");
    } catch (err) {
      notify(err instanceof Error ? err.message : "Kaydedilemedi.", true);
    }
  }
  const Row = ({ icon, tone, title, text, onClick }: { icon: string; tone: string; title: string; text: string; onClick: () => void }) => (
    <button className="setting" onClick={onClick}>
      <IconBox name={icon} tone={tone} />
      <span className="grow"><strong>{title}</strong><small>{text}</small></span>
      <Icon name="chevron" />
    </button>
  );
  return (
    <section>
      <h2 className="screen-title"><span className="red"><Icon name="gear" size={18} /></span> Ayarlar</h2>
      {admin && (
        <div className="card flush settings">
          {can(profile, "confessions.moderate") && <Row icon="chat" tone="tone-blue" title="İtiraflar" text="Bekleyen onaylar, yayımlananlar, silme" onClick={() => go("confessions")} />}
          {can(profile, "users.manage") && <Row icon="users" tone="tone-purple" title="Kullanıcılar" text="Kısıtlama, spam engeli, itiraz" onClick={() => go("users")} />}
          {can(profile, "reports.manage") && <Row icon="alert" tone="tone-red" title="Şikâyetler" text="Bekleyen, incelenen, çözülen" onClick={() => go("reports")} />}
          {can(profile, "admins.manage") && <Row icon="shield" tone="tone-gold" title="Yönetici ve Roller" text="Yönetici ekle, izin ver" onClick={() => go("admins")} />}
          {can(profile, "system.read") && <Row icon="database" tone="tone-cyan" title="Sistem ve Güvenlik" text="Bağlantı, sağlık, yedek, hatalar" onClick={() => go("system")} />}
        </div>
      )}
      <div className="card flush settings">
        <div className="setting"><IconBox name="bell" tone="tone-pink" /><span className="grow"><strong>Yanıt bildirimleri</strong><small>İtirafına yanıt gelince özelden haber ver</small></span><Toggle label="Bildirimler" on={enabled} onChange={toggle} /></div>
        <Row icon="send" tone="tone-green" title="İtiraf gönder" text="Bağlı grubunda paylaş" onClick={() => go("confess")} />
        <Row icon="chat" tone="tone-blue" title="İtiraflarım" text="Durum ve yanıtlar" onClick={() => go("mine")} />
        <Row icon="reply" tone="tone-pink" title="Yanıtlar" text="Gelen yanıtlar ve anonim cevap" onClick={() => go("inbox")} />
        <Row icon="eye" tone="tone-purple" title="Nasıl çalışır?" text="Adım adım kullanım" onClick={() => setHelp((value) => !value)} />
      </div>
      {help && (
        <ol className="card steps">
          <li>Bir grup seç.</li>
          <li>İtirafını yaz.</li>
          <li>Anonim veya isimli paylaşım seç.</li>
          <li>Önizle ve onayla.</li>
          <li>İtirafın grubun yayın ayarına göre yayımlanır.</li>
          <li>Yanıt gelirse bot özelden bildirir.</li>
          <li>İstersen cevap yazarsın; bot onu gruba anonim iletir.</li>
        </ol>
      )}
      <section className="card">
        <h3><span className="gold"><Icon name="lock" size={16} /></span> Gizlilik</h3>
        <p className="small">Anonim mesajı bot gönderir; grup adını ve hesabını görmez. Bot sahibi ve sunucuyu çalıştıran kişi veritabanındaki kimliği teknik olarak görebilir. İsimli paylaşımda yalnızca onaylanan ad görünür.</p>
      </section>
    </section>
  );
}
