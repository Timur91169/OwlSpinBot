"""Пакет middlewares."""

from bot.middlewares.dependencies import DependenciesMiddleware
from bot.middlewares.throttling import ThrottlingMiddleware
from bot.middlewares.user import UserMiddleware

__all__ = ["DependenciesMiddleware", "ThrottlingMiddleware", "UserMiddleware"]
