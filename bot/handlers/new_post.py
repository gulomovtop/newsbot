"""New Post FSM wizard: channel, language, topic, length, count, draft review & scheduling."""

from __future__ import annotations

import html
import logging
from dataclasses import asdict
from datetime import datetime, timezone
from typing import Any

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, LinkPreviewOptions, Message

from bot.config import Settings
from bot.handlers.menu import show_main_menu
from bot.keyboards.inline import (
    ChannelCB,
    MenuCB,
    NewPostCB,
    cancel_kb,
    draft_retry_kb,
    draft_review_kb,
    language_badge,
    new_post_channels_kb,
    new_post_count_kb,
    new_post_language_kb,
    new_post_length_kb,
    new_post_topic_kb,
    schedule_time_kb,
)
from bot.services.llm_router import LLMRouter, LLMRouterError
from bot.services.news_fetcher import Article, NewsFetcher, normalize_url
from bot.services.supabase_db import LanguageCode, SupabaseDB
from bot.states import NewPostState
from bot.utils.telegram import safe_edit_or_send
from bot.utils.time_parser import TimeParseError, format_tashkent_time, parse_tashkent_time

logger = logging.getLogger(__name__)
router = Router(name="new_post")


def _article_to_dict(article: Article) -> dict[str, Any]:
    data = asdict(article)
    if data.get("published_at") is not None:
        data["published_at"] = data["published_at"].isoformat()
    return data


def _dict_to_article(raw: dict[str, Any]) -> Article:
    pub_raw = raw.get("published_at")
    pub_dt = datetime.fromisoformat(pub_raw) if isinstance(pub_raw, str) else pub_raw
    return Article(
        url=str(raw["url"]),
        title=str(raw["title"]),
        summary=str(raw["summary"]),
        source_name=str(raw["source_name"]),
        published_at=pub_dt,
        origin=raw.get("origin", "rss"),
    )


async def _pop_next_article(
    *,
    state: FSMContext,
    news_fetcher: NewsFetcher,
    allow_same_article_fallback: bool = False,
) -> tuple[Article | None, int]:
    """Return (article, variation_seed) from pool, fetching fresh articles if needed."""
    data = await state.get_data()
    pool: list[dict[str, Any]] = list(data.get("candidate_pool") or [])
    used_urls: list[str] = list(data.get("session_used_urls") or [])
    used_norm = {normalize_url(u) for u in used_urls if normalize_url(u)}

    def _take_from_pool() -> Article | None:
        while pool:
            candidate = pool.pop(0)
            norm = normalize_url(str(candidate.get("url", "")))
            if norm and norm not in used_norm:
                used_urls.append(str(candidate["url"]))
                used_norm.add(norm)
                return _dict_to_article(candidate)
        return None

    chosen = _take_from_pool()
    if chosen is None:
        topic = str(data.get("topic") or "World")
        is_custom = bool(data.get("is_custom_topic", False))
        remaining = max(1, int(data.get("count", 1)) - int(data.get("current_index", 1)) + 1)

        fetched = await news_fetcher.fetch_candidates(
            topic=topic,
            is_custom_topic=is_custom,
            excluded_urls=set(used_urls),
            min_needed=remaining,
        )
        pool.extend(_article_to_dict(a) for a in fetched)
        chosen = _take_from_pool()

    if chosen is not None:
        await state.update_data(
            candidate_pool=pool,
            session_used_urls=used_urls,
            variation_seed=0,
        )
        return chosen, 0

    if allow_same_article_fallback and data.get("current_article"):
        next_seed = int(data.get("variation_seed", 0)) + 1
        await state.update_data(candidate_pool=pool, variation_seed=next_seed)
        return _dict_to_article(data["current_article"]), next_seed

    await state.update_data(candidate_pool=pool)
    return None, 0


