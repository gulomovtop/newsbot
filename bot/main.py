"""Bot entrypoint, middleware wiring, and resilient scheduler lifecycle."""

from __future__ import annotations

import asyncio
import logging

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.storage.memory import MemoryStorage

from bot.config import Settings, get_settings
from bot.handlers import all_routers
from bot.middlewares.admin import AdminMiddleware
from bot.services.llm_router import LLMRouter
from bot.services.news_fetcher import NewsFetcher
from bot.services.scheduler import PostScheduler
from bot.services.supabase_db import SupabaseDB

logger = logging.getLogger(__name__)


def _configure_logging(level_name: str) -> None:
    level = getattr(logging, level_name.upper(), logging.INFO)
    logging.basicConfig(
        level=level,
        format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)


def build_dispatcher(settings: Settings) -> Dispatcher:
    """Create and configure Dispatcher with AdminMiddleware and all routers."""
    dp = Dispatcher(storage=MemoryStorage())

    admin_mw = AdminMiddleware(settings)
    dp.message.outer_middleware(admin_mw)
    dp.callback_query.outer_middleware(admin_mw)

    for router in all_routers:
        dp.include_router(router)

    return dp


async def main() -> None:
    """Initialize services, start background scheduler, and run Telegram polling."""
    settings = get_settings()
    _configure_logging(settings.LOG_LEVEL)

    bot = Bot(
        token=settings.BOT_TOKEN.get_secret_value(),
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )
    dp = build_dispatcher(settings)

    db = await SupabaseDB.create(
        settings.SUPABASE_URL,
        settings.SUPABASE_KEY.get_secret_value(),
    )
    news_fetcher = NewsFetcher(
        tavily_api_key=settings.TAVILY_API_KEY.get_secret_value(),
        db=db,
    )
    llm_router = LLMRouter.from_settings(settings)
    scheduler = PostScheduler(
        bot=bot,
        db=db,
        admin_id=settings.ADMIN_ID,
        poll_interval_seconds=settings.SCHEDULER_POLL_INTERVAL_SECONDS,
        tz=settings.tz,
    )

    dp["settings"] = settings
    dp["db"] = db
    dp["news_fetcher"] = news_fetcher
    dp["llm_router"] = llm_router
    dp["scheduler"] = scheduler

    async def on_startup() -> None:
        scheduler.start()
        me = await bot.get_me()
        logger.info("Bot started as @%s (id=%s) for admin_id=%s", me.username, me.id, settings.ADMIN_ID)

    async def on_shutdown() -> None:
        logger.info("Shutting down bot and services...")
        await scheduler.stop()
        await news_fetcher.close()
        await llm_router.close()
        await db.close()
        await bot.session.close()

    dp.startup.register(on_startup)
    dp.shutdown.register(on_shutdown)

    try:
        await dp.start_polling(
            bot,
            allowed_updates=dp.resolve_used_update_types(),
        )
    finally:
        # Defensive cleanup if polling terminates before shutdown hook fires.
        await scheduler.stop()


if __name__ == "__main__":
    asyncio.run(main())
