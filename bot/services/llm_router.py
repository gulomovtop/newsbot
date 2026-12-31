"""Resilient multi-provider LLM router with fallback across Gemini, Groq, and OpenRouter."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import Awaitable, Callable, Literal

import httpx
from google import genai
from google.genai import errors as genai_errors
from google.genai import types as genai_types
from openai import APIStatusError, APITimeoutError, AsyncOpenAI, RateLimitError

from bot.config import Settings
from bot.services.news_fetcher import Article
from bot.utils.html_formatter import (
    count_words,
    finalize_post_html,
    sanitize_telegram_html,
    strip_markdown_artifacts,
)

logger = logging.getLogger(__name__)

LanguageCode = Literal["uz", "en"]

LENGTH_SPECS: dict[str, tuple[int, int]] = {
    "short": (10, 30),
    "medium": (30, 60),
    "long": (100, 200),
}

GROQ_BASE_URL = "https://api.groq.com/openai/v1"
OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"


class LLMRouterError(RuntimeError):
    """Raised when all configured LLM providers fail to generate a post."""


class _EmptyResponseError(RuntimeError):
    """Internal error indicating a provider returned an empty completion."""


@dataclass(slots=True)
class _ProviderSpec:
    name: str
    timeout_seconds: int
    generate_fn: Callable[[str, str, float], Awaitable[str]]


def _extract_status_code(exc: BaseException) -> int | None:
    for attr in ("status_code", "code"):
        val = getattr(exc, attr, None)
        if isinstance(val, int):
            return val
    return None


def _is_fallback_trigger(exc: BaseException) -> bool:
    """Return True if an exception should trigger fallback to the next provider."""
    if isinstance(
        exc,
        (
            asyncio.TimeoutError,
            TimeoutError,
            APITimeoutError,
            httpx.TimeoutException,
            RateLimitError,
            _EmptyResponseError,
        ),
    ):
        return True

    status_code = _extract_status_code(exc)
    if status_code is not None and (status_code == 429 or 500 <= status_code < 600):
        return True

    if isinstance(exc, APIStatusError) and (
        exc.status_code == 429 or 500 <= exc.status_code < 600
    ):
        return True

    if isinstance(exc, genai_errors.APIError):
        code = _extract_status_code(exc)
        status = str(getattr(exc, "status", "") or "").upper()
        if code == 429 or (code is not None and 500 <= code < 600):
            return True
        if status in {"RESOURCE_EXHAUSTED", "INTERNAL", "UNAVAILABLE", "DEADLINE_EXCEEDED"}:
            return True

    return False


def _describe_failure(exc: BaseException) -> str:
    if isinstance(exc, (asyncio.TimeoutError, TimeoutError, APITimeoutError, httpx.TimeoutException)):
        return "request timed out"
    if isinstance(exc, _EmptyResponseError):
        return "empty response"
    code = _extract_status_code(exc)
    if code == 429 or isinstance(exc, RateLimitError):
        return "rate limit (429)"
    if code is not None and 500 <= code < 600:
        return f"server error ({code})"
    return str(exc) or type(exc).__name__


class LLMRouter:
    """Async news writer routing across Gemini -> Groq -> OpenRouter with fallback."""

    def __init__(
        self,
        *,
        gemini_api_key: str,
        gemini_model: str = "gemini-3.8-flash",
        gemini_timeout_seconds: int = 45,
        groq_api_key: str | None = None,
        groq_model: str = "qwen/qwen3.8-27b",
        groq_timeout_seconds: int = 30,
        openrouter_api_key: str | None = None,
        openrouter_model: str = "openrouter/free",
        openrouter_timeout_seconds: int = 45,
    ) -> None:
        self._gemini_client = genai.Client(api_key=gemini_api_key)
        self._gemini_model = gemini_model
        self._gemini_timeout = gemini_timeout_seconds

        self._groq_client: AsyncOpenAI | None = (
            AsyncOpenAI(
                api_key=groq_api_key.strip(),
                base_url=GROQ_BASE_URL,
                timeout=float(groq_timeout_seconds),
                max_retries=0,
            )
            if groq_api_key and groq_api_key.strip()
            else None
        )
        self._groq_model = groq_model
        self._groq_timeout = groq_timeout_seconds

        self._openrouter_client: AsyncOpenAI | None = (
            AsyncOpenAI(
                api_key=openrouter_api_key.strip(),
                base_url=OPENROUTER_BASE_URL,
                timeout=float(openrouter_timeout_seconds),
                max_retries=0,
            )
            if openrouter_api_key and openrouter_api_key.strip()
            else None
        )
        self._openrouter_model = openrouter_model
        self._openrouter_timeout = openrouter_timeout_seconds

    @classmethod
    def from_settings(cls, settings: Settings) -> LLMRouter:
        """Construct an LLMRouter from application Settings."""
        return cls(
            gemini_api_key=settings.GEMINI_API_KEY.get_secret_value(),
            gemini_model=settings.GEMINI_MODEL,
            gemini_timeout_seconds=settings.GEMINI_TIMEOUT_SECONDS,
            groq_api_key=(
                settings.GROQ_API_KEY.get_secret_value()
                if settings.GROQ_API_KEY is not None
                else None
            ),
            groq_model=settings.GROQ_MODEL,
            groq_timeout_seconds=settings.GROQ_TIMEOUT_SECONDS,
            openrouter_api_key=(
                settings.OPENROUTER_API_KEY.get_secret_value()
                if settings.OPENROUTER_API_KEY is not None
                else None
            ),
            openrouter_model=settings.OPENROUTER_MODEL,
            openrouter_timeout_seconds=settings.OPENROUTER_TIMEOUT_SECONDS,
        )

    async def close(self) -> None:
        """Release underlying async HTTP client sessions."""
        await self._gemini_client.aio.aclose()
        if self._groq_client is not None:
            await self._groq_client.close()
        if self._openrouter_client is not None:
            await self._openrouter_client.close()

    def _build_system_instruction(
        self,
        *,
        language: LanguageCode,
        min_words: int,
        max_words: int,
    ) -> str:
        if language == "uz":
            lang_rules = (
                "Write naturally in modern Uzbek (Latin script / O'zbek lotin alifbosi) "
                "using clear, engaging, journalistic Telegram channel prose."
            )
        else:
            lang_rules = (
                "Write naturally in crisp, engaging journalistic English suited for a "
                "Telegram news channel."
            )

        return (
            "You are an expert Telegram news channel editor.\n"
            f"{lang_rules}\n"
            "STRICT FORMATTING RULES:\n"
            f"1. Output length MUST be strictly between {min_words} and {max_words} words total (headline + body).\n"
            "2. Format ONLY using Telegram HTML: start with a bold headline in <b>...</b>, "
            "followed by 1-3 short, readable paragraphs separated by blank lines.\n"
            "3. Do NOT use any Markdown syntax (**, ##, *, ```, or []()).\n"
            "4. Do NOT include any URLs, source citations, or #justgulomov — those are appended automatically.\n"
            "5. Stay strictly factual to the provided article context without inventing numbers or claims.\n"
            "6. Text-only output: return only the final Telegram HTML post text."
        )

    async def _call_gemini(
        self,
        system_instruction: str,
        prompt: str,
        temperature: float,
    ) -> str:
        config = genai_types.GenerateContentConfig(
            system_instruction=system_instruction,
            temperature=temperature,
            thinking_config=genai_types.ThinkingConfig(
                thinking_level=genai_types.ThinkingLevel.LOW,
            ),
        )
        response = await self._gemini_client.aio.models.generate_content(
            model=self._gemini_model,
            contents=prompt,
            config=config,
        )
        text = (response.text or "").strip()
        if not text:
            raise _EmptyResponseError("Gemini returned an empty response.")
        return text

    async def _call_openai_compat(
        self,
        client: AsyncOpenAI,
        model: str,
        provider_name: str,
        system_instruction: str,
        prompt: str,
        temperature: float,
    ) -> str:
        response = await client.chat.completions.create(
            model=model,
            temperature=temperature,
            messages=[
                {"role": "system", "content": system_instruction},
                {"role": "user", "content": prompt},
            ],
        )
        choices = getattr(response, "choices", None) or []
        content = choices[0].message.content if choices and choices[0].message else None
        text = (content or "").strip()
        if not text:
            raise _EmptyResponseError(f"{provider_name} returned an empty response.")
        return text

    def _provider_chain(self) -> list[_ProviderSpec]:
        chain: list[_ProviderSpec] = [
            _ProviderSpec(
                name="Gemini",
                timeout_seconds=self._gemini_timeout,
                generate_fn=self._call_gemini,
            )
        ]
        if self._groq_client is not None:
            groq_client = self._groq_client
            chain.append(
                _ProviderSpec(
                    name="Groq",
                    timeout_seconds=self._groq_timeout,
                    generate_fn=lambda sys_i, prompt, temp: self._call_openai_compat(
                        groq_client, self._groq_model, "Groq", sys_i, prompt, temp
                    ),
                )
            )
        if self._openrouter_client is not None:
            openrouter_client = self._openrouter_client
            chain.append(
                _ProviderSpec(
                    name="OpenRouter",
                    timeout_seconds=self._openrouter_timeout,
                    generate_fn=lambda sys_i, prompt, temp: self._call_openai_compat(
                        openrouter_client,
                        self._openrouter_model,
                        "OpenRouter",
                        sys_i,
                        prompt,
                        temp,
                    ),
                )
            )
        return chain

    async def _generate_with_provider(
        self,
        provider: _ProviderSpec,
        *,
        system_instruction: str,
        prompt: str,
        temperature: float,
        min_words: int,
        max_words: int,
        article: Article,
        language: LanguageCode,
    ) -> str:
        raw_text = await provider.generate_fn(system_instruction, prompt, temperature)
        body_html = sanitize_telegram_html(strip_markdown_artifacts(raw_text))
        words = count_words(body_html)

        if words < min_words or words > max_words:
            logger.debug(
                "%s draft word count %d outside [%d, %d]; requesting length adjustment",
                provider.name,
                words,
                min_words,
                max_words,
            )
            fix_prompt = (
                f"Revise the following Telegram HTML draft so its visible word count is "
                f"strictly between {min_words} and {max_words} words (currently {words} words). "
                "Keep the <b>headline</b>, facts, language, and clean HTML without URLs or hashtags:\n\n"
                f"{body_html}"
            )
            try:
                retry_text = await provider.generate_fn(system_instruction, fix_prompt, 0.3)
                if retry_text.strip():
                    body_html = sanitize_telegram_html(strip_markdown_artifacts(retry_text))
            except Exception as exc:
                logger.debug(
                    "%s length-adjustment pass failed (%s); keeping initial draft",
                    provider.name,
                    _describe_failure(exc),
                )

        return finalize_post_html(
            body_html,
            source_url=article.url,
            source_name=article.source_name,
            language=language,
        )

    async def generate_post(
        self,
        *,
        article: Article,
        language: LanguageCode,
        length_key: str,
        topic: str | None = None,
        variation_seed: int = 0,
    ) -> tuple[str, str]:
        """Generate a formatted Telegram HTML post, returning ``(post_html, provider_name)``."""
        min_words, max_words = LENGTH_SPECS.get(length_key, LENGTH_SPECS["medium"])
        system_instruction = self._build_system_instruction(
            language=language,
            min_words=min_words,
            max_words=max_words,
        )

        angle_note = (
            f"\nEditorial angle #{variation_seed + 1}: craft a fresh headline and opening hook."
            if variation_seed > 0
            else ""
        )
        topic_line = f"\nTopic focus: {topic}" if topic else ""

        prompt = (
            f"Article Title: {article.title}\n"
            f"Source: {article.source_name}{topic_line}\n"
            f"Article Summary:\n{article.summary}\n"
            f"{angle_note}\n\n"
            f"Write the Telegram post now ({min_words}-{max_words} words)."
        )
        temperature = 0.75 if variation_seed > 0 else 0.45

        failures: list[str] = []
        for provider in self._provider_chain():
            try:
                post_html = await asyncio.wait_for(
                    self._generate_with_provider(
                        provider,
                        system_instruction=system_instruction,
                        prompt=prompt,
                        temperature=temperature,
                        min_words=min_words,
                        max_words=max_words,
                        article=article,
                        language=language,
                    ),
                    timeout=provider.timeout_seconds,
                )
                return post_html, provider.name
            except Exception as exc:
                reason = _describe_failure(exc)
                logger.warning(
                    "LLM provider %s failed (%s); %s",
                    provider.name,
                    reason,
                    "trying next fallback" if _is_fallback_trigger(exc) else "stopping",
                )
                failures.append(f"{provider.name}: {reason}")
                if not _is_fallback_trigger(exc):
                    raise LLMRouterError(
                        f"AI generation failed ({provider.name}: {reason})."
                    ) from exc

        summary = "; ".join(failures)
        raise LLMRouterError(
            f"All AI providers failed to generate the post ({summary}). Please try again later."
        )
