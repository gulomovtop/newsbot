"""Tests for AdminMiddleware access control."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from bot.config import Settings
from bot.middlewares.admin import AdminMiddleware


def _make_settings(admin_id: int = 123456) -> Settings:
    return Settings(
        BOT_TOKEN="123:token",
        ADMIN_ID=admin_id,
        GEMINI_API_KEY="gem-key",
        TAVILY_API_KEY="tav-key",
        SUPABASE_URL="https://example.supabase.co",
        SUPABASE_KEY="supa-key",
    )


@pytest.mark.asyncio
async def test_admin_middleware_allows_admin() -> None:
    mw = AdminMiddleware(_make_settings(admin_id=777))
    handler = AsyncMock(return_value="ok")
    event = SimpleNamespace(from_user=SimpleNamespace(id=777))

    result = await mw(handler, event, {})

    assert result == "ok"
    handler.assert_awaited_once_with(event, {})


@pytest.mark.asyncio
async def test_admin_middleware_ignores_non_admin_and_missing_user() -> None:
    mw = AdminMiddleware(_make_settings(admin_id=777))
    handler = AsyncMock(return_value="ok")

    other_user_event = SimpleNamespace(from_user=SimpleNamespace(id=999))
    no_user_event = SimpleNamespace(from_user=None)

    assert await mw(handler, other_user_event, {}) is None
    assert await mw(handler, no_user_event, {}) is None
    handler.assert_not_awaited()
