"""Inline keyboard builders with Bot API 9.4+ style and custom emoji support."""

from __future__ import annotations

import math
from datetime import datetime
from typing import TYPE_CHECKING, Any, Literal, Sequence
from zoneinfo import ZoneInfo

from aiogram.filters.callback_data import CallbackData
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from bot.keyboards.emojis import CUSTOM_EMOJI_IDS

if TYPE_CHECKING:
    from bot.services.supabase_db import Channel, NewsSource, ScheduledPost

ButtonStyle = Literal["primary", "success", "danger"]

PRESET_TOPICS: tuple[tuple[str, str, str], ...] = (
    ("Tech", "💻 Tech", "topic_tech"),
    ("Education", "🎓 Education", "topic_education"),
    ("Politics", "🏛 Politics", "topic_politics"),
    ("Drones", "🛸 Drones", "topic_drones"),
    ("World", "🌍 World", "topic_world"),
    ("Business", "💼 Business", "topic_business"),
)

LENGTH_OPTIONS: tuple[tuple[str, str, str], ...] = (
    ("short", "⚡ Short (10–30 words)", "len_short"),
    ("medium", "📄 Medium (30–60 words)", "len_medium"),
    ("long", "📰 Long (100–200 words)", "len_long"),
)


class MenuCB(CallbackData, prefix="m"):
    """Main menu navigation callbacks."""

    action: str


class ChannelCB(CallbackData, prefix="ch"):
    """Channel management and selection callbacks."""

    action: str
    channel_id: int = 0


class SourceCB(CallbackData, prefix="sr"):
    """RSS source management callbacks."""

    action: str
    value: str = ""


class QueueCB(CallbackData, prefix="q"):
    """Scheduled queue management callbacks."""

    action: str
    post_id: str = ""
    page: int = 0


class NewPostCB(CallbackData, prefix="np"):
    """New Post FSM wizard callbacks."""

    action: str
    value: str = ""


def make_button(
    text: str,
    *,
    callback_data: str | CallbackData | None = None,
    url: str | None = None,
    style: ButtonStyle | None = None,
    emoji_key: str | None = None,
) -> InlineKeyboardButton:
    """Build an InlineKeyboardButton with optional Bot API 9.4+ style and custom emoji."""
    packed_cb = (
        callback_data.pack()
        if isinstance(callback_data, CallbackData)
        else callback_data
    )
    custom_emoji_id = CUSTOM_EMOJI_IDS.get(emoji_key) if emoji_key else None

    kwargs: dict[str, Any] = {"text": text}
    if packed_cb is not None:
        kwargs["callback_data"] = packed_cb
    if url is not None:
        kwargs["url"] = url
    if style is not None:
        kwargs["style"] = style
    if custom_emoji_id:
        kwargs["icon_custom_emoji_id"] = custom_emoji_id
    return InlineKeyboardButton(**kwargs)


def _truncate(text: str, limit: int) -> str:
    clean = " ".join(text.split())
    if len(clean) <= limit:
        return clean
    return clean[: limit - 1].rstrip() + "…"


def language_badge(lang: str) -> str:
    """Return human-readable flag badge for 'uz' or 'en'."""
    return "🇺🇿 UZ" if lang == "uz" else "🇬🇧 EN"


def main_menu_kb(language: str) -> InlineKeyboardMarkup:
    """Main admin menu inline keyboard."""
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                make_button(
                    "📝 New Post",
                    callback_data=MenuCB(action="new"),
                    style="primary",
                    emoji_key="new_post",
                )
            ],
            [
                make_button(
                    "📢 Channels",
                    callback_data=MenuCB(action="channels"),
                    emoji_key="channels",
                ),
                make_button(
                    "📅 Queue",
                    callback_data=MenuCB(action="queue"),
                    emoji_key="queue",
                ),
            ],
            [
                make_button(
                    f"🌐 Language: {language_badge(language)}",
                    callback_data=MenuCB(action="lang"),
                    emoji_key="language",
                )
            ],
            [
                make_button(
                    "⚙️ Sources",
                    callback_data=MenuCB(action="sources"),
                    emoji_key="sources",
                )
            ],
        ]
    )


