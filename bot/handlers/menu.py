"""Main menu and language toggle handlers."""

from __future__ import annotations

from aiogram import F, Router
from aiogram.filters import CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from bot.keyboards.inline import MenuCB, language_badge, main_menu_kb
from bot.services.supabase_db import SupabaseDB
from bot.utils.telegram import safe_edit_or_send

router = Router(name="menu")


def _main_menu_text(language: str) -> str:
    return (
        "🤖 <b>AI News &amp; Channel Scheduler</b>\n\n"
        f"🌐 Default language: <b>{language_badge(language)}</b>\n"
        "Select an action below:"
    )


async def show_main_menu(
    message: Message,
    db: SupabaseDB,
    *,
    edit: bool = False,
) -> None:
    """Render the admin Main Menu either by editing or sending a message."""
    language = await db.get_default_language()
    text = _main_menu_text(language)
    markup = main_menu_kb(language)
    if edit:
        await safe_edit_or_send(message, text, reply_markup=markup)
    else:
        await message.answer(text, reply_markup=markup, parse_mode="HTML")


@router.message(CommandStart())
async def cmd_start(
    message: Message,
    state: FSMContext,
    db: SupabaseDB,
) -> None:
    """Handle /start: reset any active FSM session and display Main Menu."""
    await state.clear()
    await show_main_menu(message, db, edit=False)


@router.callback_query(MenuCB.filter(F.action == "home"))
async def cb_main_menu(
    callback: CallbackQuery,
    state: FSMContext,
    db: SupabaseDB,
) -> None:
    """Return to Main Menu and clear any active wizard state."""
    await state.clear()
    if callback.message:
        await show_main_menu(callback.message, db, edit=True)
    await callback.answer()


@router.callback_query(MenuCB.filter(F.action == "lang"))
async def cb_toggle_language(
    callback: CallbackQuery,
    db: SupabaseDB,
) -> None:
    """Toggle default output language between Uzbek and English in Supabase."""
    new_lang = await db.toggle_default_language()
    if callback.message:
        await safe_edit_or_send(
            callback.message,
            _main_menu_text(new_lang),
            reply_markup=main_menu_kb(new_lang),
        )
    await callback.answer(f"Default language set to {language_badge(new_lang)}")
