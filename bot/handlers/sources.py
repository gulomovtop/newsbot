"""RSS news source management handlers."""

from __future__ import annotations

import html

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from bot.keyboards.inline import (
    MenuCB,
    SourceCB,
    cancel_kb,
    source_categories_kb,
    sources_list_kb,
)
from bot.services.news_fetcher import NewsFetcher
from bot.services.supabase_db import SupabaseDB
from bot.states import AddSourceState
from bot.utils.telegram import safe_edit_or_send

router = Router(name="sources")


async def show_sources_menu(
    message: Message,
    db: SupabaseDB,
    *,
    page: int = 0,
    edit: bool = True,
) -> None:
    """Render saved RSS news sources."""
    sources = await db.list_sources()
    if not sources:
        text = (
            "⚙️ <b>RSS News Sources</b>\n\n"
            "No RSS sources saved yet.\n"
            "Tap <b>➕ Add Source</b> to register a feed for a news category."
        )
    else:
        grouped: dict[str, int] = {}
        for src in sources:
            grouped[src.category] = grouped.get(src.category, 0) + 1
        summary = ", ".join(
            f"{html.escape(cat)} ({cnt})" for cat, cnt in sorted(grouped.items())
        )
        text = (
            "⚙️ <b>RSS News Sources</b>\n\n"
            f"Total: <b>{len(sources)}</b> — {summary}\n"
            "Tap a feed name to open its URL or <b>🗑 Delete</b> to remove it."
        )

    markup = sources_list_kb(sources, page=page)
    if edit:
        await safe_edit_or_send(message, text, reply_markup=markup)
    else:
        await message.answer(text, reply_markup=markup, parse_mode="HTML")


@router.callback_query(MenuCB.filter(F.action == "sources"))
async def cb_sources_list(
    callback: CallbackQuery,
    state: FSMContext,
    db: SupabaseDB,
) -> None:
    """Show RSS sources list."""
    await state.clear()
    if callback.message:
        await show_sources_menu(callback.message, db, page=0, edit=True)
    await callback.answer()


@router.callback_query(SourceCB.filter(F.action == "page"))
async def cb_sources_page(
    callback: CallbackQuery,
    callback_data: SourceCB,
    db: SupabaseDB,
) -> None:
    """Paginate RSS sources."""
    page = int(callback_data.value) if callback_data.value.isdigit() else 0
    if callback.message:
        await show_sources_menu(callback.message, db, page=page, edit=True)
    await callback.answer()


@router.callback_query(SourceCB.filter(F.action == "add"))
async def cb_add_source_category(
    callback: CallbackQuery,
    state: FSMContext,
) -> None:
    """Start Add Source flow by selecting a category."""
    await state.set_state(AddSourceState.waiting_for_category)
    if callback.message:
        await safe_edit_or_send(
            callback.message,
            "⚙️ <b>Add RSS Source — Step 1/2</b>\n\nSelect a category or enter a custom one:",
            reply_markup=source_categories_kb(),
        )
    await callback.answer()


@router.callback_query(
    AddSourceState.waiting_for_category,
    SourceCB.filter(F.action == "cat"),
)
async def cb_source_preset_category(
    callback: CallbackQuery,
    callback_data: SourceCB,
    state: FSMContext,
) -> None:
    """Store chosen preset category and prompt for RSS URL."""
    category = callback_data.value
    await state.update_data(source_category=category)
    await state.set_state(AddSourceState.waiting_for_rss_url)
    if callback.message:
        await safe_edit_or_send(
            callback.message,
            f"⚙️ <b>Add RSS Source — Step 2/2</b>\n"
            f"Category: <b>{html.escape(category)}</b>\n\n"
            "Send the RSS feed URL (e.g. <code>https://techcrunch.com/feed/</code>)\n"
            "or <code>Name | https://...</code> to set a custom display name:",
            reply_markup=cancel_kb(MenuCB(action="sources")),
        )
    await callback.answer()