async def _generate_and_show_draft(
    *,
    message: Message,
    state: FSMContext,
    db: SupabaseDB,
    news_fetcher: NewsFetcher,
    llm_router: LLMRouter,
    allow_same_article_fallback: bool = False,
    edit_message: bool = True,
) -> None:
    """Fetch an unused article, generate HTML draft via LLMRouter, and show preview."""
    data = await state.get_data()
    idx = int(data.get("current_index", 1))
    total = int(data.get("count", 1))
    channel_title = str(data.get("channel_title") or "Channel")
    language: LanguageCode = "en" if data.get("language") == "en" else "uz"
    length_key = str(data.get("length_key") or "medium")
    topic = str(data.get("topic") or "World")
    is_custom = bool(data.get("is_custom_topic", False))

    status_msg = (
        await safe_edit_or_send(
            message,
            f"⏳ Generating post {idx}/{total}...",
        )
        if edit_message
        else await message.answer(
            f"⏳ Generating post {idx}/{total}...",
            parse_mode="HTML",
        )
    )

    try:
        article, variation_seed = await _pop_next_article(
            state=state,
            news_fetcher=news_fetcher,
            allow_same_article_fallback=allow_same_article_fallback,
        )
    except Exception as exc:
        logger.exception("Failed to fetch news candidates")
        await safe_edit_or_send(
            status_msg,
            f"❌ <b>News fetch failed:</b> <code>{html.escape(str(exc))}</code>",
            reply_markup=cancel_kb(NewPostCB(action="cancel")),
        )
        return

    if article is None:
        await state.clear()
        await safe_edit_or_send(
            status_msg,
            "⚠️ No more fresh unused articles were found for this topic.\n"
            "Try another topic or add more RSS sources.",
        )
        await show_main_menu(status_msg, db, edit=False)
        return

    try:
        draft_html, provider_name = await llm_router.generate_post(
            article=article,
            language=language,
            length_key=length_key,
            topic=topic if is_custom else None,
            variation_seed=variation_seed,
        )
    except Exception as exc:
        if isinstance(exc, LLMRouterError):
            logger.warning("All LLM providers failed for url=%s: %s", article.url, exc)
        else:
            logger.exception("Unexpected generation failure for url=%s", article.url)
        await state.update_data(
            current_article=_article_to_dict(article),
            current_draft_html="",
        )
        await state.set_state(NewPostState.reviewing_draft)
        await safe_edit_or_send(
            status_msg,
            f"❌ <b>AI generation failed:</b>\n"
            f"<code>{html.escape(str(exc))}</code>\n\n"
            "Tap <b>🔄 Regenerate</b> to retry or <b>❌ Cancel</b> to skip.",
            reply_markup=draft_retry_kb(),
        )
        return

    await state.update_data(
        current_article=_article_to_dict(article),
        current_draft_html=draft_html,
    )
    await state.set_state(NewPostState.reviewing_draft)

    angle_badge = f" • Angle #{variation_seed + 1}" if variation_seed > 0 else ""
    preview_header = (
        f"📝 <b>Draft {idx}/{total}</b> • 📢 <b>{html.escape(channel_title)}</b> "
        f"• {language_badge(language)}{angle_badge}\n"
        f"────────────────────\n\n"
    )
    preview_footer = f"\n\n<i>⚙️ Generated by: {html.escape(provider_name)}</i>"
    await safe_edit_or_send(
        status_msg,
        f"{preview_header}{draft_html}{preview_footer}",
        reply_markup=draft_review_kb(),
    )


async def _advance_or_finish(
    *,
    message: Message,
    state: FSMContext,
    db: SupabaseDB,
    news_fetcher: NewsFetcher,
    llm_router: LLMRouter,
    edit_message: bool,
) -> None:
    """Move to the next post in the batch, or finish and return to Main Menu."""
    data = await state.get_data()
    idx = int(data.get("current_index", 1))
    total = int(data.get("count", 1))

    if idx < total:
        await state.update_data(
            current_index=idx + 1,
            current_article=None,
            current_draft_html="",
            variation_seed=0,
        )
        await _generate_and_show_draft(
            message=message,
            state=state,
            db=db,
            news_fetcher=news_fetcher,
            llm_router=llm_router,
            edit_message=edit_message,
        )
        return

    await state.clear()
    done_text = f"🎉 Finished processing all <b>{total}</b> post(s)!"
    if edit_message:
        await safe_edit_or_send(message, done_text)
        await show_main_menu(message, db, edit=False)
    else:
        await message.answer(done_text, parse_mode="HTML")
        await show_main_menu(message, db, edit=False)


# ── Wizard Steps 1..5 ────────────────────────────────────────────────────────

