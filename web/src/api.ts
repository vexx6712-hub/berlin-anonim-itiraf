export type Profile = {
  ok: boolean;
  token: string;
  preview?: boolean;
  user: { telegram_id: number; first_name: string | null; username: string | null };
  role: string;
  role_label: string;
  permissions: string[];
  group_ids: number[];
  all_groups: boolean;
  owner_configured: boolean;
  setup_required: boolean;
  linked_groups: GroupLink[];
  notifications_enabled: boolean;
};

export type GroupLink = {
  id: number;
  title: string;
  is_active: number | boolean;
  publish_mode: string;
  allow_anonymous: number | boolean;
  allow_named: number | boolean;
  allow_photo: number | boolean;
  allow_voice: number | boolean;
  allow_video: number | boolean;
  max_text_length: number;
};

export type Group = GroupLink & {
  username: string | null;
  telegram_chat_id: number;
  is_archived: boolean;
  daily_limit: number;
  hourly_limit: number;
  reply_hourly_limit: number;
  bot_can_post: boolean;
  bot_is_admin: boolean;
  review_batch: number;
  confession_count: number;
  reply_count: number;
};

export type Confession = {
  id: number;
  group_id: number;
  number: number;
  label: string;
  identity_mode: string;
  display_name: string | null;
  body: string;
  status: string;
  created_at: string;
  published_at: string | null;
  notify_author: boolean;
  media_kind: string | null;
  author_telegram_id?: number;
  author?: {
    telegram_id: number;
    username: string | null;
    first_name: string | null;
    last_name: string | null;
  };
  group_title?: string;
};

export function authorName(c: Confession): string {
  const a = c.author;
  if (!a) return "";
  const full = [a.first_name, a.last_name].filter(Boolean).join(" ");
  const handle = a.username ? `@${a.username}` : "";
  return [full, handle].filter(Boolean).join(" · ") || `ID ${a.telegram_id}`;
}

export class ApiError extends Error {
  status: number;
  code: string;
  constructor(status: number, code: string, message: string) {
    super(message);
    this.status = status;
    this.code = code;
  }
}

let token = "";

export function setToken(value: string) {
  token = value;
}

export function authToken() {
  return token;
}

async function parse(response: Response) {
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new ApiError(response.status, data.code || "error", data.message || "İşlem tamamlanamadı.");
  }
  return data;
}

export async function api(path: string, options: RequestInit = {}) {
  const headers = new Headers(options.headers);
  if (!(options.body instanceof FormData) && options.body && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  if (token) headers.set("Authorization", `Bearer ${token}`);
  const response = await fetch(path, { ...options, headers });
  return parse(response);
}

export async function openSession(): Promise<Profile> {
  const webApp = window.Telegram?.WebApp;
  webApp?.ready();
  webApp?.expand();
  webApp?.setHeaderColor?.("#070b14");
  webApp?.setBackgroundColor?.("#070b14");
  const initData = webApp?.initData || "";
  if (initData) {
    return api("/api/session", { method: "POST", body: JSON.stringify({ init_data: initData }) });
  }
  const host = location.hostname;
  if (host === "127.0.0.1" || host === "localhost") {
    return api("/api/dev/session", {
      method: "POST",
      body: JSON.stringify({ telegram_id: 10001, first_name: "Önizleme" }),
    });
  }
  throw new ApiError(401, "auth", "Bu panel yalnızca Telegram içinden açılır.");
}
