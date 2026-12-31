from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from agent_finance_kit import (
    AuthorizationError,
    TradingCalendar,
    ValidationError,
    analyze_sim_session,
    archive_and_verify_report,
    assess_cycle_and_sentiment,
    evaluate_governance,
    load_and_validate_market_bundle,
    load_sim_snapshot,
    merge_deals,
    render_review_markdown,
    report_status,
    verify_review_markdown,
)
from agent_finance_kit.models import SimDeal

DEMO_DIR = Path(__file__).resolve().parents[1] / "examples" / "offline_demo"
TZ = timezone(timedelta(hours=8))


def _prepare():
    cal = TradingCalendar.from_file(DEMO_DIR / "calendar.txt")
    bundle = load_and_validate_market_bundle(DEMO_DIR / "market_bundle.json", cal)
    groups = json.loads((DEMO_DIR / "portfolio_state.json").read_text(encoding="utf-8"))["groups"]
    cycle = assess_cycle_and_sentiment(bundle)
    plan = evaluate_governance(bundle, groups)
    sim = load_sim_snapshot(DEMO_DIR / "sim_account.json")
    sim_review = analyze_sim_session(sim, bundle, cycle)
    return cal, bundle, cycle, plan, sim, sim_review


def test_cycle_excludes_st_and_generates_valid_eight_chapter_report(tmp_path: Path) -> None:
    cal, bundle, cycle, plan, _sim, sim_review = _prepare()
    assert cycle.max_boards == 4
    assert cycle.board_counts["3B"] == 1  # ST 3B excluded
    assert cycle.promotion_denominator == 16
    assert cycle.evidences

    md = render_review_markdown(bundle, cal, cycle, plan, sim_review)
    result = verify_review_markdown(md, expected_citations=bundle.citations)
    assert result["valid"] is True
    assert result["chapters"] == 8

    # Existing verified report priority & tamper detection.
    archive_dir = tmp_path / "archive"
    first = archive_and_verify_report(
        "2026-06-12", md, archive_dir, source_uri="local://test", delivered_at=datetime(2026, 6, 12, 18, 0, tzinfo=TZ)
    )
    assert first["reused_existing"] is False
    second = archive_and_verify_report(
        "2026-06-12", md + "\n# extra\n", archive_dir, source_uri="local://test"
    )
    assert second["reused_existing"] is True
    assert second["report_sha256"] == first["report_sha256"]

    Path(first["report_path"]).write_text(md + "\ntampered\n", encoding="utf-8")
    assert report_status("2026-06-12", archive_dir)["status"] == "changed"


def test_verify_review_markdown_rejects_bad_structure_and_citations() -> None:
    cal, bundle, cycle, plan, _sim, sim_review = _prepare()
    md = render_review_markdown(bundle, cal, cycle, plan, sim_review)

    with pytest.raises(ValidationError, match="章节标题"):
        verify_review_markdown(md.replace("## 七、周期判断与赚钱效应", "## 七、改错标题"))

    with pytest.raises(ValidationError, match="未定义引用角标"):
        verify_review_markdown(md.replace("[^1]", "[^99]", 1))

    with pytest.raises(ValidationError, match="落单半角星号"):
        verify_review_markdown(md.replace("允许手法", "允许 *手法"))

    with pytest.raises(ValidationError, match="混写"):
        verify_review_markdown(
            md.replace("[^1]: [示例异动主源公告页（占位域名）](https://example.invalid/anomaly/2026-06-12)",
                       "[^1]: [标题](https://example.invalid/a) 附加文字")
        )


def test_sim_account_readonly_guard_and_merge_deals_upgrade() -> None:
    raw = json.loads((DEMO_DIR / "sim_account.json").read_text(encoding="utf-8"))
    raw["account_type"] = "live"
    with pytest.raises(AuthorizationError):
        load_sim_snapshot(raw)

    today_row = SimDeal(
        date="2026-06-12", time="09:42:18", code="609001.SH", name="示例算力",
        side="买入", qty=2000, price=20.5, amount=41000.0,
        contract_id="E1", deal_id="D1", source="today",
    )
    history_row = SimDeal(
        date="2026-06-12", time="09:42:18", code="609001.SH", name="示例算力",
        side="买入", qty=2000, price=20.5, amount=41000.0,
        contract_id="E1", deal_id="D1", source="history",
        fee=5.0, stamp_tax=0.0, other_fee=0.4, net_amount=-41005.4,
    )
    upgraded = merge_deals([today_row], [history_row])
    assert len(upgraded) == 1 and upgraded[0].source == "history" and upgraded[0].net_amount == -41005.4
    no_downgrade = merge_deals([history_row], [today_row])
    assert len(no_downgrade) == 1 and no_downgrade[0].source == "history"


def test_sim_review_includes_isolation_attributions_and_t1_plan() -> None:
    _cal, _bundle, _cycle, _plan, _sim, sim_review = _prepare()
    assert "严格隔离" in sim_review.separation_notice
    assert len(sim_review.attributions) == 2
    assert len(sim_review.holding_plans) == 1
    assert sim_review.improvement_checklist
