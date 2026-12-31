"""Global admin-only access control middleware."""

from __future__ import annotations

import logging
from typing import Any, Awaitable, Callable

from aiogram import BaseMiddleware
from aiogram.types import TelegramObject

from bot.config import Settings

logger = logging.getLogger(__name__)


class AdminMiddleware(BaseMiddleware):
    """Allow updates only from settings.ADMIN_ID; silently ignore all others."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        user = getattr(event, "from_user", None)
        if user is None or user.id != self.settings.ADMIN_ID:
            logger.debug(
                "Ignoring unauthorized %s from user_id=%s",
                type(event).__name__,
                getattr(user, "id", None),
            )
            return None
        return await handler(event, data)
