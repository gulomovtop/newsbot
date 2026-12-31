"""Scheduled posts queue management handlers."""

from __future__ import annotations

import html

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from bot.config import Settings
from bot.keyboards.inline import (
    MenuCB,
    QueueCB,
    cancel_kb,
    language_badge,
    queue_item_kb,
    queue_list_kb,
)
from bot.services.scheduler import PostScheduler
from bot.services.supabase_db import SupabaseDB
from bot.states import QueueRescheduleState
from bot.utils.telegram import safe_edit_or_send
from bot.utils.time_parser import TimeParseError, format_tashkent_time, parse_tashkent_time

router = Router(name="queue")


async def _channel_name_map(db: SupabaseDB) -> dict[int, str]:
    channels = await db.list_channels()
    return {ch.id: ch.title for ch in channels}


async def show_queue_menu(
    message: Message,
    db: SupabaseDB,
    settings: Settings,
    *,
    page: int = 0,
    edit: bool = True,
) -> None:
    """Display all pending scheduled posts ordered by scheduled_at (Asia/Tashkent)."""
    posts = await db.list_pending_posts()
    channel_names = await _channel_name_map(db)

    if not posts:
        text = (
            "📅 <b>Scheduled Queue</b>\n\n"
            "No pending posts in the queue.\n"
            "Use <b>📝 New Post</b> to generate and schedule posts."
        )
    else:
        text = (
            f"📅 <b>Scheduled Queue ({len(posts)} pending)</b>\n"
            "All times shown in <b>Asia/Tashkent</b>. Tap a post to preview or manage it:"
        )

    markup = queue_list_kb(posts, channel_names, settings.tz, page=page)
    if edit:
        await safe_edit_or_send(message, text, reply_markup=markup)
    else:
        await message.answer(text, reply_markup=markup, parse_mode="HTML")


async def show_queue_item(
    message: Message,
    db: SupabaseDB,
    settings: Settings,
    post_id: str,
    *,
    page: int = 0,
    edit: bool = True,
) -> None:
    """Show preview and management buttons for a single queued post."""
    post = await db.get_post(post_id)
    if not post or post.status != "pending":
        await show_queue_menu(message, db, settings, page=page, edit=edit)
        return

    channel = await db.get_channel(post.channel_id)
    ch_label = html.escape(channel.title) if channel else str(post.channel_id)
    when_str = format_tashkent_time(post.scheduled_at, tz=settings.tz)

    header = (
        f"📅 <b>Queued Post Preview</b>\n"
        f"📢 Channel: <b>{ch_label}</b>\n"
        f"🕒 Scheduled: <b>{html.escape(when_str)}</b> (Tashkent)\n"
        f"🌐 Language: <b>{language_badge(post.language)}</b>\n"
        f"────────────────────\n\n"
    )
    text = f"{header}{post.content}"
    markup = queue_item_kb(post.id, page=page)
    if edit:
        await safe_edit_or_send(message, text, reply_markup=markup)
    else:
        await message.answer(text, reply_markup=markup, parse_mode="HTML")


@router.callback_query(MenuCB.filter(F.action == "queue"))
async def cb_queue_open(
    callback: CallbackQuery,
    state: FSMContext,
    db: SupabaseDB,
    settings: Settings,
) -> None:
    """Open Queue view from Main Menu."""
    await state.clear()
    if callback.message:
        await show_queue_menu(callback.message, db, settings, page=0, edit=True)
    await callback.answer()


@router.callback_query(QueueCB.filter(F.action == "p"))
async def cb_queue_page(
    callback: CallbackQuery,
    callback_data: QueueCB,
    state: FSMContext,
    db: SupabaseDB,
    settings: Settings,
) -> None:
    """Refresh or paginate Queue list."""
    await state.clear()
    if callback.message:
        await show_queue_menu(
            callback.message, db, settings, page=callback_data.page, edit=True
        )
    await callback.answer()


