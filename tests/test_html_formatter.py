"""Tests for Telegram HTML sanitization and post formatting."""

from __future__ import annotations

from bot.utils.html_formatter import (
    count_words,
    finalize_post_html,
    sanitize_telegram_html,
    strip_markdown_artifacts,
)


def test_strip_markdown_artifacts() -> None:
    raw = "```html\n## Breaking News\n\n**Major update** happened today.\n```"
    cleaned = strip_markdown_artifacts(raw)
    assert "```" not in cleaned
    assert "<b>Breaking News</b>" in cleaned
    assert "<b>Major update</b>" in cleaned


def test_sanitize_telegram_html_balances_tags_and_escapes_special_chars() -> None:
    raw = "<b>Headline & News<br><p>Value < 10 & > 2</p><a href='javascript:alert(1)'>bad</a>"
    sanitized = sanitize_telegram_html(raw)
    assert "<b>Headline &amp; News\nValue &lt; 10 &amp; &gt; 2\nbad</b>" == sanitized


def test_finalize_post_html_uz_and_en() -> None:
    body = "<b>Yangi sun'iy intellekt modeli</b>\n\nKompaniya yangi avlod tizimini taqdim etdi.\n#justgulomov"
    final_uz = finalize_post_html(
        body,
        source_url="https://example.com/news?a=1&b=2",
        source_name="TechCrunch",
        language="uz",
    )
    assert final_uz.endswith("#justgulomov")
    assert final_uz.count("#justgulomov") == 1
    assert 'href="https://example.com/news?a=1&amp;b=2"' in final_uz
    assert "Manba: TechCrunch" in final_uz

    final_en = finalize_post_html(
        "<b>AI Update</b>\n\nNew release announced.",
        source_url="https://example.com/post",
        source_name="Reuters",
        language="en",
    )
    assert "Source: Reuters" in final_en
    assert final_en.endswith("#justgulomov")


def test_count_words_ignores_html_tags() -> None:
    assert count_words("<b>Hello world</b>\n\nThis is <i>four</i> words.") == 6
