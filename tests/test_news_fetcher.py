"""Tests for NewsFetcher RSS/Tavily orchestration and URL deduplication."""

from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import AsyncMock

import httpx
import pytest

from bot.services.news_fetcher import Article, NewsFetcher, normalize_url
from bot.services.supabase_db import NewsSource

_SAMPLE_RSS = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0">
  <channel>
    <title>Example Tech Feed</title>
    <link>https://example.com</link>
    <item>
      <title>First Story</title>
      <link>https://example.com/first</link>
      <description>Summary</description>
    </item>
  </channel>
</rss>
"""


def test_normalize_url_strips_tracking_params() -> None:
    u1 = "https://Example.com/news/ai-launch/?utm_source=rss&utm_medium=feed&fbclid=123"
    u2 = "https://example.com/news/ai-launch"
    assert normalize_url(u1) == normalize_url(u2)
    assert normalize_url("https://example.com/item?id=42&utm_campaign=x") == "https://example.com/item?id=42"


@pytest.mark.asyncio
async def test_fetch_candidates_rss_first_then_tavily_dedup() -> None:
    db = AsyncMock()
    db.get_posted_urls_set.return_value = {"https://rss.example.com/already-posted?utm_source=rss"}
    db.list_sources.return_value = [
        NewsSource(id="1", category="Tech", name="ExampleRSS", rss_url="https://rss.example.com/feed.xml")
    ]

    fetcher = NewsFetcher(tavily_api_key="test-key", db=db)
    try:
        fetcher.fetch_rss_source = AsyncMock(  # type: ignore[method-assign]
            return_value=[
                Article(
                    url="https://rss.example.com/already-posted",
                    title="Old Posted Story",
                    summary="Already posted",
                    source_name="ExampleRSS",
                    published_at=datetime(2026, 12, 31, 5, 0, tzinfo=timezone.utc),
                    origin="rss",
                ),
                Article(
                    url="https://rss.example.com/fresh-rss",
                    title="Fresh RSS Story",
                    summary="Fresh RSS content",
                    source_name="ExampleRSS",
                    published_at=datetime(2026, 12, 31, 6, 0, tzinfo=timezone.utc),
                    origin="rss",
                ),
            ]
        )
        fetcher.fetch_tavily_news = AsyncMock(  # type: ignore[method-assign]
            return_value=[
                Article(
                    url="https://rss.example.com/fresh-rss/",
                    title="Duplicate from Tavily",
                    summary="Duplicate",
                    source_name="rss.example.com",
                    origin="tavily",
                ),
                Article(
                    url="https://news.example.com/fresh-tavily",
                    title="Fresh Tavily Story",
                    summary="Fresh Tavily content",
                    source_name="news.example.com",
                    origin="tavily",
                ),
            ]
        )

        # Request 2 articles so it uses RSS (1 fresh) and falls back to Tavily for the 2nd.
        results = await fetcher.fetch_candidates(
            topic="Tech",
            is_custom_topic=False,
            excluded_urls=set(),
            min_needed=2,
        )

        assert [a.url for a in results] == [
            "https://rss.example.com/fresh-rss",
            "https://news.example.com/fresh-tavily",
        ]
    finally:
        await fetcher.close()


@pytest.mark.asyncio
async def test_validate_rss_feed_direct_xml() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=_SAMPLE_RSS, headers={"content-type": "application/rss+xml"})

    fetcher = NewsFetcher(tavily_api_key="test-key", db=AsyncMock())
    await fetcher.close()
    fetcher._http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    try:
        resolved_url, title, count = await fetcher.validate_rss_feed("https://example.com/feed.xml")
        assert resolved_url == "https://example.com/feed.xml"
        assert title == "Example Tech Feed"
        assert count == 1
    finally:
        await fetcher.close()


@pytest.mark.asyncio
async def test_validate_rss_feed_discovers_alternate_link_from_html() -> None:
    html_page = """<!doctype html>
    <html><head>
      <link rel="alternate" type="application/rss+xml" title="Tech RSS" href="/news/custom-rss.xml">
    </head><body>Hello</body></html>
    """

    def handler(request: httpx.Request) -> httpx.Response:
        if str(request.url) == "https://example.com/news":
            return httpx.Response(200, text=html_page, headers={"content-type": "text/html; charset=utf-8"})
        if str(request.url) == "https://example.com/news/custom-rss.xml":
            return httpx.Response(200, text=_SAMPLE_RSS, headers={"content-type": "application/xml"})
        return httpx.Response(404)

    fetcher = NewsFetcher(tavily_api_key="test-key", db=AsyncMock())
    await fetcher.close()
    fetcher._http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    try:
        resolved_url, title, count = await fetcher.validate_rss_feed("https://example.com/news")
        assert resolved_url == "https://example.com/news/custom-rss.xml"
        assert title == "Example Tech Feed"
        assert count == 1
    finally:
        await fetcher.close()


@pytest.mark.asyncio
async def test_validate_rss_feed_falls_back_to_common_paths() -> None:
    html_page = "<!doctype html><html><head><title>Site</title></head><body>No link tag</body></html>"

    def handler(request: httpx.Request) -> httpx.Response:
        if str(request.url) == "https://example.com":
            return httpx.Response(200, text=html_page, headers={"content-type": "text/html"})
        if str(request.url) == "https://example.com/rss":
            return httpx.Response(200, text=_SAMPLE_RSS, headers={"content-type": "application/rss+xml"})
        return httpx.Response(404)

    fetcher = NewsFetcher(tavily_api_key="test-key", db=AsyncMock())
    await fetcher.close()
    fetcher._http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    try:
        resolved_url, title, count = await fetcher.validate_rss_feed("https://example.com")
        assert resolved_url == "https://example.com/rss"
        assert title == "Example Tech Feed"
        assert count == 1
    finally:
        await fetcher.close()


@pytest.mark.asyncio
async def test_validate_rss_feed_html_without_feed_raises() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if str(request.url) == "https://example.com":
            return httpx.Response(200, text="<html><body>Plain page</body></html>", headers={"content-type": "text/html"})
        return httpx.Response(404)

    fetcher = NewsFetcher(tavily_api_key="test-key", db=AsyncMock())
    await fetcher.close()
    fetcher._http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    try:
        with pytest.raises(ValueError, match="auto-discovered"):
            await fetcher.validate_rss_feed("https://example.com")
    finally:
        await fetcher.close()
