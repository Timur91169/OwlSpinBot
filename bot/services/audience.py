"""Аудитории рассылки: готовые сегменты игроков.

Сегменты считаются по существующим колонкам `users.last_seen_at` и
`users.registered_at`, поэтому схема БД не меняется.
"""

from __future__ import annotations

from datetime import timedelta

from bot.database.database import Database
from bot.database.queries import (
    all_user_ids,
    user_ids_active_since,
    user_ids_registered_since,
    user_ids_sleeping_since,
)
from bot.utils.time import now, to_db

# ключ -> (название кнопки, пояснение)
SEGMENTS: dict[str, tuple[str, str]] = {
    "all": ("👥 Все игроки", "все, кроме забаненных"),
    "active": ("🟢 Активные за 7 дней", "заходили за последние 7 дней"),
    "sleeping": ("💤 Спящие 30+ дней", "не заходили 30 дней и больше"),
    "new": ("🆕 Новые за 7 дней", "зарегистрировались за последние 7 дней"),
}


def segment_title(segment: str) -> str:
    return SEGMENTS.get(segment, SEGMENTS["all"])[0]


async def recipient_ids(db: Database, segment: str = "all") -> list[int]:
    """ID получателей рассылки для выбранного сегмента."""
    if segment == "active":
        return await user_ids_active_since(db, to_db(now() - timedelta(days=7)))
    if segment == "sleeping":
        return await user_ids_sleeping_since(db, to_db(now() - timedelta(days=30)))
    if segment == "new":
        return await user_ids_registered_since(db, to_db(now() - timedelta(days=7)))
    return await all_user_ids(db)
