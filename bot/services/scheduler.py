"""Resilient async background scheduler for publishing queued posts."""

from __future__ import annotations

import asyncio
import contextlib
import html
import logging
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from aiogram.types import LinkPreviewOptions

from bot.services.supabase_db import ScheduledPost, SupabaseDB
from bot.utils.time_parser import TASHKENT_TZ, format_tashkent_time

logger = logging.getLogger(__name__)


class PostScheduler:
    """Polls Supabase every N seconds for due pending posts and publishes them."""

    def __init__(
        self,
        *,
        bot: Bot,
        db: SupabaseDB,
        admin_id: int,
        poll_interval_seconds: int = 30,
        tz: ZoneInfo = TASHKENT_TZ,
    ) -> None:
        self.bot = bot
        self.db = db
        self.admin_id = admin_id
        self.poll_interval_seconds = poll_interval_seconds
        self.tz = tz
        self._task: asyncio.Task[None] | None = None
        self._stop_event = asyncio.Event()

    def start(self) -> None:
        """Start the background polling task if not already running."""
        if self._task is not None and not self._task.done():
            return
        self._stop_event.clear()
        self._task = asyncio.create_task(self._poll_loop(), name="post-scheduler")
        logger.info(
            "Background post scheduler started (interval=%ds, tz=%s)",
            self.poll_interval_seconds,
            self.tz.key,
        )

    async def stop(self) -> None:
        """Stop the background scheduler gracefully."""
        self._stop_event.set()
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None
        logger.info("Background post scheduler stopped")

    async def publish_post_now(self, post: ScheduledPost) -> tuple[bool, str | None]:
        """Publish a post immediately to its target channel and persist status."""
        try:
            await self.bot.send_message(
                chat_id=post.channel_id,
                text=post.content,
                parse_mode="HTML",
                link_preview_options=LinkPreviewOptions(is_disabled=True),
            )
            await self.db.update_post_status(post.id, "sent")
            logger.info("Published post %s to channel %s", post.id, post.channel_id)
            return True, None
        except TelegramAPIError as exc:
            err_msg = str(exc)
            logger.error(
                "Telegram error publishing post %s to channel %s: %s",
                post.id,
                post.channel_id,
                err_msg,
            )
            await self.db.update_post_status(post.id, "failed")
            return False, err_msg
        except Exception as exc:
            err_msg = str(exc)
            logger.exception(
                "Unexpected error publishing post %s to channel %s",
                post.id,
                post.channel_id,
            )
            await self.db.update_post_status(post.id, "failed")
            return False, err_msg

    async def _notify_failure(self, post: ScheduledPost, error_msg: str) -> None:
        when_str = format_tashkent_time(post.scheduled_at, tz=self.tz)
        alert = (
            "⚠️ <b>Scheduled Post Failed</b>\n\n"
            f"<b>Channel ID:</b> <code>{post.channel_id}</code>\n"
            f"<b>Scheduled:</b> {html.escape(when_str)} (Tashkent)\n"
            f"<b>Post ID:</b> <code>{html.escape(post.id)}</code>\n"
            f"<b>Error:</b> <code>{html.escape(error_msg[:500])}</code>"
        )
        try:
            await self.bot.send_message(
                chat_id=self.admin_id,
                text=alert,
                parse_mode="HTML",
                link_preview_options=LinkPreviewOptions(is_disabled=True),
            )
        except Exception:
            logger.exception("Failed to send error alert to admin %s", self.admin_id)

    async def run_once(self) -> int:
        """Process all currently due pending posts once; returns count processed."""
        now_utc = datetime.now(timezone.utc)
        due_posts = await self.db.get_due_pending_posts(now_utc)
        for post in due_posts:
            ok, err = await self.publish_post_now(post)
            if not ok and err:
                await self._notify_failure(post, err)
        return len(due_posts)

    async def _poll_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                await self.run_once()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Scheduler poll iteration failed; will retry next cycle")

            try:
                await asyncio.wait_for(
                    self._stop_event.wait(),
                    timeout=self.poll_interval_seconds,
                )
            except asyncio.TimeoutError:
                continue
