"""Strict trading-day calendar validation with zero silent fallback."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Iterable, Optional, Set

from .errors import CalendarError


def _parse_iso_date(raw: str, context: str) -> date:
    if not isinstance(raw, str):
        raise CalendarError(f"{context}: 日期必须为 YYYY-MM-DD 字符串，收到 {type(raw).__name__}")
    text = raw.strip()
    try:
        parsed = date.fromisoformat(text)
    except ValueError as exc:
        raise CalendarError(f"{context}: 无效 ISO 日期 {raw!r}") from exc
    if parsed.isoformat() != text:
        raise CalendarError(f"{context}: 日期格式必须严格为 YYYY-MM-DD，收到 {raw!r}")
    return parsed


class TradingCalendar:
    """Immutable exchange trading calendar backed by verified ISO dates."""

    def __init__(self, dates: Iterable[str]) -> None:
        parsed_set: Set[date] = set()
        for raw in dates:
            text = raw.strip()
            if not text or text.startswith("#"):
                continue
            parsed_set.add(_parse_iso_date(text, "交易日历"))
        if not parsed_set:
            raise CalendarError("交易日历为空，拒绝在缺失日历状态下继续")
        self._dates: frozenset[date] = frozenset(parsed_set)
        self._min_date: date = min(self._dates)
        self._max_date: date = max(self._dates)

    @classmethod
    def from_dates(cls, dates: Iterable[str]) -> "TradingCalendar":
        return cls(dates)

    @classmethod
    def from_file(cls, path: Path | str) -> "TradingCalendar":
        cal_path = Path(path)
        if not cal_path.is_file():
            raise CalendarError(f"交易日历文件不存在: {cal_path}")
        try:
            content = cal_path.read_text(encoding="utf-8")
        except OSError as exc:
            raise CalendarError(f"无法读取交易日历文件 {cal_path}: {exc}") from exc
        return cls(content.splitlines())

    @property
    def min_date(self) -> date:
        return self._min_date

    @property
    def max_date(self) -> date:
        return self._max_date

    def _ensure_in_coverage(self, day: date) -> None:
        if day < self._min_date or day > self._max_date:
            raise CalendarError(
                f"日期 {day.isoformat()} 超出交易日历覆盖范围 "
                f"{self._min_date.isoformat()}..{self._max_date.isoformat()}"
            )

    def is_trade_day(self, day: date | str) -> bool:
        target = _parse_iso_date(day, "交易日校验") if isinstance(day, str) else day
        self._ensure_in_coverage(target)
        return target in self._dates

    def prev_trade_day(self, day: date | str) -> date:
        target = _parse_iso_date(day, "上一交易日") if isinstance(day, str) else day
        self._ensure_in_coverage(target)
        earlier = [d for d in self._dates if d < target]
        if not earlier:
            raise CalendarError(f"日历覆盖范围内不存在早于 {target.isoformat()} 的交易日")
        return max(earlier)

    def next_trade_day(self, day: date | str) -> date:
        target = _parse_iso_date(day, "下一交易日") if isinstance(day, str) else day
        self._ensure_in_coverage(target)
        later = [d for d in self._dates if d > target]
        if not later:
            raise CalendarError(f"日历覆盖范围内不存在晚于 {target.isoformat()} 的交易日")
        return min(later)


def verify_target_date(
    expected_date: date | str,
    calendar: TradingCalendar,
    *,
    target_date_file: Optional[Path | str] = None,
) -> date:
    """Validate that expected_date is an open trading day and matches target_date_file if given."""
    target = _parse_iso_date(expected_date, "目标交易日") if isinstance(expected_date, str) else expected_date
    if not calendar.is_trade_day(target):
        raise CalendarError(f"目标日期 {target.isoformat()} 不是交易日")

    if target_date_file is not None:
        tfile = Path(target_date_file)
        if not tfile.is_file():
            raise CalendarError(f"目标日核对文件不存在: {tfile}")
        file_date = _parse_iso_date(tfile.read_text(encoding="utf-8"), "目标日核对文件")
        if file_date != target:
            raise CalendarError(
                f"目标交易日不一致: 期望 {target.isoformat()}，核对文件记录 {file_date.isoformat()}"
            )
    return target