def cancel_kb(back_cb: CallbackData | str) -> InlineKeyboardMarkup:
    """Single Cancel button keyboard."""
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                make_button(
                    "❌ Cancel",
                    callback_data=back_cb,
                    style="danger",
                    emoji_key="cancel",
                )
            ]
        ]
    )


def channels_list_kb(channels: Sequence[Channel]) -> InlineKeyboardMarkup:
    """Saved channels list with per-channel Remove and Add Channel actions."""
    rows: list[list[InlineKeyboardButton]] = []
    for ch in channels:
        label = _truncate(ch.title, 22)
        rows.append(
            [
                make_button(
                    f"📢 {label}",
                    callback_data=ChannelCB(action="info", channel_id=ch.id),
                ),
                make_button(
                    "🗑 Remove",
                    callback_data=ChannelCB(action="rm", channel_id=ch.id),
                    style="danger",
                    emoji_key="remove",
                ),
            ]
        )

    rows.append(
        [
            make_button(
                "➕ Add Channel",
                callback_data=ChannelCB(action="add"),
                style="primary",
                emoji_key="add",
            ),
            make_button(
                "⬅️ Back",
                callback_data=MenuCB(action="home"),
                emoji_key="back",
            ),
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def confirm_channel_delete_kb(channel_id: int) -> InlineKeyboardMarkup:
    """Confirm or cancel removing a saved channel."""
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                make_button(
                    "✅ Confirm",
                    callback_data=ChannelCB(action="rm_ok", channel_id=channel_id),
                    style="success",
                    emoji_key="confirm",
                ),
                make_button(
                    "❌ Cancel",
                    callback_data=MenuCB(action="channels"),
                    style="danger",
                    emoji_key="cancel",
                ),
            ]
        ]
    )


