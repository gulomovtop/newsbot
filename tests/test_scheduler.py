"""Tests for background PostScheduler delivery and error reporting."""

from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import AsyncMock

import pytest
from aiogram.exceptions import TelegramBadRequest
from aiogram.methods import SendMessage

from bot.services.scheduler import PostScheduler
from bot.services.supabase_db import ScheduledPost


def _sample_post() -> ScheduledPost:
    return ScheduledPost(
        id="00000000-0000-0000-0000-000000000001",
        channel_id=-100999999999,
        content="<b>Test Post</b>\n\nBody\n\n#justgulomov",
        source_url="https://example.com/1",
        language="en",
        scheduled_at=datetime(2026, 12, 31, 6, 0, tzinfo=timezone.utc),
        status="pending",
    )


@pytest.mark.asyncio
async def test_scheduler_publishes_due_posts() -> None:
    bot = AsyncMock()
    db = AsyncMock()
    post = _sample_post()
    db.get_due_pending_posts.return_value = [post]

    scheduler = PostScheduler(bot=bot, db=db, admin_id=12345)
    processed = await scheduler.run_once()

    assert processed == 1
    bot.send_message.assert_awaited_once()
    call_kwargs = bot.send_message.await_args.kwargs
    assert call_kwargs["chat_id"] == post.channel_id
    assert call_kwargs["parse_mode"] == "HTML"
    assert call_kwargs["link_preview_options"].is_disabled is True
    db.update_post_status.assert_awaited_once_with(post.id, "sent")


@pytest.mark.asyncio
async def test_scheduler_marks_failed_and_notifies_admin() -> None:
    bot = AsyncMock()
    bot.send_message.side_effect = [
        TelegramBadRequest(method=SendMessage(chat_id=-100, text="x"), message="Chat not found"),
        None,  # admin error alert succeeds
    ]
    db = AsyncMock()
    post = _sample_post()
    db.get_due_pending_posts.return_value = [post]

    scheduler = PostScheduler(bot=bot, db=db, admin_id=55555)
    processed = await scheduler.run_once()

    assert processed == 1
    db.update_post_status.assert_awaited_once_with(post.id, "failed")
    assert bot.send_message.await_count == 2
    assert bot.send_message.await_args_list[1].kwargs["chat_id"] == 55555
