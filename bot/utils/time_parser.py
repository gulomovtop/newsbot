"""Asia/Tashkent datetime parsing and formatting helpers."""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

TASHKENT_TZ = ZoneInfo("Asia/Tashkent")

_HH_MM_RE = re.compile(r"^(\d{1,2}):(\d{2})$")
_DD_MM_HH_MM_RE = re.compile(r"^(\d{1,2})\.(\d{1,2})\s+(\d{1,2}):(\d{2})$")
_DD_MM_YYYY_HH_MM_RE = re.compile(
    r"^(\d{1,2})\.(\d{1,2})\.(\d{4})\s+(\d{1,2}):(\d{2})$"
)
_ISO_HH_MM_RE = re.compile(r"^(\d{4})-(\d{1,2})-(\d{1,2})\s+(\d{1,2}):(\d{2})$")


class TimeParseError(ValueError):
    """Raised when user-supplied schedule time cannot be parsed or is in the past."""


def parse_tashkent_time(
    raw: str,
    *,
    now_utc: datetime | None = None,
    tz: ZoneInfo = TASHKENT_TZ,
) -> datetime:
    """Parse admin schedule input in Tashkent timezone and return a UTC datetime.

    Supported formats:
    - ``HH:MM`` (today in Tashkent; must be in the future)
    - ``DD.MM HH:MM`` (rolls to next year automatically if DD.MM has passed)
    - ``DD.MM.YYYY HH:MM``
    - ``YYYY-MM-DD HH:MM``
    """
    text = " ".join(raw.strip().split())
    if not text:
        raise TimeParseError("Please enter a time like <code>18:30</code> or <code>02.01 09:00</code>.")

    ref_utc = now_utc if now_utc is not None else datetime.now(timezone.utc)
    if ref_utc.tzinfo is None:
        ref_utc = ref_utc.replace(tzinfo=timezone.utc)
    now_local = ref_utc.astimezone(tz)
    grace_cutoff = now_local - timedelta(seconds=30)

    local_dt: datetime | None = None

    if match := _HH_MM_RE.match(text):
        hour, minute = int(match.group(1)), int(match.group(2))
        try:
            local_dt = now_local.replace(
                hour=hour, minute=minute, second=0, microsecond=0
            )
        except ValueError as exc:
            raise TimeParseError("Invalid time. Use 24-hour <code>HH:MM</code>, e.g. <code>18:30</code>.") from exc
        if local_dt <= grace_cutoff:
            raise TimeParseError(
                f"⏰ <b>{local_dt.strftime('%H:%M')}</b> has already passed today "
                f"(Tashkent time now: <b>{now_local.strftime('%d.%m %H:%M')}</b>).\n"
                "Please enter a future time or include a date like <code>02.01 09:00</code>."
            )

    elif match := _DD_MM_HH_MM_RE.match(text):
        day, month, hour, minute = (int(match.group(i)) for i in range(1, 5))
        candidate_year = now_local.year
        try:
            local_dt = datetime(
                candidate_year, month, day, hour, minute, tzinfo=tz
            )
        except ValueError as exc:
            # Handle Feb 29 when rolling into next year, otherwise invalid date.
            if (day, month) == (29, 2):
                try:
                    local_dt = datetime(
                        candidate_year + 1, month, day, hour, minute, tzinfo=tz
                    )
                except ValueError as exc2:
                    raise TimeParseError(
                        "Invalid calendar date/time. Example: <code>02.01 09:00</code>."
                    ) from exc2
            else:
                raise TimeParseError(
                    "Invalid calendar date/time. Example: <code>02.01 09:00</code>."
                ) from exc

        if local_dt <= grace_cutoff:
            try:
                local_dt = datetime(
                    candidate_year + 1, month, day, hour, minute, tzinfo=tz
                )
            except ValueError as exc:
                raise TimeParseError(
                    "That date/time is invalid for the upcoming year."
                ) from exc

    elif match := _DD_MM_YYYY_HH_MM_RE.match(text):
        day, month, year, hour, minute = (int(match.group(i)) for i in range(1, 6))
        try:
            local_dt = datetime(year, month, day, hour, minute, tzinfo=tz)
        except ValueError as exc:
            raise TimeParseError(
                "Invalid date/time. Example: <code>02.01.2027 09:00</code>."
            ) from exc

    elif match := _ISO_HH_MM_RE.match(text):
        year, month, day, hour, minute = (int(match.group(i)) for i in range(1, 6))
        try:
            local_dt = datetime(year, month, day, hour, minute, tzinfo=tz)
        except ValueError as exc:
            raise TimeParseError(
                "Invalid date/time. Example: <code>2027-01-02 09:00</code>."
            ) from exc

    else:
        raise TimeParseError(
            "Unrecognized format.\n"
            f"Current Tashkent time: <b>{now_local.strftime('%d.%m.%Y %H:%M')}</b>\n"
            "Send <code>18:30</code> for today or <code>02.01 09:00</code> for a future date."
        )

    if local_dt <= grace_cutoff:
        raise TimeParseError(
            f"⏰ <b>{local_dt.strftime('%d.%m.%Y %H:%M')}</b> is in the past "
            f"(Tashkent time now: <b>{now_local.strftime('%d.%m.%Y %H:%M')}</b>)."
        )

    return local_dt.astimezone(timezone.utc)


def format_tashkent_time(
    dt: datetime | str,
    *,
    tz: ZoneInfo = TASHKENT_TZ,
    include_year: bool = True,
) -> str:
    """Format a UTC datetime or ISO string in Asia/Tashkent time."""
    if isinstance(dt, str):
        parsed = datetime.fromisoformat(dt.replace("Z", "+00:00"))
    else:
        parsed = dt
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    local_dt = parsed.astimezone(tz)
    fmt = "%d.%m.%Y %H:%M" if include_year else "%d.%m %H:%M"
    return local_dt.strftime(fmt)
