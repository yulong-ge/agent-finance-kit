from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from agent_finance_kit import (
    CalendarError,
    EvidenceError,
    TradingCalendar,
    load_and_validate_market_bundle,
    verify_target_date,
)

DEMO_DIR = Path(__file__).resolve().parents[1] / "examples" / "offline_demo"


def _load_bundle_dict() -> dict:
    return json.loads((DEMO_DIR / "market_bundle.json").read_text(encoding="utf-8"))


def _calendar() -> TradingCalendar:
    return TradingCalendar.from_file(DEMO_DIR / "calendar.txt")


def test_calendar_navigation_and_target_file(tmp_path: Path) -> None:
    cal = _calendar()
    assert cal.is_trade_day("2026-06-12") is True
    assert cal.is_trade_day("2026-06-13") is False
    assert cal.prev_trade_day("2026-06-15").isoformat() == "2026-06-12"
    assert cal.next_trade_day("2026-06-12").isoformat() == "2026-06-15"

    marker = tmp_path / "target_date.txt"
    marker.write_text("2026-06-12\n", encoding="utf-8")
    assert verify_target_date("2026-06-12", cal, target_date_file=marker).isoformat() == "2026-06-12"

    marker.write_text("2026-06-11\n", encoding="utf-8")
    with pytest.raises(CalendarError, match="不一致"):
        verify_target_date("2026-06-12", cal, target_date_file=marker)


def test_calendar_failure_paths() -> None:
    with pytest.raises(CalendarError):
        TradingCalendar.from_dates([])
    cal = _calendar()
    with pytest.raises(CalendarError, match="超出"):
        cal.is_trade_day("2026-01-01")
    with pytest.raises(CalendarError, match="无效"):
        cal.is_trade_day("2026-13-40")
    with pytest.raises(CalendarError, match="不是交易日"):
        verify_target_date("2026-06-13", cal)


def test_valid_market_bundle_loads() -> None:
    bundle = load_and_validate_market_bundle(_load_bundle_dict(), _calendar())
    assert bundle.trade_date.isoformat() == "2026-06-12"
    assert bundle.primary_anomaly_source.provider != bundle.independent_verification_source.provider
    assert len(bundle.excluded_st_records) >= 2


def test_rejects_eastmoney_closing_limit_up_pool() -> None:
    data = _load_bundle_dict()
    data["primary_anomaly_source"]["provider"] = "eastmoney_zt_pool"
    with pytest.raises(EvidenceError, match="东财收盘涨停池"):
        load_and_validate_market_bundle(data, _calendar())


def test_rejects_same_primary_and_verification_provider() -> None:
    data = _load_bundle_dict()
    data["independent_verification_source"]["provider"] = data["primary_anomaly_source"]["provider"]
    with pytest.raises(EvidenceError, match="不能是同一"):
        load_and_validate_market_bundle(data, _calendar())


def test_rejects_cross_day_backfill_in_t_day_fact() -> None:
    data = _load_bundle_dict()
    data["author_notes"][0]["published_at"] = "2026-06-13T09:00:00+08:00"
    data["author_notes"][0]["is_t_day_fact"] = True
    with pytest.raises(EvidenceError, match="跨日回填"):
        load_and_validate_market_bundle(data, _calendar())


def test_rejects_name_mismatch_and_placeholder_and_nan_quote() -> None:
    base = _load_bundle_dict()

    mismatch = copy.deepcopy(base)
    mismatch["anomalies"][0]["name"] = "错误名称"
    with pytest.raises(EvidenceError, match="名称核验不一致"):
        load_and_validate_market_bundle(mismatch, _calendar())

    placeholder = copy.deepcopy(base)
    placeholder["quotes"][0]["name"] = "?"
    with pytest.raises(EvidenceError, match="占位"):
        load_and_validate_market_bundle(placeholder, _calendar())

    nan_quote = copy.deepcopy(base)
    nan_quote["quotes"][0]["close"] = float("nan")
    with pytest.raises(EvidenceError, match="非有限"):
        load_and_validate_market_bundle(nan_quote, _calendar())


def test_rejects_naive_timestamp_and_mixed_citation() -> None:
    base = _load_bundle_dict()

    naive = copy.deepcopy(base)
    naive["anomalies"][0]["published_at"] = "2026-06-12T15:10:00"
    with pytest.raises(EvidenceError, match="时区"):
        load_and_validate_market_bundle(naive, _calendar())

    mixed_cite = copy.deepcopy(base)
    mixed_cite["citations"]["2"]["url"] = "https://example.invalid/should-not-exist"
    with pytest.raises(EvidenceError, match="不得混写"):
        load_and_validate_market_bundle(mixed_cite, _calendar())


def test_rejects_missing_independent_quote_for_anomaly() -> None:
    data = _load_bundle_dict()
    data["quotes"] = [q for q in data["quotes"] if q["code"] != "609001.SH"]
    with pytest.raises(EvidenceError, match="缺少同日独立核验行情"):
        load_and_validate_market_bundle(data, _calendar())