@router.callback_query(QueueCB.filter(F.action == "v"))
async def cb_queue_view(
    callback: CallbackQuery,
    callback_data: QueueCB,
    state: FSMContext,
    db: SupabaseDB,
    settings: Settings,
) -> None:
    """View a queued post's preview and action controls."""
    await state.clear()
    if callback.message:
        await show_queue_item(
            callback.message,
            db,
            settings,
            callback_data.post_id,
            page=callback_data.page,
            edit=True,
        )
    await callback.answer()


@router.callback_query(QueueCB.filter(F.action == "now"))
async def cb_queue_post_now(
    callback: CallbackQuery,
    callback_data: QueueCB,
    db: SupabaseDB,
    settings: Settings,
    scheduler: PostScheduler,
) -> None:
    """Publish a pending post immediately."""
    post = await db.get_post(callback_data.post_id)
    if not post or post.status != "pending":
        await callback.answer("Post is no longer pending.", show_alert=True)
        if callback.message:
            await show_queue_menu(
                callback.message, db, settings, page=callback_data.page, edit=True
            )
        return

    ok, err = await scheduler.publish_post_now(post)
    if ok:
        await callback.answer("🚀 Post published to channel!")
    else:
        await callback.answer(f"❌ Failed to publish: {err}", show_alert=True)

    if callback.message:
        await show_queue_menu(
            callback.message, db, settings, page=callback_data.page, edit=True
        )


@router.callback_query(QueueCB.filter(F.action == "res"))
async def cb_queue_reschedule_prompt(
    callback: CallbackQuery,
    callback_data: QueueCB,
    state: FSMContext,
    db: SupabaseDB,
) -> None:
    """Prompt admin for a new Tashkent schedule time."""
    post = await db.get_post(callback_data.post_id)
    if not post or post.status != "pending":
        await callback.answer("Post is no longer pending.", show_alert=True)
        return

    await state.set_state(QueueRescheduleState.waiting_for_time)
    await state.update_data(
        reschedule_post_id=callback_data.post_id,
        reschedule_page=callback_data.page,
    )
    if callback.message:
        await safe_edit_or_send(
            callback.message,
            "🕒 <b>Reschedule Post</b>\n\n"
            "Send the new time in <b>Asia/Tashkent</b> timezone\n"
            "(e.g. <code>18:30</code> for today or <code>02.01 09:00</code>):",
            reply_markup=cancel_kb(
                QueueCB(
                    action="v",
                    post_id=callback_data.post_id,
                    page=callback_data.page,
                )
            ),
        )
    await callback.answer()


@router.message(QueueRescheduleState.waiting_for_time, F.text)
async def msg_queue_reschedule_time(
    message: Message,
    state: FSMContext,
    db: SupabaseDB,
    settings: Settings,
) -> None:
    """Parse new Tashkent time and update scheduled_at in Supabase."""
    data = await state.get_data()
    post_id = str(data.get("reschedule_post_id") or "")
    page = int(data.get("reschedule_page") or 0)

    try:
        new_utc = parse_tashkent_time(message.text or "", tz=settings.tz)
    except TimeParseError as exc:
        await message.answer(
            str(exc),
            reply_markup=cancel_kb(QueueCB(action="v", post_id=post_id, page=page)),
            parse_mode="HTML",
        )
        return

    await db.update_post_schedule(post_id, new_utc)
    await state.clear()
    new_local = format_tashkent_time(new_utc, tz=settings.tz)
    await message.answer(
        f"✅ Rescheduled for <b>{html.escape(new_local)}</b> (Tashkent).",
        parse_mode="HTML",
    )
    await show_queue_item(message, db, settings, post_id, page=page, edit=False)


@router.callback_query(QueueCB.filter(F.action == "del"))
async def cb_queue_delete(
    callback: CallbackQuery,
    callback_data: QueueCB,
    db: SupabaseDB,
    settings: Settings,
) -> None:
    """Cancel/delete a pending post from Queue."""
    await db.update_post_status(callback_data.post_id, "cancelled")
    if callback.message:
        await show_queue_menu(
            callback.message, db, settings, page=callback_data.page, edit=True
        )
    await callback.answer("🗑 Queued post deleted.")