@router.callback_query(
    AddSourceState.waiting_for_category,
    SourceCB.filter(F.action == "custom_cat"),
)
async def cb_source_custom_category(
    callback: CallbackQuery,
    state: FSMContext,
) -> None:
    """Prompt admin to type a custom category name."""
    await state.set_state(AddSourceState.waiting_for_custom_category)
    if callback.message:
        await safe_edit_or_send(
            callback.message,
            "✍️ <b>Custom Category</b>\n\nType the category name (e.g. <code>AI</code>, <code>Crypto</code>):",
            reply_markup=cancel_kb(MenuCB(action="sources")),
        )
    await callback.answer()


@router.message(AddSourceState.waiting_for_custom_category, F.text)
async def msg_source_custom_category(
    message: Message,
    state: FSMContext,
) -> None:
    """Save custom category and prompt for RSS URL."""
    category = " ".join((message.text or "").split())[:40]
    if not category:
        await message.answer(
            "⚠️ Category name cannot be empty. Please try again:",
            reply_markup=cancel_kb(MenuCB(action="sources")),
        )
        return

    await state.update_data(source_category=category)
    await state.set_state(AddSourceState.waiting_for_rss_url)
    await message.answer(
        f"⚙️ <b>Add RSS Source — Step 2/2</b>\n"
        f"Category: <b>{html.escape(category)}</b>\n\n"
        "Send the RSS feed URL (e.g. <code>https://example.com/rss.xml</code>)\n"
        "or <code>Name | https://...</code>:",
        reply_markup=cancel_kb(MenuCB(action="sources")),
        parse_mode="HTML",
    )


@router.message(AddSourceState.waiting_for_rss_url, F.text)
async def msg_source_rss_url(
    message: Message,
    state: FSMContext,
    db: SupabaseDB,
    news_fetcher: NewsFetcher,
) -> None:
    """Validate RSS feed URL, auto-detect feed title if needed, and save to Supabase."""
    raw = (message.text or "").strip()
    custom_name: str | None = None
    rss_url = raw

    if "|" in raw:
        parts = [p.strip() for p in raw.split("|", maxsplit=1)]
        if len(parts) == 2 and parts[0] and parts[1]:
            custom_name, rss_url = parts[0], parts[1]

    status_msg = await message.answer("⏳ Checking RSS feed...")
    try:
        resolved_url, detected_title, entry_count = await news_fetcher.validate_rss_feed(rss_url)
    except Exception as exc:
        await safe_edit_or_send(
            status_msg,
            f"❌ <b>Could not validate RSS feed</b>\n\n"
            f"<code>{html.escape(str(exc))}</code>\n\n"
            "Please send a valid RSS/Atom URL (or <code>Name | URL</code>):",
            reply_markup=cancel_kb(MenuCB(action="sources")),
        )
        return

    data = await state.get_data()
    category = str(data.get("source_category") or "World")
    source_name = (custom_name or detected_title)[:80]

    saved = await db.add_source(category=category, name=source_name, rss_url=resolved_url)
    await state.clear()

    discovered_note = (
        f"\n🔎 Auto-discovered feed: <code>{html.escape(resolved_url)}</code>"
        if resolved_url != rss_url
        else ""
    )
    await safe_edit_or_send(
        status_msg,
        f"✅ Saved RSS source <b>{html.escape(saved.name)}</b> under "
        f"<b>{html.escape(saved.category)}</b> ({entry_count} entries found)."
        f"{discovered_note}",
    )
    await show_sources_menu(message, db, page=0, edit=False)


@router.callback_query(SourceCB.filter(F.action == "del"))
async def cb_delete_source(
    callback: CallbackQuery,
    callback_data: SourceCB,
    db: SupabaseDB,
) -> None:
    """Delete an RSS source by UUID."""
    await db.delete_source(callback_data.value)
    if callback.message:
        await show_sources_menu(callback.message, db, page=0, edit=True)
    await callback.answer("🗑 Source deleted.")