def sources_list_kb(
    sources: Sequence[NewsSource],
    page: int = 0,
    page_size: int = 6,
) -> InlineKeyboardMarkup:
    """Paginated RSS sources list with delete buttons."""
    total_pages = max(1, math.ceil(len(sources) / page_size))
    safe_page = max(0, min(page, total_pages - 1))
    start = safe_page * page_size
    chunk = sources[start : start + page_size]

    rows: list[list[InlineKeyboardButton]] = []
    for src in chunk:
        label = _truncate(f"{src.category} • {src.name}", 24)
        rows.append(
            [
                make_button(
                    f"📰 {label}",
                    url=src.rss_url,
                ),
                make_button(
                    "🗑 Delete",
                    callback_data=SourceCB(action="del", value=src.id),
                    style="danger",
                    emoji_key="delete",
                ),
            ]
        )

    if total_pages > 1:
        nav_row: list[InlineKeyboardButton] = []
        if safe_page > 0:
            nav_row.append(
                make_button(
                    "⬅️ Prev",
                    callback_data=SourceCB(action="page", value=str(safe_page - 1)),
                )
            )
        nav_row.append(
            make_button(
                f"📄 {safe_page + 1}/{total_pages}",
                callback_data=SourceCB(action="page", value=str(safe_page)),
            )
        )
        if safe_page < total_pages - 1:
            nav_row.append(
                make_button(
                    "Next ➡️",
                    callback_data=SourceCB(action="page", value=str(safe_page + 1)),
                )
            )
        rows.append(nav_row)

    rows.append(
        [
            make_button(
                "➕ Add Source",
                callback_data=SourceCB(action="add"),
                style="primary",
                emoji_key="add",
            ),
            make_button(
                "⬅️ Back",
                callback_data=MenuCB(action="home"),
                emoji_key="back",
            ),
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def source_categories_kb() -> InlineKeyboardMarkup:
    """Category picker when adding a new RSS source."""
    rows: list[list[InlineKeyboardButton]] = []
    for idx in range(0, len(PRESET_TOPICS), 2):
        pair = PRESET_TOPICS[idx : idx + 2]
        rows.append(
            [
                make_button(
                    label,
                    callback_data=SourceCB(action="cat", value=key),
                    emoji_key=emoji_key,
                )
                for key, label, emoji_key in pair
            ]
        )
    rows.append(
        [
            make_button(
                "✍️ Custom Category",
                callback_data=SourceCB(action="custom_cat"),
                style="primary",
                emoji_key="topic_custom",
            )
        ]
    )
    rows.append(
        [
            make_button(
                "❌ Cancel",
                callback_data=MenuCB(action="sources"),
                style="danger",
                emoji_key="cancel",
            )
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def queue_list_kb(
    posts: Sequence[ScheduledPost],
    channel_names: dict[int, str],
    tz: ZoneInfo,
    page: int = 0,
    page_size: int = 8,
) -> InlineKeyboardMarkup:
    """Paginated list of pending scheduled posts ordered by scheduled_at."""
    total_pages = max(1, math.ceil(len(posts) / page_size))
    safe_page = max(0, min(page, total_pages - 1))
    start = safe_page * page_size
    chunk = posts[start : start + page_size]

    rows: list[list[InlineKeyboardButton]] = []
    for post in chunk:
        local_dt = (
            post.scheduled_at.astimezone(tz)
            if isinstance(post.scheduled_at, datetime)
            else post.scheduled_at
        )
        time_str = local_dt.strftime("%d.%m %H:%M")
        ch_name = _truncate(channel_names.get(post.channel_id, str(post.channel_id)), 14)
        rows.append(
            [
                make_button(
                    f"🕒 {time_str} | {ch_name}",
                    callback_data=QueueCB(action="v", post_id=post.id, page=safe_page),
                )
            ]
        )

    if total_pages > 1:
        nav_row: list[InlineKeyboardButton] = []
        if safe_page > 0:
            nav_row.append(
                make_button(
                    "⬅️ Prev",
                    callback_data=QueueCB(action="p", page=safe_page - 1),
                )
            )
        nav_row.append(
            make_button(
                f"📄 {safe_page + 1}/{total_pages}",
                callback_data=QueueCB(action="p", page=safe_page),
            )
        )
        if safe_page < total_pages - 1:
            nav_row.append(
                make_button(
                    "Next ➡️",
                    callback_data=QueueCB(action="p", page=safe_page + 1),
                )
            )
        rows.append(nav_row)

    rows.append(
        [
            make_button(
                "🔄 Refresh",
                callback_data=QueueCB(action="p", page=safe_page),
                style="primary",
                emoji_key="refresh",
            ),
            make_button(
                "⬅️ Back",
                callback_data=MenuCB(action="home"),
                emoji_key="back",
            ),
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def queue_item_kb(post_id: str, page: int = 0) -> InlineKeyboardMarkup:
    """Action controls for a single pending queued post."""
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                make_button(
                    "🚀 Post Now",
                    callback_data=QueueCB(action="now", post_id=post_id, page=page),
                    style="success",
                    emoji_key="post_now",
                ),
                make_button(
                    "🕒 Reschedule",
                    callback_data=QueueCB(action="res", post_id=post_id, page=page),
                    style="primary",
                    emoji_key="reschedule",
                ),
            ],
            [
                make_button(
                    "🗑 Delete",
                    callback_data=QueueCB(action="del", post_id=post_id, page=page),
                    style="danger",
                    emoji_key="delete",
                ),
                make_button(
                    "⬅️ Back",
                    callback_data=QueueCB(action="p", page=page),
                    emoji_key="back",
                ),
            ],
        ]
    )


def new_post_channels_kb(channels: Sequence[Channel]) -> InlineKeyboardMarkup:
    """Channel selector for New Post wizard."""
    if not channels:
        return InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    make_button(
                        "➕ Add Channel",
                        callback_data=ChannelCB(action="add"),
                        style="primary",
                        emoji_key="add",
                    ),
                    make_button(
                        "⬅️ Back",
                        callback_data=MenuCB(action="home"),
                        emoji_key="back",
                    ),
                ]
            ]
        )

    rows: list[list[InlineKeyboardButton]] = []
    for ch in channels:
        suffix = f" (@{ch.username})" if ch.username else ""
        label = _truncate(f"{ch.title}{suffix}", 34)
        rows.append(
            [
                make_button(
                    f"📢 {label}",
                    callback_data=ChannelCB(action="sel", channel_id=ch.id),
                )
            ]
        )
    rows.append(
        [
            make_button(
                "❌ Cancel",
                callback_data=NewPostCB(action="cancel"),
                style="danger",
                emoji_key="cancel",
            )
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def new_post_language_kb(language: str) -> InlineKeyboardMarkup:
    """Confirm or switch output language for current session."""
    alt_lang = "en" if language == "uz" else "uz"
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                make_button(
                    f"✅ Confirm ({language_badge(language)})",
                    callback_data=NewPostCB(action="lang_ok", value=language),
                    style="success",
                    emoji_key="confirm",
                )
            ],
            [
                make_button(
                    f"🔄 Switch to {language_badge(alt_lang)}",
                    callback_data=NewPostCB(action="lang_sw", value=alt_lang),
                    style="primary",
                    emoji_key="language",
                )
            ],
            [
                make_button(
                    "❌ Cancel",
                    callback_data=NewPostCB(action="cancel"),
                    style="danger",
                    emoji_key="cancel",
                )
            ],
        ]
    )


