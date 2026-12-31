from __future__ import annotations

import json
from pathlib import Path

import pytest

from agent_finance_kit import (
    AuthorizationError,
    GovernanceError,
    LocalFilePortfolioBackend,
    TradingCalendar,
    apply_governance_plan,
    evaluate_governance,
    is_st_name,
    load_and_validate_market_bundle,
)

DEMO_DIR = Path(__file__).resolve().parents[1] / "examples" / "offline_demo"


def _load_demo():
    cal = TradingCalendar.from_file(DEMO_DIR / "calendar.txt")
    bundle = load_and_validate_market_bundle(DEMO_DIR / "market_bundle.json", cal)
    groups = json.loads((DEMO_DIR / "portfolio_state.json").read_text(encoding="utf-8"))["groups"]
    return bundle, groups


@pytest.mark.parametrize(
    "name,expected",
    [
        ("ST样例", True),
        ("*ST样例", True),
        ("SST样例", True),
        ("S*ST样例", True),
        ("ＳＴ样例", True),
        ("＊ＳＴ样例", True),
        ("＊ST样例", True),
        ("*ＳＴ样例", True),
        ("Ｓ＊ＳＴ样例", True),
        ("st 样例", True),
        ("示例算力", False),
        ("示例机器人", False),
        ("示例电网", False),
    ],
)
def test_is_st_name_matrix(name: str, expected: bool) -> None:
    assert is_st_name(name) is expected


def test_governance_st_exclusion_3b_coverage_and_mutual_exclusivity() -> None:
    bundle, groups = _load_demo()
    plan = evaluate_governance(bundle, groups)
    by_name = {d.group_name: d for d in plan.decisions}

    bull = by_name["多头风标"]
    bear = by_name["空头风标"]

    bull_add_codes = {x.code for x in bull.proposed_add}
    bull_rem_codes = {x.code for x in bull.proposed_remove}
    bear_add_codes = {x.code for x in bear.proposed_add}
    bear_rem_codes = {x.code for x in bear.proposed_remove}

    # Non-ST 3B/4B covered; ST 3B excluded.
    assert {"609001.SH", "309002.SZ"} <= bull_add_codes
    assert "009008.SZ" not in bull_add_codes
    assert "609009.SH" not in bear_add_codes
    assert {x["code"] for x in plan.excluded_st} >= {"009008.SZ", "609009.SH"}

    # Bull -> Bear migration for limit-down 009003.SZ guarantees mutual exclusivity.
    assert "009003.SZ" in bull_rem_codes
    assert "009003.SZ" in bear_add_codes
    projected_bull = ({x["code"] for x in bull.current} - bull_rem_codes) | bull_add_codes
    projected_bear = ({x["code"] for x in bear.current} - bear_rem_codes) | bear_add_codes
    assert projected_bull.isdisjoint(projected_bear)
    assert "689004.SH" in bear_rem_codes

    # Theme bidirectional diff checks.
    comp = by_name["算力"]
    assert {x.code for x in comp.proposed_add} == {"009005.SZ"}
    assert {x.code for x in comp.proposed_remove} == {"609007.SH"}

    # Protected groups.
    assert by_name["波段"].protection_mode == "skip_all"
    assert not by_name["波段"].proposed_add and not by_name["波段"].proposed_remove
    assert by_name["识别度抱团"].protection_mode == "readonly_status_only"
    assert len(by_name["识别度抱团"].current) == 2
    assert not by_name["识别度抱团"].proposed_add and not by_name["识别度抱团"].proposed_remove


def test_watchlist_trim_candidates_trigger_at_threshold() -> None:
    bundle, groups = _load_demo()
    groups = dict(groups)
    groups["我的自选"] = ["609007.SH", "689004.SH", "920901.BJ"]
    plan = evaluate_governance(bundle, groups, selfstock_limit=5, selfstock_trim_threshold=3)
    assert plan.selfstock_count == 3
    assert plan.selfstock_trim_candidates
    assert plan.selfstock_trim_candidates[0].code == "609007.SH"


def test_preview_default_and_guarded_append_vs_replace(tmp_path: Path) -> None:
    bundle, groups = _load_demo()
    state_path = tmp_path / "portfolio.json"
    state_path.write_text(json.dumps({"groups": groups}, ensure_ascii=False), encoding="utf-8")
    before_bytes = state_path.read_bytes()
    backend = LocalFilePortfolioBackend(state_path)
    plan = evaluate_governance(bundle, backend.snapshot())

    # Default read-only preview leaves state untouched.
    preview = apply_governance_plan(plan, backend, mode="append")
    assert preview.executed is False
    assert state_path.read_bytes() == before_bytes

    # Missing confirm_write or backup_dir fails fast.
    with pytest.raises(AuthorizationError):
        apply_governance_plan(plan, backend, execute=True, confirm_write=False, backup_dir=tmp_path / "bk")
    with pytest.raises(AuthorizationError):
        apply_governance_plan(plan, backend, execute=True, confirm_write=True, backup_dir=None)
    with pytest.raises(AuthorizationError):
        apply_governance_plan(
            plan, backend, execute=True, confirm_write=True, backup_dir=tmp_path / "bk", approved_groups={"波段"}
        )

    # Append mode adds only and does NOT remove 009003.SZ from 多头风标.
    res_append = apply_governance_plan(
        plan, backend, mode="append", execute=True, confirm_write=True, backup_dir=tmp_path / "bk_append"
    )
    assert res_append.verified is True
    assert res_append.backup_path and Path(res_append.backup_path).is_file()
    after_append = backend.snapshot()
    assert "009003.SZ" in after_append["多头风标"]
    assert "609001.SH" in after_append["多头风标"]
    assert after_append["波段"] == groups["波段"]

    # Replace mode applies removals cleanly and maintains read-back integrity.
    res_replace = apply_governance_plan(
        plan, backend, mode="replace", execute=True, confirm_write=True, backup_dir=tmp_path / "bk_replace"
    )
    assert res_replace.verified is True
    after_replace = backend.snapshot()
    assert "009003.SZ" not in after_replace["多头风标"]
    assert "009003.SZ" in after_replace["空头风标"]
    assert after_replace["波段"] == groups["波段"]
    assert after_replace["识别度抱团"] == groups["识别度抱团"]


def test_readback_mismatch_raises_governance_error(tmp_path: Path) -> None:
    bundle, groups = _load_demo()
    plan = evaluate_governance(bundle, groups)

    class DriftingBackend:
        def __init__(self) -> None:
            self._data = {k: list(v) for k, v in groups.items()}

        def snapshot(self):
            return {k: list(v) for k, v in self._data.items()}

        def add_stock(self, group: str, code: str) -> None:
            # Drop the write silently to simulate remote drift.
            pass

        def remove_stock(self, group: str, code: str) -> None:
            pass

    with pytest.raises(GovernanceError, match="回读校验失败"):
        apply_governance_plan(
            plan,
            DriftingBackend(),
            mode="append",
            execute=True,
            confirm_write=True,
            backup_dir=tmp_path / "bk_drift",
        )