@router.callback_query(MenuCB.filter(F.action == "new"))
async def cb_start_new_post(
    callback: CallbackQuery,
    state: FSMContext,
    db: SupabaseDB,
) -> None:
    """Step 1: Select target channel."""
    await state.clear()
    channels = await db.list_channels()
    if not channels:
        if callback.message:
            await safe_edit_or_send(
                callback.message,
                "📝 <b>New Post — Step 1/5</b>\n\n"
                "No saved channels found yet. Please add a channel first.",
                reply_markup=new_post_channels_kb([]),
            )
        await callback.answer()
        return

    await state.set_state(NewPostState.selecting_channel)
    if callback.message:
        await safe_edit_or_send(
            callback.message,
            "📝 <b>New Post — Step 1/5</b>\n\nSelect a target Telegram channel:",
            reply_markup=new_post_channels_kb(channels),
        )
    await callback.answer()


@router.callback_query(
    NewPostState.selecting_channel,
    ChannelCB.filter(F.action == "sel"),
)
async def cb_select_channel(
    callback: CallbackQuery,
    callback_data: ChannelCB,
    state: FSMContext,
    db: SupabaseDB,
) -> None:
    """Step 2: Confirm or switch language."""
    channel = await db.get_channel(callback_data.channel_id)
    if not channel:
        await callback.answer("Channel not found. Please pick another.", show_alert=True)
        return

    default_lang = await db.get_default_language()
    await state.update_data(
        channel_id=channel.id,
        channel_title=channel.title,
        channel_username=channel.username,
    )
    await state.set_state(NewPostState.confirming_language)

    if callback.message:
        await safe_edit_or_send(
            callback.message,
            f"📝 <b>New Post — Step 2/5</b>\n"
            f"Channel: <b>{html.escape(channel.title)}</b>\n\n"
            f"Current default language is <b>{language_badge(default_lang)}</b>.\n"
            "Continue or switch language for this session:",
            reply_markup=new_post_language_kb(default_lang),
        )
    await callback.answer()


@router.callback_query(
    NewPostState.confirming_language,
    NewPostCB.filter(F.action.in_({"lang_ok", "lang_sw"})),
)
async def cb_confirm_language(
    callback: CallbackQuery,
    callback_data: NewPostCB,
    state: FSMContext,
) -> None:
    """Step 3: Select preset topic or custom topic."""
    lang: LanguageCode = "en" if callback_data.value == "en" else "uz"
    await state.update_data(language=lang)
    await state.set_state(NewPostState.selecting_topic)

    if callback.message:
        await safe_edit_or_send(
            callback.message,
            f"📝 <b>New Post — Step 3/5</b>\n"
            f"Language: <b>{language_badge(lang)}</b>\n\n"
            "Select a news category or enter a custom topic:",
            reply_markup=new_post_topic_kb(),
        )
    await callback.answer()


@router.callback_query(
    NewPostState.selecting_topic,
    NewPostCB.filter(F.action == "topic"),
)
async def cb_select_preset_topic(
    callback: CallbackQuery,
    callback_data: NewPostCB,
    state: FSMContext,
) -> None:
    """Step 4: Select post length after choosing preset topic."""
    await state.update_data(topic=callback_data.value, is_custom_topic=False)
    await state.set_state(NewPostState.selecting_length)
    if callback.message:
        await safe_edit_or_send(
            callback.message,
            f"📝 <b>New Post — Step 4/5</b>\n"
            f"Topic: <b>{html.escape(callback_data.value)}</b>\n\n"
            "Choose post length:",
            reply_markup=new_post_length_kb(),
        )
    await callback.answer()


@router.callback_query(
    NewPostState.selecting_topic,
    NewPostCB.filter(F.action == "custom_topic"),
)
async def cb_prompt_custom_topic(
    callback: CallbackQuery,
    state: FSMContext,
) -> None:
    """Ask admin to type a custom topic/search query."""
    await state.set_state(NewPostState.entering_custom_topic)
    if callback.message:
        await safe_edit_or_send(
            callback.message,
            "✍️ <b>Custom Topic</b>\n\n"
            "Send a topic description or news search prompt "
            "(e.g. <i>OpenAI latest model releases</i> or <i>Central Asia renewable energy</i>):",
            reply_markup=cancel_kb(NewPostCB(action="cancel")),
        )
    await callback.answer()


@router.message(NewPostState.entering_custom_topic, F.text)
async def msg_custom_topic(
    message: Message,
    state: FSMContext,
) -> None:
    """Save custom topic and advance to Step 4 (length)."""
    topic = " ".join((message.text or "").split())[:250]
    if not topic:
        await message.answer(
            "⚠️ Topic cannot be empty. Please type a topic:",
            reply_markup=cancel_kb(NewPostCB(action="cancel")),
        )
        return

    await state.update_data(topic=topic, is_custom_topic=True)
    await state.set_state(NewPostState.selecting_length)
    await message.answer(
        f"📝 <b>New Post — Step 4/5</b>\n"
        f"Custom topic: <b>{html.escape(topic)}</b>\n\n"
        "Choose post length:",
        reply_markup=new_post_length_kb(),
        parse_mode="HTML",
    )


