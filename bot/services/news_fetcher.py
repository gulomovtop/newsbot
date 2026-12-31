"""News fetching service combining saved RSS feeds and Tavily open news search."""

from __future__ import annotations

import asyncio
import calendar
import html
import logging
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from html.parser import HTMLParser
from typing import Literal
from urllib.parse import parse_qsl, urlencode, urljoin, urlparse, urlunparse

import feedparser
import httpx
from tavily import AsyncTavilyClient

from bot.services.supabase_db import NewsSource, SupabaseDB

logger = logging.getLogger(__name__)

_TRACKING_PARAMS = frozenset(
    {
        "fbclid",
        "gclid",
        "dclid",
        "mc_cid",
        "mc_eid",
        "ref",
        "source",
        "igshid",
    }
)
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_FEED_MIME_PRIORITY: dict[str, int] = {
    "application/rss+xml": 0,
    "application/atom+xml": 1,
    "application/rdf+xml": 2,
    "application/xml": 3,
    "text/xml": 4,
}


class _FeedLinkParser(HTMLParser):
    """Extract candidate RSS/Atom <link rel="alternate"> URLs from an HTML document."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.candidates: list[tuple[int, str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() != "link":
            return
        attr_map = {k.lower(): (v or "").strip() for k, v in attrs}
        rel_tokens = {tok.lower() for tok in attr_map.get("rel", "").split()}
        if "alternate" not in rel_tokens:
            return
        mime = attr_map.get("type", "").split(";", 1)[0].strip().lower()
        href = attr_map.get("href", "").strip()
        if mime in _FEED_MIME_PRIORITY and href:
            self.candidates.append((_FEED_MIME_PRIORITY[mime], href))


def _looks_like_html(response: httpx.Response) -> bool:
    content_type = response.headers.get("content-type", "").lower()
    if "text/html" in content_type or "application/xhtml+xml" in content_type:
        return True
    head = response.text.lstrip()[:256].lower()
    return head.startswith("<!doctype html") or head.startswith("<html")


def _discover_feed_urls(html_text: str, base_url: str) -> list[str]:
    """Return prioritized, deduplicated RSS/Atom candidate URLs from HTML + common paths."""
    parser = _FeedLinkParser()
    try:
        parser.feed(html_text)
        parser.close()
    except Exception:
        pass

    ordered: list[str] = []
    seen: set[str] = {base_url.strip()}

    def _add(raw_href: str) -> None:
        resolved = urljoin(base_url, raw_href).strip()
        parsed = urlparse(resolved)
        if parsed.scheme in ("http", "https") and parsed.netloc and resolved not in seen:
            seen.add(resolved)
            ordered.append(resolved)

    for _, href in sorted(parser.candidates, key=lambda item: item[0]):
        _add(href)

    parsed_base = urlparse(base_url)
    origin = f"{parsed_base.scheme}://{parsed_base.netloc}"
    clean_path = parsed_base.path.rstrip("/")
    path_dir = (
        f"{origin}{clean_path}/"
        if clean_path and not clean_path.lower().endswith((".html", ".htm", ".php"))
        else f"{origin}/"
    )
    for suffix in ("feed/", "rss", "feed", "rss.xml", "atom.xml", "feed.xml"):
        _add(urljoin(path_dir, suffix))
        _add(urljoin(f"{origin}/", suffix))

    return ordered


@dataclass(slots=True)
class Article:
    """Normalized news article candidate."""

    url: str
    title: str
    summary: str
    source_name: str
    published_at: datetime | None = None
    origin: Literal["rss", "tavily"] = "rss"


def normalize_url(url: str) -> str:
    """Normalize a URL for reliable deduplication across feeds and search results."""
    raw = url.strip()
    if not raw:
        return ""
    parsed = urlparse(raw)
    query_pairs = [
        (k, v)
        for k, v in parse_qsl(parsed.query, keep_blank_values=False)
        if not k.lower().startswith("utm_") and k.lower() not in _TRACKING_PARAMS
    ]
    clean_path = parsed.path.rstrip("/") or "/"
    return urlunparse(
        (
            parsed.scheme.lower(),
            parsed.netloc.lower(),
            clean_path,
            "",
            urlencode(query_pairs, doseq=True),
            "",
        )
    )


def _strip_html(raw: str, max_chars: int = 1600) -> str:
    text = _HTML_TAG_RE.sub(" ", raw or "")
    text = html.unescape(text)
    collapsed = " ".join(text.split())
    if len(collapsed) <= max_chars:
        return collapsed
    return collapsed[: max_chars - 1].rstrip() + "…"


def _parse_entry_datetime(entry: dict) -> datetime | None:
    for key in ("published_parsed", "updated_parsed"):
        struct_time = entry.get(key)
        if struct_time is not None:
            try:
                ts = calendar.timegm(struct_time)
                return datetime.fromtimestamp(ts, tz=timezone.utc)
            except (TypeError, ValueError, OverflowError):
                continue
    return None


def _parse_iso_datetime(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


class NewsFetcher:
    """Fetches and deduplicates news articles from Supabase RSS sources and Tavily."""

    def __init__(self, *, tavily_api_key: str, db: SupabaseDB) -> None:
        self.db = db
        self._http = httpx.AsyncClient(
            timeout=httpx.Timeout(15.0),
            follow_redirects=True,
            headers={
                "User-Agent": "NewsBot/1.0 (+https://t.me; RSS Reader)",
                "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml, */*",
            },
        )
        self._tavily = AsyncTavilyClient(api_key=tavily_api_key)

    async def close(self) -> None:
        """Close the underlying HTTP client."""
        await self._http.aclose()

    async def _parse_feed_response(
        self,
        response: httpx.Response,
    ) -> tuple[str, str, int] | None:
        """Parse an HTTP response as RSS/Atom; return (final_url, title, count) or None."""
        parsed = await asyncio.to_thread(feedparser.parse, response.text)
        entries = getattr(parsed, "entries", []) or []
        feed_info = getattr(parsed, "feed", {}) or {}
        feed_title = str(feed_info.get("title") or "").strip()
        version = str(getattr(parsed, "version", "") or "").strip()

        if _looks_like_html(response) and not version:
            return None
        if getattr(parsed, "bozo", False) and not entries and not version:
            return None
        if not entries:
            if version:
                raise ValueError("The feed was reachable but currently contains 0 entries.")
            return None

        final_url = str(response.url)
        return (final_url, feed_title or urlparse(final_url).netloc, len(entries))

    async def validate_rss_feed(self, rss_url: str) -> tuple[str, str, int]:
        """Fetch and validate an RSS/Atom URL, auto-discovering feeds from HTML pages.

        Returns ``(resolved_rss_url, feed_title, entry_count)``.
        """
        target = rss_url.strip()
        parsed_url = urlparse(target)
        if parsed_url.scheme not in ("http", "https") or not parsed_url.netloc:
            raise ValueError("RSS URL must start with http:// or https://")

        response = await self._http.get(target)
        response.raise_for_status()

        direct_result = await self._parse_feed_response(response)
        if direct_result is not None:
            return direct_result

        if _looks_like_html(response):
            candidates = _discover_feed_urls(response.text, str(response.url))
            for candidate_url in candidates[:10]:
                try:
                    cand_resp = await self._http.get(candidate_url)
                    if cand_resp.status_code >= 400:
                        continue
                    cand_result = await self._parse_feed_response(cand_resp)
                    if cand_result is not None:
                        logger.info(
                            "Auto-discovered RSS feed %s from HTML URL %s",
                            cand_result[0],
                            target,
                        )
                        return cand_result
                except ValueError:
                    continue
                except httpx.HTTPError:
                    continue

            raise ValueError(
                "The URL returned HTML and no valid RSS or Atom feed could be auto-discovered."
            )

        raise ValueError("The URL did not return a valid RSS or Atom feed.")

    async def fetch_rss_source(self, source: NewsSource) -> list[Article]:
        """Fetch and parse articles from a single saved RSS source."""
        response = await self._http.get(source.rss_url)
        response.raise_for_status()
        parsed = await asyncio.to_thread(feedparser.parse, response.text)

        articles: list[Article] = []
        for entry in getattr(parsed, "entries", []) or []:
            link = str(entry.get("link") or "").strip()
            title = _strip_html(str(entry.get("title") or ""), max_chars=240)
            if not link or not title:
                continue

            raw_summary = ""
            if entry.get("summary"):
                raw_summary = str(entry["summary"])
            elif entry.get("description"):
                raw_summary = str(entry["description"])
            elif entry.get("content"):
                content_list = entry["content"]
                if isinstance(content_list, list) and content_list:
                    raw_summary = str(content_list[0].get("value") or "")

            summary = _strip_html(raw_summary) or title
            articles.append(
                Article(
                    url=link,
                    title=title,
                    summary=summary,
                    source_name=source.name,
                    published_at=_parse_entry_datetime(entry),
                    origin="rss",
                )
            )
        return articles

    async def fetch_tavily_news(
        self,
        query: str,
        *,
        days: int = 3,
        max_results: int = 10,
    ) -> list[Article]:
        """Query Tavily Search API with topic='news'."""
        resp = await self._tavily.search(
            query=query,
            topic="news",
            days=days,
            max_results=max_results,
            include_raw_content=False,
        )
        articles: list[Article] = []
        for item in resp.get("results", []) or []:
            url = str(item.get("url") or "").strip()
            title = _strip_html(str(item.get("title") or ""), max_chars=240)
            content = _strip_html(str(item.get("content") or ""))
            if not url or not title:
                continue
            domain = urlparse(url).netloc.removeprefix("www.") or "Web"
            articles.append(
                Article(
                    url=url,
                    title=title,
                    summary=content or title,
                    source_name=domain,
                    published_at=_parse_iso_datetime(item.get("published_date")),
                    origin="tavily",
                )
            )
        return articles

    async def fetch_candidates(
        self,
        *,
        topic: str,
        is_custom_topic: bool,
        excluded_urls: set[str] | None = None,
        min_needed: int = 1,
    ) -> list[Article]:
        """Fetch fresh, deduplicated articles from RSS first, falling back to Tavily."""
        db_posted = await self.db.get_posted_urls_set()
        seen_normalized: set[str] = {
            norm
            for raw in (db_posted | (excluded_urls or set()))
            if (norm := normalize_url(raw))
        }

        candidates: list[Article] = []

        def _append_unique(items: list[Article]) -> None:
            for item in items:
                norm = normalize_url(item.url)
                if not norm or norm in seen_normalized:
                    continue
                seen_normalized.add(norm)
                candidates.append(item)

        if not is_custom_topic:
            sources = await self.db.list_sources(category=topic)
            if sources:
                results = await asyncio.gather(
                    *(self.fetch_rss_source(src) for src in sources),
                    return_exceptions=True,
                )
                rss_items: list[Article] = []
                for src, res in zip(sources, results):
                    if isinstance(res, BaseException):
                        logger.warning("RSS fetch failed for %s (%s): %s", src.name, src.rss_url, res)
                        continue
                    rss_items.extend(res)

                rss_items.sort(
                    key=lambda a: a.published_at or datetime.min.replace(tzinfo=timezone.utc),
                    reverse=True,
                )
                _append_unique(rss_items)

        if is_custom_topic or len(candidates) < min_needed:
            query = topic.strip() if is_custom_topic else f"latest {topic.strip()} news"
            try:
                tavily_items = await self.fetch_tavily_news(query, days=3, max_results=10)
                _append_unique(tavily_items)
                if len(candidates) < min_needed:
                    wider_items = await self.fetch_tavily_news(query, days=7, max_results=10)
                    _append_unique(wider_items)
            except Exception as exc:
                logger.exception("Tavily news search failed for query=%r: %s", query, exc)

        return candidates
