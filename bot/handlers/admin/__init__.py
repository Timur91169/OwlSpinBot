"""Пакет админ-хендлеров."""

from aiogram import Router

from bot.handlers.admin import (
    broadcast,
    currency,
    flows,
    logs,
    menu,
    promo,
    settings,
    stats,
    users,
)

# Порядок важен: меню первым, сценарии — последними.
ADMIN_ROUTERS: tuple[Router, ...] = (
    menu.router,
    currency.router,
    users.router,
    stats.router,
    settings.router,
    promo.router,
    broadcast.router,
    logs.router,
    flows.router,
)

__all__ = ["ADMIN_ROUTERS"]