def new_post_topic_kb() -> InlineKeyboardMarkup:
    """Preset topics + Custom Topic button."""
    rows: list[list[InlineKeyboardButton]] = []
    for idx in range(0, len(PRESET_TOPICS), 2):
        pair = PRESET_TOPICS[idx : idx + 2]
        rows.append(
            [
                make_button(
                    label,
                    callback_data=NewPostCB(action="topic", value=key),
                    emoji_key=emoji_key,
                )
                for key, label, emoji_key in pair
            ]
        )
    rows.append(
        [
            make_button(
                "✍️ Custom Topic",
                callback_data=NewPostCB(action="custom_topic"),
                style="primary",
                emoji_key="topic_custom",
            )
        ]
    )
    rows.append(
        [
            make_button(
                "❌ Cancel",
                callback_data=NewPostCB(action="cancel"),
                style="danger",
                emoji_key="cancel",
            )
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def new_post_length_kb() -> InlineKeyboardMarkup:
    """Post length selector."""
    rows = [
        [
            make_button(
                label,
                callback_data=NewPostCB(action="len", value=key),
                emoji_key=emoji_key,
            )
        ]
        for key, label, emoji_key in LENGTH_OPTIONS
    ]
    rows.append(
        [
            make_button(
                "❌ Cancel",
                callback_data=NewPostCB(action="cancel"),
                style="danger",
                emoji_key="cancel",
            )
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def new_post_count_kb() -> InlineKeyboardMarkup:
    """Post count selector (1 to 5)."""
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                make_button(
                    str(n),
                    callback_data=NewPostCB(action="cnt", value=str(n)),
                )
                for n in range(1, 6)
            ],
            [
                make_button(
                    "❌ Cancel",
                    callback_data=NewPostCB(action="cancel"),
                    style="danger",
                    emoji_key="cancel",
                )
            ],
        ]
    )


def draft_review_kb() -> InlineKeyboardMarkup:
    """Draft review actions: Approve, Regenerate, Cancel."""
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                make_button(
                    "✅ Approve",
                    callback_data=NewPostCB(action="approve"),
                    style="success",
                    emoji_key="approve",
                ),
                make_button(
                    "🔄 Regenerate",
                    callback_data=NewPostCB(action="regen"),
                    style="primary",
                    emoji_key="regenerate",
                ),
            ],
            [
                make_button(
                    "❌ Cancel",
                    callback_data=NewPostCB(action="skip"),
                    style="danger",
                    emoji_key="cancel",
                )
            ],
        ]
    )


def draft_retry_kb() -> InlineKeyboardMarkup:
    """Failure recovery actions when draft generation fails: Regenerate or Cancel."""
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                make_button(
                    "🔄 Regenerate",
                    callback_data=NewPostCB(action="regen"),
                    style="primary",
                    emoji_key="regenerate",
                ),
                make_button(
                    "❌ Cancel",
                    callback_data=NewPostCB(action="skip"),
                    style="danger",
                    emoji_key="cancel",
                ),
            ]
        ]
    )


def schedule_time_kb() -> InlineKeyboardMarkup:
    """Scheduling step buttons: Post Now or Cancel."""
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                make_button(
                    "🚀 Post Now",
                    callback_data=NewPostCB(action="now"),
                    style="success",
                    emoji_key="post_now",
                )
            ],
            [
                make_button(
                    "❌ Cancel",
                    callback_data=NewPostCB(action="skip"),
                    style="danger",
                    emoji_key="cancel",
                )
            ],
        ]
    )
