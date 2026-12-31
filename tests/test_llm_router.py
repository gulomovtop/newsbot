"""Tests for multi-provider LLMRouter fallback chain and new_post UX flow."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from google.genai import errors as genai_errors
from google.genai import types as genai_types
from openai import APIStatusError, RateLimitError

from bot.config import Settings
from bot.handlers.new_post import _generate_and_show_draft, cb_select_count_and_start_loop
from bot.services.llm_router import (
    GROQ_BASE_URL,
    OPENROUTER_BASE_URL,
    LLMRouter,
    LLMRouterError,
)
from bot.services.news_fetcher import Article


def _sample_article() -> Article:
    return Article(
        url="https://example.com/ai-news",
        title="New Open Model Released",
        summary="Researchers released an efficient open-weights model with strong benchmarks.",
        source_name="Example News",
    )


def _valid_post_body() -> str:
    return (
        "<b>New Open Model Released</b>\n\n"
        "Researchers unveiled a compact open-weights language model today, "
        "delivering fast inference and strong reasoning accuracy across standard developer benchmarks."
    )


def test_settings_optional_groq_and_openrouter_empty_strings_normalized() -> None:
    settings = Settings(
        BOT_TOKEN="123:token",
        ADMIN_ID=1,
        GEMINI_API_KEY="gem-key",
        GROQ_API_KEY="",
        OPENROUTER_API_KEY="   ",
        TAVILY_API_KEY="tav-key",
        SUPABASE_URL="https://example.supabase.co",
        SUPABASE_KEY="supa-key",
    )
    assert settings.GROQ_API_KEY is None
    assert settings.OPENROUTER_API_KEY is None
    assert settings.GEMINI_TIMEOUT_SECONDS == 45
    assert settings.GROQ_MODEL == "qwen/qwen3.8-27b"
    assert settings.GROQ_TIMEOUT_SECONDS == 30
    assert settings.OPENROUTER_MODEL == "openrouter/free"
    assert settings.OPENROUTER_TIMEOUT_SECONDS == 45

    router = LLMRouter.from_settings(settings)
    assert [p.name for p in router._provider_chain()] == ["Gemini"]


def test_router_provider_urls_and_order() -> None:
    router = LLMRouter(
        gemini_api_key="gem",
        groq_api_key="groq",
        openrouter_api_key="or",
    )
    assert [p.name for p in router._provider_chain()] == ["Gemini", "Groq", "OpenRouter"]
    assert str(router._groq_client.base_url).rstrip("/") == GROQ_BASE_URL
    assert str(router._openrouter_client.base_url).rstrip("/") == OPENROUTER_BASE_URL


@pytest.mark.asyncio
async def test_router_primary_gemini_success_uses_low_thinking() -> None:
    router = LLMRouter(gemini_api_key="gem", groq_api_key="groq")
    mock_generate = AsyncMock(return_value=SimpleNamespace(text=_valid_post_body()))
    router._gemini_client = SimpleNamespace(
        aio=SimpleNamespace(
            models=SimpleNamespace(generate_content=mock_generate),
            aclose=AsyncMock(),
        )
    )

    try:
        post_html, provider = await router.generate_post(
            article=_sample_article(),
            language="en",
            length_key="short",
        )
        assert provider == "Gemini"
        assert "New Open Model Released" in post_html
        assert post_html.endswith("#justgulomov")

        cfg = mock_generate.await_args.kwargs["config"]
        assert cfg.thinking_config.thinking_level == genai_types.ThinkingLevel.LOW
    finally:
        await router.close()


@pytest.mark.asyncio
async def test_router_falls_back_to_groq_on_gemini_timeout() -> None:
    router = LLMRouter(
        gemini_api_key="gem",
        gemini_timeout_seconds=1,
        groq_api_key="groq",
        groq_timeout_seconds=30,
    )

    async def slow_gemini(*args, **kwargs):
        await asyncio.sleep(5)
        return SimpleNamespace(text=_valid_post_body())

    router._gemini_client = SimpleNamespace(
        aio=SimpleNamespace(
            models=SimpleNamespace(generate_content=slow_gemini),
            aclose=AsyncMock(),
        )
    )
    router._groq_client = SimpleNamespace(
        chat=SimpleNamespace(
            completions=SimpleNamespace(
                create=AsyncMock(
                    return_value=SimpleNamespace(
                        choices=[SimpleNamespace(message=SimpleNamespace(content=_valid_post_body()))]
                    )
                )
            )
        ),
        close=AsyncMock(),
    )

    try:
        post_html, provider = await router.generate_post(
            article=_sample_article(),
            language="en",
            length_key="short",
        )
        assert provider == "Groq"
        assert "#justgulomov" in post_html
    finally:
        await router.close()


@pytest.mark.asyncio
async def test_router_falls_back_through_groq_to_openrouter_on_429_and_5xx() -> None:
    router = LLMRouter(
        gemini_api_key="gem",
        groq_api_key="groq",
        openrouter_api_key="or",
    )

    # Gemini raises 429 APIError
    gemini_429 = genai_errors.APIError(
        429,
        {"error": {"message": "Quota exceeded", "status": "RESOURCE_EXHAUSTED"}},
    )
    router._gemini_client = SimpleNamespace(
        aio=SimpleNamespace(
            models=SimpleNamespace(generate_content=AsyncMock(side_effect=gemini_429)),
            aclose=AsyncMock(),
        )
    )

    # Groq raises 503 Server Error
    req = httpx.Request("POST", f"{GROQ_BASE_URL}/chat/completions")
    resp_503 = httpx.Response(503, request=req)
    groq_503 = APIStatusError("Service unavailable", response=resp_503, body=None)
    router._groq_client = SimpleNamespace(
        chat=SimpleNamespace(
            completions=SimpleNamespace(create=AsyncMock(side_effect=groq_503))
        ),
        close=AsyncMock(),
    )

    # OpenRouter succeeds
    router._openrouter_client = SimpleNamespace(
        chat=SimpleNamespace(
            completions=SimpleNamespace(
                create=AsyncMock(
                    return_value=SimpleNamespace(
                        choices=[SimpleNamespace(message=SimpleNamespace(content=_valid_post_body()))]
                    )
                )
            )
        ),
        close=AsyncMock(),
    )

    try:
        post_html, provider = await router.generate_post(
            article=_sample_article(),
            language="en",
            length_key="short",
        )
        assert provider == "OpenRouter"
        assert post_html.endswith("#justgulomov")
    finally:
        await router.close()


@pytest.mark.asyncio
async def test_router_skips_unconfigured_groq_and_falls_back_on_empty_response() -> None:
    router = LLMRouter(
        gemini_api_key="gem",
        groq_api_key=None,
        openrouter_api_key="or",
    )
    router._gemini_client = SimpleNamespace(
        aio=SimpleNamespace(
            models=SimpleNamespace(
                generate_content=AsyncMock(return_value=SimpleNamespace(text="   "))
            ),
            aclose=AsyncMock(),
        )
    )
    router._openrouter_client = SimpleNamespace(
        chat=SimpleNamespace(
            completions=SimpleNamespace(
                create=AsyncMock(
                    return_value=SimpleNamespace(
                        choices=[SimpleNamespace(message=SimpleNamespace(content=_valid_post_body()))]
                    )
                )
            )
        ),
        close=AsyncMock(),
    )

    try:
        _, provider = await router.generate_post(
            article=_sample_article(),
            language="en",
            length_key="short",
        )
        assert provider == "OpenRouter"
    finally:
        await router.close()


@pytest.mark.asyncio
async def test_router_raises_clean_error_when_all_providers_fail() -> None:
    router = LLMRouter(
        gemini_api_key="gem",
        groq_api_key="groq",
        openrouter_api_key=None,
    )
    req = httpx.Request("POST", f"{GROQ_BASE_URL}/chat/completions")
    groq_429 = RateLimitError(
        "Rate limit",
        response=httpx.Response(429, request=req),
        body=None,
    )
    router._gemini_client = SimpleNamespace(
        aio=SimpleNamespace(
            models=SimpleNamespace(
                generate_content=AsyncMock(return_value=SimpleNamespace(text=""))
            ),
            aclose=AsyncMock(),
        )
    )
    router._groq_client = SimpleNamespace(
        chat=SimpleNamespace(
            completions=SimpleNamespace(create=AsyncMock(side_effect=groq_429))
        ),
        close=AsyncMock(),
    )

    try:
        with pytest.raises(LLMRouterError, match="All AI providers failed"):
            await router.generate_post(
                article=_sample_article(),
                language="en",
                length_key="short",
            )
    finally:
        await router.close()


@pytest.mark.asyncio
async def test_new_post_callback_answers_immediately_and_hides_footer_from_saved_draft() -> None:
    events: list[str] = []

    class FakeState:
        def __init__(self) -> None:
            self.data = {
                "count": 1,
                "current_index": 1,
                "channel_title": "TestChannel",
                "language": "en",
                "length_key": "short",
                "topic": "Tech",
                "is_custom_topic": False,
                "session_used_urls": [],
                "candidate_pool": [],
            }

        async def get_data(self):
            return dict(self.data)

        async def update_data(self, **kwargs):
            self.data.update(kwargs)

        async def set_state(self, _state):
            return None

    class FakeMessage:
        def __init__(self) -> None:
            self.edits: list[str] = []

        async def edit_text(self, text: str, **_kwargs):
            if "Generating post" in text:
                events.append("status_shown")
            self.edits.append(text)
            return self

        async def answer(self, text: str, **_kwargs):
            if "Generating post" in text:
                events.append("status_shown")
            self.edits.append(text)
            return self

    msg = FakeMessage()

    async def fake_answer(*_args, **_kwargs):
        events.append("callback_answered")

    callback = SimpleNamespace(answer=fake_answer, message=msg)
    callback_data = SimpleNamespace(value="1")
    state = FakeState()

    news_fetcher = AsyncMock()
    news_fetcher.fetch_candidates.return_value = [_sample_article()]

    async def fake_generate_post(**_kwargs):
        events.append("llm_called")
        return "<b>Clean Post</b>\n\nBody.\n\n#justgulomov", "Groq"

    llm_router = AsyncMock()
    llm_router.generate_post.side_effect = fake_generate_post

    await cb_select_count_and_start_loop(
        callback=callback,  # type: ignore[arg-type]
        callback_data=callback_data,  # type: ignore[arg-type]
        state=state,  # type: ignore[arg-type]
        db=AsyncMock(),
        news_fetcher=news_fetcher,
        llm_router=llm_router,
    )

    assert events == ["callback_answered", "status_shown", "llm_called"]
    assert "⚙️ Generated by: Groq" in msg.edits[-1]
    assert "Generated by" not in state.data["current_draft_html"]
    assert state.data["current_draft_html"] == "<b>Clean Post</b>\n\nBody.\n\n#justgulomov"


@pytest.mark.asyncio
async def test_new_post_failure_hides_approve_and_shows_retry_buttons() -> None:
    class FakeState:
        def __init__(self) -> None:
            self.data = {
                "count": 1,
                "current_index": 1,
                "channel_title": "TestChannel",
                "language": "en",
                "length_key": "short",
                "topic": "Tech",
                "is_custom_topic": False,
                "session_used_urls": [],
                "candidate_pool": [],
            }

        async def get_data(self):
            return dict(self.data)

        async def update_data(self, **kwargs):
            self.data.update(kwargs)

        async def set_state(self, _state):
            return None

    captured_markups = []

    class FakeMessage:
        async def edit_text(self, text: str, reply_markup=None, **_kwargs):
            captured_markups.append(reply_markup)
            return self

        async def answer(self, text: str, reply_markup=None, **_kwargs):
            captured_markups.append(reply_markup)
            return self

    state = FakeState()
    news_fetcher = AsyncMock()
    news_fetcher.fetch_candidates.return_value = [_sample_article()]

    llm_router = AsyncMock()
    llm_router.generate_post.side_effect = LLMRouterError("All AI providers failed")

    await _generate_and_show_draft(
        message=FakeMessage(),  # type: ignore[arg-type]
        state=state,  # type: ignore[arg-type]
        db=AsyncMock(),
        news_fetcher=news_fetcher,
        llm_router=llm_router,
        edit_message=True,
    )

    final_kb = captured_markups[-1]
    button_texts = [btn.text for row in final_kb.inline_keyboard for btn in row]
    assert button_texts == ["🔄 Regenerate", "❌ Cancel"]
    assert state.data["current_draft_html"] == ""
