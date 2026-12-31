"""Channel management handlers (list, add with admin verification, remove)."""

from __future__ import annotations

import html

from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from bot.keyboards.inline import (
    ChannelCB,
    MenuCB,
    cancel_kb,
    channels_list_kb,
    confirm_channel_delete_kb,
)
from bot.services.supabase_db import SupabaseDB
from bot.states import AddChannelState
from bot.utils.telegram import resolve_and_verify_channel, safe_edit_or_send

router = Router(name="channels")


async def show_channels_menu(
    message: Message,
    db: SupabaseDB,
    *,
    edit: bool = True,
) -> None:
    """Render the saved channels list."""
    channels = await db.list_channels()
    if not channels:
        text = (
            "📢 <b>Saved Channels</b>\n\n"
            "No channels configured yet.\n"
            "Tap <b>➕ Add Channel</b> to connect a Telegram channel."
        )
    else:
        lines = ["📢 <b>Saved Channels</b>\n"]
        for idx, ch in enumerate(channels, start=1):
            handle = f" (@{html.escape(ch.username)})" if ch.username else ""
            lines.append(
                f"{idx}. <b>{html.escape(ch.title)}</b>{handle} — <code>{ch.id}</code>"
            )
        text = "\n".join(lines)

    markup = channels_list_kb(channels)
    if edit:
        await safe_edit_or_send(message, text, reply_markup=markup)
    else:
        await message.answer(text, reply_markup=markup, parse_mode="HTML")


@router.callback_query(MenuCB.filter(F.action == "channels"))
async def cb_channels_list(
    callback: CallbackQuery,
    state: FSMContext,
    db: SupabaseDB,
) -> None:
    """Show saved channels menu."""
    await state.clear()
    if callback.message:
        await show_channels_menu(callback.message, db, edit=True)
    await callback.answer()


@router.callback_query(ChannelCB.filter(F.action == "info"))
async def cb_channel_info(
    callback: CallbackQuery,
    callback_data: ChannelCB,
    db: SupabaseDB,
) -> None:
    """Show quick channel metadata toast."""
    channel = await db.get_channel(callback_data.channel_id)
    if not channel:
        await callback.answer("Channel not found.", show_alert=True)
        return
    handle = f"@{channel.username}" if channel.username else "Private channel"
    await callback.answer(f"{channel.title}\n{handle} | ID: {channel.id}", show_alert=True)


@router.callback_query(ChannelCB.filter(F.action == "add"))
async def cb_add_channel_prompt(
    callback: CallbackQuery,
    state: FSMContext,
) -> None:
    """Prompt admin to forward a channel post or send @username."""
    await state.set_state(AddChannelState.waiting_for_channel)
    text = (
        "➕ <b>Add Telegram Channel</b>\n\n"
        "1. Add this bot as an <b>Administrator</b> in your channel with <b>Post Messages</b> permission.\n"
        "2. Forward any message from that channel here, or send its <code>@username</code> "
        "(or <code>-100...</code> channel ID)."
    )
    if callback.message:
        await safe_edit_or_send(
            callback.message,
            text,
            reply_markup=cancel_kb(MenuCB(action="channels")),
        )
    await callback.answer()


@router.message(AddChannelState.waiting_for_channel)
async def msg_receive_channel(
    message: Message,
    state: FSMContext,
    bot: Bot,
    db: SupabaseDB,
) -> None:
    """Verify bot posting rights in the channel and persist it to Supabase."""
    channel, error = await resolve_and_verify_channel(bot, message)
    if error or channel is None:
        await message.answer(
            error or "❌ Could not verify channel.",
            reply_markup=cancel_kb(MenuCB(action="channels")),
            parse_mode="HTML",
        )
        return

    await db.upsert_channel(channel.id, channel.title, channel.username)
    await state.clear()
    await message.answer(
        f"✅ Channel <b>{html.escape(channel.title)}</b> verified and saved!",
        parse_mode="HTML",
    )
    await show_channels_menu(message, db, edit=False)


@router.callback_query(ChannelCB.filter(F.action == "rm"))
async def cb_confirm_remove_channel(
    callback: CallbackQuery,
    callback_data: ChannelCB,
    db: SupabaseDB,
) -> None:
    """Ask confirmation before removing a channel and its cascaded scheduled posts."""
    channel = await db.get_channel(callback_data.channel_id)
    if not channel:
        await callback.answer("Channel already removed.", show_alert=True)
        if callback.message:
            await show_channels_menu(callback.message, db, edit=True)
        return

    text = (
        f"🗑 <b>Remove channel?</b>\n\n"
        f"Channel: <b>{html.escape(channel.title)}</b> (<code>{channel.id}</code>)\n"
        "Any pending scheduled posts targeting this channel will also be deleted."
    )
    if callback.message:
        await safe_edit_or_send(
            callback.message,
            text,
            reply_markup=confirm_channel_delete_kb(channel.id),
        )
    await callback.answer()


@router.callback_query(ChannelCB.filter(F.action == "rm_ok"))
async def cb_remove_channel_execute(
    callback: CallbackQuery,
    callback_data: ChannelCB,
    db: SupabaseDB,
) -> None:
    """Delete confirmed channel from Supabase."""
    await db.delete_channel(callback_data.channel_id)
    if callback.message:
        await show_channels_menu(callback.message, db, edit=True)
    await callback.answer("🗑 Channel removed.")
