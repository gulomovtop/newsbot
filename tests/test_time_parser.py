"""Tests for Asia/Tashkent time parsing and formatting."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from bot.utils.time_parser import (
    TASHKENT_TZ,
    TimeParseError,
    format_tashkent_time,
    parse_tashkent_time,
)


def test_parse_today_hh_mm() -> None:
    # 2026-12-31 11:41 Tashkent == 2026-12-31 06:41 UTC
    now_utc = datetime(2026, 12, 31, 6, 41, tzinfo=timezone.utc)
    parsed = parse_tashkent_time("18:30", now_utc=now_utc)
    assert parsed == datetime(2026, 12, 31, 13, 30, tzinfo=timezone.utc)


def test_parse_past_hh_mm_rejected() -> None:
    now_utc = datetime(2026, 12, 31, 6, 41, tzinfo=timezone.utc)  # 11:41 UZT
    with pytest.raises(TimeParseError):
        parse_tashkent_time("09:00", now_utc=now_utc)


def test_parse_dd_mm_rolls_over_new_year() -> None:
    # Dec 31, 2026 -> "02.01 09:00" should become Jan 2, 2027 09:00 Tashkent
    now_utc = datetime(2026, 12, 31, 6, 41, tzinfo=timezone.utc)
    parsed = parse_tashkent_time("02.01 09:00", now_utc=now_utc)
    assert parsed == datetime(2027, 1, 2, 4, 0, tzinfo=timezone.utc)


def test_parse_explicit_full_dates() -> None:
    now_utc = datetime(2026, 12, 31, 6, 41, tzinfo=timezone.utc)
    assert parse_tashkent_time("05.01.2027 14:15", now_utc=now_utc) == datetime(
        2027, 1, 5, 9, 15, tzinfo=timezone.utc
    )
    assert parse_tashkent_time("2027-01-05 14:15", now_utc=now_utc) == datetime(
        2027, 1, 5, 9, 15, tzinfo=timezone.utc
    )


def test_parse_invalid_format_raises() -> None:
    now_utc = datetime(2026, 12, 31, 6, 41, tzinfo=timezone.utc)
    with pytest.raises(TimeParseError):
        parse_tashkent_time("tomorrow at 5", now_utc=now_utc)
    with pytest.raises(TimeParseError):
        parse_tashkent_time("31.02 10:00", now_utc=now_utc)


def test_format_tashkent_time() -> None:
    utc_dt = datetime(2026, 12, 31, 13, 30, tzinfo=timezone.utc)
    assert format_tashkent_time(utc_dt, tz=TASHKENT_TZ) == "31.12.2026 18:30"
    assert format_tashkent_time("2026-12-31T13:30:00Z", include_year=False) == "31.12 18:30"