@router.callback_query(
    NewPostState.selecting_length,
    NewPostCB.filter(F.action == "len"),
)
async def cb_select_length(
    callback: CallbackQuery,
    callback_data: NewPostCB,
    state: FSMContext,
) -> None:
    """Step 5: Select post count (1–5)."""
    await state.update_data(length_key=callback_data.value)
    await state.set_state(NewPostState.selecting_count)
    if callback.message:
        await safe_edit_or_send(
            callback.message,
            "📝 <b>New Post — Step 5/5</b>\n\nHow many posts would you like to generate?",
            reply_markup=new_post_count_kb(),
        )
    await callback.answer()


@router.callback_query(
    NewPostState.selecting_count,
    NewPostCB.filter(F.action == "cnt"),
)
async def cb_select_count_and_start_loop(
    callback: CallbackQuery,
    callback_data: NewPostCB,
    state: FSMContext,
    db: SupabaseDB,
    news_fetcher: NewsFetcher,
    llm_router: LLMRouter,
) -> None:
    """Initialize batch loop and generate Post #1."""
    count = max(1, min(5, int(callback_data.value)))
    await state.update_data(
        count=count,
        current_index=1,
        session_used_urls=[],
        candidate_pool=[],
        current_article=None,
        current_draft_html="",
        variation_seed=0,
    )
    await callback.answer()
    if callback.message:
        await _generate_and_show_draft(
            message=callback.message,
            state=state,
            db=db,
            news_fetcher=news_fetcher,
            llm_router=llm_router,
            edit_message=True,
        )


# ── Step 6: Review & Schedule Loop ───────────────────────────────────────────

@router.callback_query(
    NewPostState.reviewing_draft,
    NewPostCB.filter(F.action == "regen"),
)
async def cb_regenerate_draft(
    callback: CallbackQuery,
    state: FSMContext,
    db: SupabaseDB,
    news_fetcher: NewsFetcher,
    llm_router: LLMRouter,
) -> None:
    """Pick the next unused article (or fresh angle) and regenerate draft."""
    await callback.answer("🔄 Generating another draft...")
    if callback.message:
        await _generate_and_show_draft(
            message=callback.message,
            state=state,
            db=db,
            news_fetcher=news_fetcher,
            llm_router=llm_router,
            allow_same_article_fallback=True,
            edit_message=True,
        )


@router.callback_query(
    NewPostState.reviewing_draft,
    NewPostCB.filter(F.action == "approve"),
)
async def cb_approve_draft(
    callback: CallbackQuery,
    state: FSMContext,
) -> None:
    """Prompt admin for Tashkent schedule time or Post Now."""
    data = await state.get_data()
    if not data.get("current_draft_html"):
        await callback.answer("No draft available to approve.", show_alert=True)
        return

    idx = int(data.get("current_index", 1))
    await state.set_state(NewPostState.entering_schedule_time)
    if callback.message:
        await safe_edit_or_send(
            callback.message,
            f"🕒 <b>When should I post #{idx}?</b>\n\n"
            "Send time in <b>Tashkent timezone</b> "
            "(e.g. <code>18:30</code> for today or <code>02.01 09:00</code>),\n"
            "or tap <b>🚀 Post Now</b> to publish immediately.",
            reply_markup=schedule_time_kb(),
        )
    await callback.answer()


