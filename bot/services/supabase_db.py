"""Async Supabase database repository."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Literal

from supabase import AsyncClient, create_async_client

logger = logging.getLogger(__name__)

LanguageCode = Literal["uz", "en"]
PostStatus = Literal["pending", "sent", "failed", "cancelled"]


@dataclass(slots=True)
class Channel:
    """Saved Telegram channel row."""

    id: int
    title: str
    username: str | None = None
    created_at: datetime | None = None

    @classmethod
    def from_row(cls, row: dict[str, Any]) -> Channel:
        return cls(
            id=int(row["id"]),
            title=str(row["title"]),
            username=row.get("username"),
            created_at=_parse_iso(row.get("created_at")),
        )


@dataclass(slots=True)
class NewsSource:
    """Saved RSS feed source row."""

    id: str
    category: str
    name: str
    rss_url: str
    created_at: datetime | None = None

    @classmethod
    def from_row(cls, row: dict[str, Any]) -> NewsSource:
        return cls(
            id=str(row["id"]),
            category=str(row["category"]),
            name=str(row["name"]),
            rss_url=str(row["rss_url"]),
            created_at=_parse_iso(row.get("created_at")),
        )


@dataclass(slots=True)
class ScheduledPost:
    """Scheduled or processed post row."""

    id: str
    channel_id: int
    content: str
    source_url: str
    language: LanguageCode
    scheduled_at: datetime
    status: PostStatus
    created_at: datetime | None = None

    @classmethod
    def from_row(cls, row: dict[str, Any]) -> ScheduledPost:
        parsed_sched = _parse_iso(row["scheduled_at"])
        if parsed_sched is None:
            parsed_sched = datetime.now(timezone.utc)
        return cls(
            id=str(row["id"]),
            channel_id=int(row["channel_id"]),
            content=str(row["content"]),
            source_url=str(row["source_url"]),
            language="en" if row["language"] == "en" else "uz",
            scheduled_at=parsed_sched,
            status=row["status"],
            created_at=_parse_iso(row.get("created_at")),
        )


def _parse_iso(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


class SupabaseDB:
    """Async repository wrapping supabase-py AsyncClient."""

    def __init__(self, client: AsyncClient) -> None:
        self.client = client

    @classmethod
    async def create(cls, url: str, key: str) -> SupabaseDB:
        """Instantiate and initialize an async Supabase client."""
        client = await create_async_client(url, key)
        return cls(client)

    async def close(self) -> None:
        """Close underlying HTTP sessions cleanly."""
        if hasattr(self.client, "aclose"):
            await self.client.aclose()
            return
        postgrest = getattr(self.client, "_postgrest", None)
        if postgrest is not None and hasattr(postgrest, "aclose"):
            await postgrest.aclose()

    # ── Settings ─────────────────────────────────────────────────────────────

    async def get_default_language(self) -> LanguageCode:
        resp = (
            await self.client.table("settings")
            .select("value")
            .eq("key", "default_language")
            .limit(1)
            .execute()
        )
        rows = resp.data or []
        if rows and rows[0].get("value") == "en":
            return "en"
        return "uz"

    async def set_default_language(self, language: LanguageCode) -> LanguageCode:
        await (
            self.client.table("settings")
            .upsert({"key": "default_language", "value": language}, on_conflict="key")
            .execute()
        )
        return language

    async def toggle_default_language(self) -> LanguageCode:
        current = await self.get_default_language()
        next_lang: LanguageCode = "en" if current == "uz" else "uz"
        return await self.set_default_language(next_lang)

    # ── Channels ─────────────────────────────────────────────────────────────

    async def list_channels(self) -> list[Channel]:
        resp = (
            await self.client.table("channels")
            .select("*")
            .order("created_at")
            .execute()
        )
        return [Channel.from_row(row) for row in (resp.data or [])]

    async def get_channel(self, channel_id: int) -> Channel | None:
        resp = (
            await self.client.table("channels")
            .select("*")
            .eq("id", channel_id)
            .limit(1)
            .execute()
        )
        rows = resp.data or []
        return Channel.from_row(rows[0]) if rows else None

    async def upsert_channel(
        self,
        channel_id: int,
        title: str,
        username: str | None = None,
    ) -> Channel:
        payload = {
            "id": channel_id,
            "title": title,
            "username": username,
        }
        resp = (
            await self.client.table("channels")
            .upsert(payload, on_conflict="id")
            .execute()
        )
        rows = resp.data or [payload]
        return Channel.from_row(rows[0])

    async def delete_channel(self, channel_id: int) -> None:
        await self.client.table("channels").delete().eq("id", channel_id).execute()

    # ── Sources ──────────────────────────────────────────────────────────────

    async def list_sources(self, category: str | None = None) -> list[NewsSource]:
        resp = (
            await self.client.table("sources")
            .select("*")
            .order("category")
            .order("name")
            .execute()
        )
        sources = [NewsSource.from_row(row) for row in (resp.data or [])]
        if category is not None:
            target = category.strip().lower()
            sources = [s for s in sources if s.category.strip().lower() == target]
        return sources

    async def add_source(
        self,
        category: str,
        name: str,
        rss_url: str,
    ) -> NewsSource:
        payload = {
            "category": category.strip(),
            "name": name.strip(),
            "rss_url": rss_url.strip(),
        }
        resp = (
            await self.client.table("sources")
            .upsert(payload, on_conflict="rss_url")
            .execute()
        )
        rows = resp.data or []
        if rows:
            return NewsSource.from_row(rows[0])
        # Fallback fetch if PostgREST didn't return representation
        fetched = (
            await self.client.table("sources")
            .select("*")
            .eq("rss_url", payload["rss_url"])
            .limit(1)
            .execute()
        )
        return NewsSource.from_row(fetched.data[0])

    async def delete_source(self, source_id: str) -> None:
        await self.client.table("sources").delete().eq("id", source_id).execute()

    # ── Posted URLs ──────────────────────────────────────────────────────────

    async def get_posted_urls_set(self) -> set[str]:
        resp = await self.client.table("posted_urls").select("url").execute()
        return {str(row["url"]) for row in (resp.data or []) if row.get("url")}

    async def mark_url_posted(self, url: str, title: str) -> None:
        payload = {
            "url": url.strip(),
            "title": title.strip()[:500] or url.strip(),
            "posted_at": datetime.now(timezone.utc).isoformat(),
        }
        await (
            self.client.table("posted_urls")
            .upsert(payload, on_conflict="url")
            .execute()
        )

    # ── Scheduled Posts ──────────────────────────────────────────────────────

    async def create_scheduled_post(
        self,
        *,
        channel_id: int,
        content: str,
        source_url: str,
        language: LanguageCode,
        scheduled_at: datetime,
        status: PostStatus = "pending",
    ) -> ScheduledPost:
        utc_dt = (
            scheduled_at.astimezone(timezone.utc)
            if scheduled_at.tzinfo
            else scheduled_at.replace(tzinfo=timezone.utc)
        )
        payload = {
            "channel_id": channel_id,
            "content": content,
            "source_url": source_url,
            "language": language,
            "scheduled_at": utc_dt.isoformat(),
            "status": status,
        }
        resp = await self.client.table("scheduled_posts").insert(payload).execute()
        rows = resp.data or [payload]
        return ScheduledPost.from_row(rows[0])

    async def list_pending_posts(self) -> list[ScheduledPost]:
        resp = (
            await self.client.table("scheduled_posts")
            .select("*")
            .eq("status", "pending")
            .order("scheduled_at", desc=False)
            .execute()
        )
        return [ScheduledPost.from_row(row) for row in (resp.data or [])]

    async def get_post(self, post_id: str) -> ScheduledPost | None:
        resp = (
            await self.client.table("scheduled_posts")
            .select("*")
            .eq("id", post_id)
            .limit(1)
            .execute()
        )
        rows = resp.data or []
        return ScheduledPost.from_row(rows[0]) if rows else None

    async def get_due_pending_posts(
        self,
        now_utc: datetime | None = None,
    ) -> list[ScheduledPost]:
        cutoff = (
            now_utc.astimezone(timezone.utc)
            if now_utc and now_utc.tzinfo
            else (now_utc.replace(tzinfo=timezone.utc) if now_utc else datetime.now(timezone.utc))
        )
        resp = (
            await self.client.table("scheduled_posts")
            .select("*")
            .eq("status", "pending")
            .lte("scheduled_at", cutoff.isoformat())
            .order("scheduled_at", desc=False)
            .execute()
        )
        return [ScheduledPost.from_row(row) for row in (resp.data or [])]

    async def update_post_schedule(
        self,
        post_id: str,
        scheduled_at: datetime,
    ) -> None:
        utc_dt = (
            scheduled_at.astimezone(timezone.utc)
            if scheduled_at.tzinfo
            else scheduled_at.replace(tzinfo=timezone.utc)
        )
        await (
            self.client.table("scheduled_posts")
            .update({"scheduled_at": utc_dt.isoformat()})
            .eq("id", post_id)
            .execute()
        )

    async def update_post_status(self, post_id: str, status: PostStatus) -> None:
        await (
            self.client.table("scheduled_posts")
            .update({"status": status})
            .eq("id", post_id)
            .execute()
        )
