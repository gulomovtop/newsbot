"""Smoke tests for application wiring, router registration, and module imports."""

from __future__ import annotations

from bot.config import Settings
from bot.handlers import all_routers
from bot.main import build_dispatcher


def test_build_dispatcher_wires_middleware_and_routers() -> None:
    settings = Settings(
        BOT_TOKEN="123:token",
        ADMIN_ID=123456,
        GEMINI_API_KEY="gem-key",
        TAVILY_API_KEY="tav-key",
        SUPABASE_URL="https://example.supabase.co",
        SUPABASE_KEY="supa-key",
    )
    dp = build_dispatcher(settings)

    assert len(dp.sub_routers) == len(all_routers) == 5
    assert len(dp.message.outer_middleware) >= 1
    assert len(dp.callback_query.outer_middleware) >= 1