@router.callback_query(
    NewPostState.entering_schedule_time,
    NewPostCB.filter(F.action == "now"),
)
async def cb_post_now_from_wizard(
    callback: CallbackQuery,
    state: FSMContext,
    bot: Bot,
    db: SupabaseDB,
    news_fetcher: NewsFetcher,
    llm_router: LLMRouter,
) -> None:
    """Publish approved post immediately, log to Supabase, and continue batch."""
    data = await state.get_data()
    idx = int(data.get("current_index", 1))
    channel_id = int(data["channel_id"])
    draft_html = str(data["current_draft_html"])
    article = data.get("current_article") or {}
    source_url = str(article.get("url") or "")
    source_title = str(article.get("title") or source_url)
    language: LanguageCode = "en" if data.get("language") == "en" else "uz"

    now_utc = datetime.now(timezone.utc)
    try:
        await bot.send_message(
            chat_id=channel_id,
            text=draft_html,
            parse_mode="HTML",
            link_preview_options=LinkPreviewOptions(is_disabled=True),
        )
        status = "sent"
        toast = f"🚀 Post #{idx} published!"
        notice = f"🚀 <b>Post #{idx}</b> published to channel!"
    except TelegramAPIError as exc:
        logger.error("Failed immediate send for channel %s: %s", channel_id, exc)
        status = "failed"
        toast = f"❌ Publish failed: {exc}"
        notice = f"❌ <b>Post #{idx} failed to publish:</b> <code>{html.escape(str(exc))}</code>"

    await db.create_scheduled_post(
        channel_id=channel_id,
        content=draft_html,
        source_url=source_url,
        language=language,
        scheduled_at=now_utc,
        status=status,  # type: ignore[arg-type]
    )
    if status == "sent" and source_url:
        await db.mark_url_posted(source_url, source_title)

    await callback.answer(toast, show_alert=(status == "failed"))
    if callback.message:
        await safe_edit_or_send(callback.message, notice)
        await _advance_or_finish(
            message=callback.message,
            state=state,
            db=db,
            news_fetcher=news_fetcher,
            llm_router=llm_router,
            edit_message=False,
        )


@router.message(NewPostState.entering_schedule_time, F.text)
async def msg_schedule_time_input(
    message: Message,
    state: FSMContext,
    db: SupabaseDB,
    settings: Settings,
    news_fetcher: NewsFetcher,
    llm_router: LLMRouter,
) -> None:
    """Parse Tashkent schedule time, save scheduled_posts + posted_urls, and advance."""
    try:
        scheduled_utc = parse_tashkent_time(message.text or "", tz=settings.tz)
    except TimeParseError as exc:
        await message.answer(
            str(exc),
            reply_markup=schedule_time_kb(),
            parse_mode="HTML",
        )
        return

    data = await state.get_data()
    idx = int(data.get("current_index", 1))
    channel_id = int(data["channel_id"])
    draft_html = str(data["current_draft_html"])
    article = data.get("current_article") or {}
    source_url = str(article.get("url") or "")
    source_title = str(article.get("title") or source_url)
    language: LanguageCode = "en" if data.get("language") == "en" else "uz"

    await db.create_scheduled_post(
        channel_id=channel_id,
        content=draft_html,
        source_url=source_url,
        language=language,
        scheduled_at=scheduled_utc,
        status="pending",
    )
    if source_url:
        await db.mark_url_posted(source_url, source_title)

    local_str = format_tashkent_time(scheduled_utc, tz=settings.tz)
    await message.answer(
        f"✅ <b>Post #{idx}</b> scheduled for <b>{html.escape(local_str)}</b> (Tashkent).",
        parse_mode="HTML",
    )
    await _advance_or_finish(
        message=message,
        state=state,
        db=db,
        news_fetcher=news_fetcher,
        llm_router=llm_router,
        edit_message=False,
    )


@router.callback_query(
    StateFilter(
        NewPostState.reviewing_draft,
        NewPostState.entering_schedule_time,
    ),
    NewPostCB.filter(F.action == "skip"),
)
async def cb_skip_current_post(
    callback: CallbackQuery,
    state: FSMContext,
    db: SupabaseDB,
    news_fetcher: NewsFetcher,
    llm_router: LLMRouter,
) -> None:
    """Cancel/skip the current post in the loop and move on."""
    data = await state.get_data()
    idx = int(data.get("current_index", 1))
    await callback.answer(f"Post #{idx} skipped.")
    if callback.message:
        await safe_edit_or_send(callback.message, f"⏭ <b>Post #{idx}</b> skipped.")
        await _advance_or_finish(
            message=callback.message,
            state=state,
            db=db,
            news_fetcher=news_fetcher,
            llm_router=llm_router,
            edit_message=False,
        )


@router.callback_query(NewPostCB.filter(F.action == "cancel"))
async def cb_cancel_new_post_wizard(
    callback: CallbackQuery,
    state: FSMContext,
    db: SupabaseDB,
) -> None:
    """Abort the New Post wizard before the draft loop starts."""
    await state.clear()
    if callback.message:
        await show_main_menu(callback.message, db, edit=True)
    await callback.answer("Cancelled.")
