"""Telegram helper utilities for safe message editing and channel verification."""

from __future__ import annotations

import logging
import re
from typing import TYPE_CHECKING

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.types import InlineKeyboardMarkup, LinkPreviewOptions, Message
from aiogram.types.message_origin_channel import MessageOriginChannel

if TYPE_CHECKING:
    from bot.services.supabase_db import Channel

logger = logging.getLogger(__name__)

_USERNAME_LINK_RE = re.compile(
    r"^(?:https?://)?(?:t\.me|telegram\.me)/([A-Za-z][A-Za-z0-9_]{3,})$",
    re.IGNORECASE,
)
_AT_USERNAME_RE = re.compile(r"^@([A-Za-z][A-Za-z0-9_]{3,})$")
_NUMERIC_ID_RE = re.compile(r"^-100\d{5,}$")


async def safe_edit_or_send(
    message: Message,
    text: str,
    *,
    reply_markup: InlineKeyboardMarkup | None = None,
    disable_web_page_preview: bool = True,
) -> Message:
    """Edit the given message in-place when possible, or send a new reply."""
    preview_opts = LinkPreviewOptions(is_disabled=disable_web_page_preview)
    try:
        edited = await message.edit_text(
            text=text,
            reply_markup=reply_markup,
            parse_mode="HTML",
            link_preview_options=preview_opts,
        )
        if isinstance(edited, Message):
            return edited
        return message
    except TelegramBadRequest as exc:
        err = str(exc).lower()
        if "message is not modified" in err:
            return message
        logger.debug("Falling back to message.answer because edit failed: %s", exc)
    except TelegramAPIError as exc:
        logger.debug("Falling back to message.answer after Telegram API error: %s", exc)

    return await message.answer(
        text=text,
        reply_markup=reply_markup,
        parse_mode="HTML",
        link_preview_options=preview_opts,
    )


def parse_channel_identifier(raw: str) -> str | int | None:
    """Parse @username, https://t.me/username, or -100... channel ID."""
    text = raw.strip()
    if not text:
        return None
    if _NUMERIC_ID_RE.match(text):
        return int(text)
    if match := _AT_USERNAME_RE.match(text):
        return f"@{match.group(1)}"
    if match := _USERNAME_LINK_RE.match(text):
        return f"@{match.group(1)}"
    return None


async def resolve_and_verify_channel(
    bot: Bot,
    message: Message,
) -> tuple[Channel | None, str | None]:
    """Resolve channel from forwarded message or @username and verify bot posting rights."""
    from bot.services.supabase_db import Channel

    chat = None
    if message.forward_origin is not None:
        if isinstance(message.forward_origin, MessageOriginChannel):
            chat = message.forward_origin.chat
        else:
            return (
                None,
                "⚠️ That forwarded message is not from a Telegram channel.\n"
                "Please forward a post from the channel or send its <code>@username</code>.",
            )
    elif message.text:
        identifier = parse_channel_identifier(message.text)
        if identifier is None:
            return (
                None,
                "⚠️ Invalid channel reference.\n"
                "Forward a message from the channel, or send <code>@channel_username</code>, "
                "<code>https://t.me/channel_username</code>, or a <code>-100...</code> ID.",
            )
        try:
            chat = await bot.get_chat(identifier)
        except TelegramAPIError as exc:
            return (
                None,
                f"❌ Could not find channel <code>{identifier}</code>.\n"
                f"Make sure the bot is added to the channel as an admin.\n<i>Details: {exc}</i>",
            )
    else:
        return (
            None,
            "⚠️ Please forward a message from the channel or send its <code>@username</code>.",
        )

    if chat.type != "channel":
        return (
            None,
            "⚠️ That chat is not a Telegram channel. Please select a broadcast channel.",
        )

    try:
        bot_id = bot.id
        member = await bot.get_chat_member(chat_id=chat.id, user_id=bot_id)
    except TelegramAPIError as exc:
        return (
            None,
            f"❌ Cannot verify bot permissions in <b>{chat.title}</b>.\n"
            f"Please add this bot as a channel administrator with <b>Post Messages</b> permission.\n"
            f"<i>Details: {exc}</i>",
        )

    can_post = (
        member.status == "administrator"
        and bool(getattr(member, "can_post_messages", False))
    ) or member.status == "creator"

    if not can_post:
        return (
            None,
            f"❌ Bot lacks posting rights in <b>{chat.title}</b>.\n"
            "Grant the bot administrator role with <b>Post Messages</b> enabled, then try again.",
        )

    return (
        Channel(
            id=chat.id,
            title=chat.title or str(chat.id),
            username=chat.username,
        ),
        None,
    )
