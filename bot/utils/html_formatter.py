"""Telegram HTML sanitization, word-counting, and post footer formatting."""

from __future__ import annotations

import html
import re
from urllib.parse import urlparse

_ALLOWED_SIMPLE_TAGS = frozenset(
    {
        "b",
        "strong",
        "i",
        "em",
        "u",
        "ins",
        "s",
        "strike",
        "del",
        "code",
        "pre",
        "blockquote",
        "tg-spoiler",
    }
)
_TAG_TOKEN_RE = re.compile(r"<(/?)([a-zA-Z][a-zA-Z0-9-]*)([^>]*)>")
_ENTITY_RE = re.compile(r"&(?:#\d+|#x[0-9a-fA-F]+|lt|gt|amp|quot);")
_HREF_RE = re.compile(r"""href\s*=\s*(?:"([^"]*)"|'([^']*)')""", re.IGNORECASE)
_CODE_FENCE_RE = re.compile(r"```[a-zA-Z0-9_-]*\n?(.*?)```", re.DOTALL)
_MD_BOLD_RE = re.compile(r"\*\*(.+?)\*\*")
_MD_HEADING_RE = re.compile(r"(?m)^#{1,6}\s+(.+)$")
_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\((https?://[^)\s]+)\)")
_HASHTAG_TAIL_RE = re.compile(r"(?is)(?:\n|\s)*#justgulomov\s*$")


def strip_markdown_artifacts(text: str) -> str:
    """Convert stray Markdown formatting from LLM output into Telegram HTML."""
    cleaned = text.strip()
    cleaned = _CODE_FENCE_RE.sub(r"\1", cleaned)
    cleaned = _MD_LINK_RE.sub(r'<a href="\2">\1</a>', cleaned)
    cleaned = _MD_HEADING_RE.sub(r"<b>\1</b>", cleaned)
    cleaned = _MD_BOLD_RE.sub(r"<b>\1</b>", cleaned)
    return cleaned.strip()


def _escape_text_segment(segment: str) -> str:
    """Escape bare &, <, > in plain text while preserving valid HTML entities."""
    placeholders: list[str] = []

    def _keep_entity(match: re.Match[str]) -> str:
        placeholders.append(match.group(0))
        return f"\x00ENT{len(placeholders) - 1}\x00"

    protected = _ENTITY_RE.sub(_keep_entity, segment)
    escaped = protected.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    for idx, original in enumerate(placeholders):
        escaped = escaped.replace(f"\x00ENT{idx}\x00", original)
    return escaped


def sanitize_telegram_html(text: str) -> str:
    """Ensure text contains only balanced, Telegram-valid HTML tags and escaped text."""
    out: list[str] = []
    open_stack: list[str] = []
    cursor = 0

    for match in _TAG_TOKEN_RE.finditer(text):
        start, end = match.span()
        if start > cursor:
            out.append(_escape_text_segment(text[cursor:start]))
        cursor = end

        is_close = bool(match.group(1))
        tag = match.group(2).lower()
        attrs = match.group(3)

        if tag in ("br",):
            out.append("\n")
            continue

        if tag in ("p", "div", "li"):
            if is_close or tag == "p":
                if out and not out[-1].endswith("\n"):
                    out.append("\n")
            continue

        if tag == "a":
            if is_close:
                if "a" in open_stack:
                    while open_stack:
                        top = open_stack.pop()
                        out.append(f"</{top}>")
                        if top == "a":
                            break
            else:
                href_match = _HREF_RE.search(attrs)
                href = (href_match.group(1) or href_match.group(2) or "").strip() if href_match else ""
                parsed = urlparse(href)
                if parsed.scheme in ("http", "https") and parsed.netloc:
                    safe_href = html.escape(href, quote=True)
                    out.append(f'<a href="{safe_href}">')
                    open_stack.append("a")
            continue

        if tag in _ALLOWED_SIMPLE_TAGS:
            if is_close:
                if tag in open_stack:
                    while open_stack:
                        top = open_stack.pop()
                        out.append(f"</{top}>")
                        if top == tag:
                            break
            else:
                out.append(f"<{tag}>")
                open_stack.append(tag)
            continue

        # Unknown tag-like token (e.g. <AI> or <company>): escape literally.
        out.append(_escape_text_segment(match.group(0)))

    if cursor < len(text):
        out.append(_escape_text_segment(text[cursor:]))

    while open_stack:
        out.append(f"</{open_stack.pop()}>")

    result = "".join(out)
    result = re.sub(r"\n{3,}", "\n\n", result)
    return result.strip()


def count_words(html_text: str) -> int:
    """Count visible words after stripping HTML tags."""
    plain = re.sub(r"<[^>]+>", " ", html_text)
    plain = html.unescape(plain)
    return len(plain.split())


def finalize_post_html(
    body_html: str,
    *,
    source_url: str,
    source_name: str | None,
    language: str,
    max_length: int = 4096,
) -> str:
    """Sanitize generated post HTML and append clean source link + #justgulomov."""
    cleaned_body = strip_markdown_artifacts(body_html)
    cleaned_body = _HASHTAG_TAIL_RE.sub("", cleaned_body).strip()
    safe_body = sanitize_telegram_html(cleaned_body)

    label = "Manba" if language == "uz" else "Source"
    clean_source_name = " ".join((source_name or "").split())[:60]
    link_label = f"{label}: {clean_source_name}" if clean_source_name else label

    safe_url = html.escape(source_url.strip(), quote=True)
    safe_label = html.escape(link_label)
    footer = f'🔗 <a href="{safe_url}">{safe_label}</a>\n#justgulomov'

    separator = "\n\n"
    max_body_len = max_length - len(separator) - len(footer)
    if len(safe_body) > max_body_len:
        plain = re.sub(r"<[^>]+>", "", safe_body)
        plain = html.unescape(plain)[: max(0, max_body_len - 1)].rstrip() + "…"
        safe_body = html.escape(plain)

    return f"{safe_body}{separator}{footer}"
