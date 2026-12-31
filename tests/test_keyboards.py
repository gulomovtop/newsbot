"""Tests for Bot API 9.4 inline button builders and callback payload lengths."""

from __future__ import annotations

import uuid

from bot.keyboards import emojis
from bot.keyboards.inline import (
    channels_list_kb,
    confirm_channel_delete_kb,
    draft_review_kb,
    main_menu_kb,
    make_button,
    new_post_count_kb,
    new_post_language_kb,
    new_post_length_kb,
    new_post_topic_kb,
    queue_item_kb,
    queue_list_kb,
    schedule_time_kb,
    sources_list_kb,
)
from bot.services.supabase_db import Channel, NewsSource, ScheduledPost
from bot.utils.time_parser import TASHKENT_TZ
from datetime import datetime, timezone


def _assert_all_callbacks_under_64_bytes(markup) -> None:
    for row in markup.inline_keyboard:
        for btn in row:
            if btn.callback_data is not None:
                assert len(btn.callback_data.encode("utf-8")) <= 64, btn.callback_data


def test_make_button_styles_and_custom_emoji_lookup(monkeypatch) -> None:
    btn_default = make_button("Test", callback_data="x", style="success", emoji_key="approve")
    assert btn_default.style == "success"
    assert btn_default.icon_custom_emoji_id is None

    monkeypatch.setitem(emojis.CUSTOM_EMOJI_IDS, "approve", "5432109876543210987")
    btn_emoji = make_button("Test", callback_data="x", style="primary", emoji_key="approve")
    assert btn_emoji.style == "primary"
    assert btn_emoji.icon_custom_emoji_id == "5432109876543210987"


def test_keyboard_styles_and_callback_byte_limits() -> None:
    sample_uuid = str(uuid.uuid4())
    channel = Channel(id=-1001234567890123, title="Tech News UZ", username="technewsuz")
    source = NewsSource(id=sample_uuid, category="Tech", name="TechCrunch", rss_url="https://tc.com/feed")
    post = ScheduledPost(
        id=sample_uuid,
        channel_id=channel.id,
        content="<b>Hello</b>",
        source_url="https://tc.com/1",
        language="uz",
        scheduled_at=datetime(2027, 1, 2, 4, 0, tzinfo=timezone.utc),
        status="pending",
    )

    markups = [
        main_menu_kb("uz"),
        channels_list_kb([channel]),
        confirm_channel_delete_kb(channel.id),
        sources_list_kb([source]),
        queue_list_kb([post], {channel.id: channel.title}, TASHKENT_TZ),
        queue_item_kb(sample_uuid, page=12),
        new_post_language_kb("uz"),
        new_post_topic_kb(),
        new_post_length_kb(),
        new_post_count_kb(),
        draft_review_kb(),
        schedule_time_kb(),
    ]
    for kb in markups:
        _assert_all_callbacks_under_64_bytes(kb)

    draft_buttons = [b for row in draft_review_kb().inline_keyboard for b in row]
    assert draft_buttons[0].style == "success"
    assert draft_buttons[1].style == "primary"
    assert draft_buttons[2].style == "danger"
