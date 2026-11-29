from __future__ import annotations

from dataclasses import dataclass

ALL_PERMISSIONS = (
    "groups.read",
    "groups.write",
    "confessions.moderate",
    "confessions.delete",
    "users.manage",
    "reports.manage",
    "stats.read",
    "settings.write",
    "admins.manage",
    "system.read",
    "system.write",
    "links.manage",
)

ASSIGNABLE_ROLES = (
    "group_admin",
    "content_moderator",
    "report_officer",
    "stats_viewer",
)

ROLE_PERMISSIONS: dict[str, set[str]] = {
    "owner": set(ALL_PERMISSIONS),
    "group_admin": {
        "groups.read",
        "groups.write",
        "confessions.moderate",
        "confessions.delete",
        "users.manage",
        "reports.manage",
        "stats.read",
        "settings.write",
        "links.manage",
    },
    "content_moderator": {
        "groups.read",
        "confessions.moderate",
        "confessions.delete",
        "stats.read",
    },
    "report_officer": {
        "groups.read",
        "reports.manage",
        "users.manage",
        "stats.read",
    },
    "stats_viewer": {
        "groups.read",
        "stats.read",
    },
    "user": set(),
}

ROLE_LABELS = {
    "owner": "Bot sahibi",
    "group_admin": "Grup yöneticisi",
    "content_moderator": "İçerik moderatörü",
    "report_officer": "Şikâyet sorumlusu",
    "stats_viewer": "İstatistik görüntüleyici",
    "user": "Kullanıcı",
}


@dataclass
class Actor:
    telegram_id: int
    role: str
    group_ids: set[int]
    all_groups: bool = False

    def allows(self, permission: str, group_id: int | None = None) -> bool:
        if permission not in ROLE_PERMISSIONS.get(self.role, set()):
            return False
        if group_id is None or self.all_groups:
            return True
        return group_id in self.group_ids

    def permission_list(self) -> list[str]:
        return sorted(ROLE_PERMISSIONS.get(self.role, set()))
