"""Read-only simulated account snapshot validation, ledger merging, and attribution."""

from __future__ import annotations

import json
import math
from datetime import date
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from .errors import AuthorizationError, ValidationError
from .evidence import parse_aware_datetime, validate_stock_code, validate_stock_name
from .models import (
    CycleAssessment,
    HoldingT1Plan,
    MarketBundle,
    SimDeal,
    SimEntrust,
    SimFunds,
    SimHolding,
    SimReviewResult,
    SimSnapshot,
    TradeAttribution,
)

SEPARATION_NOTICE = (
    "本节仅记录只读模拟盘快照与逐笔归因，与用户实盘账户及外部公开作者观点严格隔离；"
    "工具不提供任何实盘或模拟盘下单接口。"
)


def _req_float(raw: Any, field: str) -> float:
    if isinstance(raw, bool) or raw is None:
        raise ValidationError(f"{field}: 缺失必需数值")
    try:
        val = float(raw)
    except (TypeError, ValueError) as exc:
        raise ValidationError(f"{field}: 无效数值 {raw!r}") from exc
    if not math.isfinite(val):
        raise ValidationError(f"{field}: 非有限数值 {raw!r}")
    return val


def _req_int(raw: Any, field: str) -> int:
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise ValidationError(f"{field}: 必须为整数，收到 {raw!r}")
    return raw


def _req_date(raw: Any, field: str) -> date:
    if not isinstance(raw, str):
        raise ValidationError(f"{field}: 必须为 YYYY-MM-DD")
    try:
        parsed = date.fromisoformat(raw.strip())
    except ValueError as exc:
        raise ValidationError(f"{field}: 无效日期 {raw!r}") from exc
    if parsed.isoformat() != raw.strip():
        raise ValidationError(f"{field}: 日期格式须为 YYYY-MM-DD，收到 {raw!r}")
    return parsed


def _parse_deal(raw: Mapping[str, Any], ctx: str) -> SimDeal:
    source = str(raw.get("source") or "").strip()
    if source not in {"today", "history"}:
        raise ValidationError(f"{ctx}.source 必须为 today 或 history，收到 {source!r}")
    net_raw = raw.get("net_amount")
    net_amount = _req_float(net_raw, f"{ctx}.net_amount") if net_raw is not None else None
    return SimDeal(
        date=_req_date(raw.get("date"), f"{ctx}.date").isoformat(),
        time=str(raw.get("time") or "").strip(),
        code=validate_stock_code(raw.get("code")),
        name=validate_stock_name(raw.get("name"), ctx),
        side=str(raw.get("side") or "").strip(),
        qty=_req_int(raw.get("qty"), f"{ctx}.qty"),
        price=_req_float(raw.get("price"), f"{ctx}.price"),
        amount=_req_float(raw.get("amount"), f"{ctx}.amount"),
        contract_id=str(raw.get("contract_id") or "").strip(),
        deal_id=str(raw.get("deal_id") or "").strip(),
        source=source,
        fee=_req_float(raw.get("fee", 0.0), f"{ctx}.fee"),
        stamp_tax=_req_float(raw.get("stamp_tax", 0.0), f"{ctx}.stamp_tax"),
        other_fee=_req_float(raw.get("other_fee", 0.0), f"{ctx}.other_fee"),
        net_amount=net_amount,
    )


def load_sim_snapshot(source: Path | str | Mapping[str, Any]) -> SimSnapshot:
    """Load and validate a strictly read-only simulated account snapshot."""
    if isinstance(source, Mapping):
        data = source
    else:
        path = Path(source)
        if not path.is_file():
            raise ValidationError(f"模拟盘快照文件不存在: {path}")
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ValidationError(f"模拟盘快照解析失败 {path}: {exc}") from exc
        if not isinstance(loaded, dict):
            raise ValidationError(f"模拟盘快照必须为 JSON 对象: {path}")
        data = loaded

    account_type = str(data.get("account_type") or "").strip()
    if account_type != "simulated_readonly":
        raise AuthorizationError(
            f"仅接受只读模拟盘快照（account_type='simulated_readonly'），拒绝 {account_type!r}"
        )

    trade_date = _req_date(data.get("trade_date"), "sim.trade_date")
    fetched_at = parse_aware_datetime(data.get("fetched_at"), "sim.fetched_at")

    raw_funds = data.get("funds")
    if not isinstance(raw_funds, Mapping):
        raise ValidationError("sim.funds 必须为对象")
    funds = SimFunds(
        total_assets=_req_float(raw_funds.get("total_assets"), "sim.funds.total_assets"),
        market_value=_req_float(raw_funds.get("market_value"), "sim.funds.market_value"),
        available_cash=_req_float(raw_funds.get("available_cash"), "sim.funds.available_cash"),
        frozen_cash=_req_float(raw_funds.get("frozen_cash"), "sim.funds.frozen_cash"),
        total_pnl=_req_float(raw_funds.get("total_pnl"), "sim.funds.total_pnl"),
    )

    holdings: List[SimHolding] = []
    for idx, row in enumerate(data.get("holdings", [])):
        ctx = f"sim.holdings[{idx}]"
        if not isinstance(row, Mapping):
            raise ValidationError(f"{ctx} 必须为对象")
        holdings.append(
            SimHolding(
                code=validate_stock_code(row.get("code")),
                name=validate_stock_name(row.get("name"), ctx),
                shares=_req_int(row.get("shares"), f"{ctx}.shares"),
                available_shares=_req_int(row.get("available_shares"), f"{ctx}.available_shares"),
                cost_price=_req_float(row.get("cost_price"), f"{ctx}.cost_price"),
                market_price=_req_float(row.get("market_price"), f"{ctx}.market_price"),
                market_value=_req_float(row.get("market_value"), f"{ctx}.market_value"),
                pnl=_req_float(row.get("pnl"), f"{ctx}.pnl"),
                pnl_pct=_req_float(row.get("pnl_pct"), f"{ctx}.pnl_pct"),
                entry_date=_req_date(row.get("entry_date"), f"{ctx}.entry_date").isoformat(),
            )
        )

    entrusts: List[SimEntrust] = []
    for idx, row in enumerate(data.get("today_entrusts", [])):
        ctx = f"sim.today_entrusts[{idx}]"
        if not isinstance(row, Mapping):
            raise ValidationError(f"{ctx} 必须为对象")
        entrusts.append(
            SimEntrust(
                date=_req_date(row.get("date"), f"{ctx}.date").isoformat(),
                time=str(row.get("time") or "").strip(),
                code=validate_stock_code(row.get("code")),
                name=validate_stock_name(row.get("name"), ctx),
                side=str(row.get("side") or "").strip(),
                status=str(row.get("status") or "").strip(),
                entrust_qty=_req_int(row.get("entrust_qty"), f"{ctx}.entrust_qty"),
                filled_qty=_req_int(row.get("filled_qty"), f"{ctx}.filled_qty"),
                entrust_price=_req_float(row.get("entrust_price"), f"{ctx}.entrust_price"),
                avg_fill_price=_req_float(row.get("avg_fill_price"), f"{ctx}.avg_fill_price"),
                contract_id=str(row.get("contract_id") or "").strip(),
            )
        )

    today_deals = tuple(
        _parse_deal(row, f"sim.today_deals[{idx}]")
        for idx, row in enumerate(data.get("today_deals", []))
    )
    history_deals = tuple(
        _parse_deal(row, f"sim.history_deals[{idx}]")
        for idx, row in enumerate(data.get("history_deals", []))
    )

    return SimSnapshot(
        account_type=account_type,
        trade_date=trade_date,
        fetched_at=fetched_at,
        funds=funds,
        holdings=tuple(holdings),
        today_entrusts=tuple(entrusts),
        today_deals=today_deals,
        history_deals=history_deals,
        is_synthetic=bool(data.get("is_synthetic", False)),
    )


def _deal_key(deal: SimDeal) -> Tuple[str, ...]:
    if deal.deal_id:
        return (deal.date, deal.deal_id)
    return (deal.date, deal.contract_id, deal.code, deal.side, str(deal.qty), f"{deal.price:.4f}")


def merge_deals(existing: Iterable[SimDeal], incoming: Iterable[SimDeal]) -> List[SimDeal]:
    """Merge deal records, upgrading intraday 'today' to settled 'history' and never downgrading."""
    merged: Dict[Tuple[str, ...], SimDeal] = {}
    for rec in existing:
        merged[_deal_key(rec)] = rec
    for rec in incoming:
        key = _deal_key(rec)
        cur = merged.get(key)
        if cur is None:
            merged[key] = rec
        elif cur.source == "history":
            continue
        else:
            merged[key] = rec
    return sorted(merged.values(), key=lambda r: (r.date, r.time, r.deal_id, r.contract_id))


def merge_entrusts(existing: Iterable[SimEntrust], incoming: Iterable[SimEntrust]) -> List[SimEntrust]:
    """Deduplicate entrust records by (date, contract_id)."""
    merged: Dict[Tuple[str, str], SimEntrust] = {}
    for rec in existing:
        merged[(rec.date, rec.contract_id)] = rec
    for rec in incoming:
        merged[(rec.date, rec.contract_id)] = rec
    return sorted(merged.values(), key=lambda r: (r.date, r.time, r.contract_id))


def analyze_sim_session(
    snapshot: SimSnapshot,
    bundle: MarketBundle,
    cycle: CycleAssessment,
    *,
    deals_ledger: Optional[Sequence[SimDeal]] = None,
    entrusts_ledger: Optional[Sequence[SimEntrust]] = None,
) -> SimReviewResult:
    """Produce per-trade attribution, improvement checklist, and T+1 risk plans."""
    if snapshot.trade_date != bundle.trade_date:
        raise ValidationError(
            f"模拟盘日期 {snapshot.trade_date.isoformat()} 与复盘交易日 {bundle.trade_date.isoformat()} 不一致"
        )

    merged_deals = merge_deals(deals_ledger or snapshot.history_deals, snapshot.today_deals)
    merged_entrusts = merge_entrusts(entrusts_ledger or (), snapshot.today_entrusts)

    attributions: List[TradeAttribution] = []
    improvements: List[str] = []

    if not snapshot.today_entrusts and not snapshot.today_deals:
        improvements.append(
            f"当日无委托与成交；当前周期为「{cycle.cycle_stage}」，保持空仓或观望需核对次日开盘验证信号后再行动。"
        )
    else:
        for ent in snapshot.today_entrusts:
            quote = bundle.quotes.get(ent.code)
            pct_str = f"{quote.pct_change:.2f}%" if quote is not None else "缺同日收盘价"
            if ent.filled_qty == 0 and "撤" in ent.status:
                align = "中性（已撤单未成交）"
                discipline = "合规止步"
                diagnosis = "未盲目追高成交，但需复盘挂单时是否偏离盘前预设买点。"
                improvements.append(f"{ent.name}({ent.code})：仅在预设分时承接位挂单，避免盘中脉冲临时挂高价后撤单。")
            elif "买" in ent.side:
                if cycle.cycle_stage in {"退潮", "冰点"}:
                    align = "逆周期风险"
                    discipline = "需核验仓位与止损"
                    diagnosis = f"在「{cycle.cycle_stage}」阶段执行买入，需确认是否具备独立节点与先手逻辑。"
                    improvements.append(f"{ent.name}({ent.code})：弱周期严格控制单票试错仓位并预设次日低开止损。")
                else:
                    align = "顺周期尝试"
                    discipline = "符合基础环境"
                    diagnosis = f"在「{cycle.cycle_stage}」阶段参与，收盘表现 {pct_str}。"
                    improvements.append(f"{ent.name}({ent.code})：次日以竞价量能与板块反馈决定去留，禁止无计划加仓。")
            else:
                align = "风控兑现/调整"
                discipline = "按计划核验"
                diagnosis = f"卖出委托状态「{ent.status}」，收盘 {pct_str}。"
                improvements.append(f"{ent.name}({ent.code})：核对是否触发预设兑现或止损条件。")

            attributions.append(
                TradeAttribution(
                    code=ent.code,
                    name=ent.name,
                    side=ent.side,
                    status=ent.status,
                    cycle_alignment=align,
                    discipline_check=discipline,
                    rule_diagnosis=diagnosis,
                    evidence_basis=f"模拟盘委托 {ent.contract_id} + 独立核验收盘 {pct_str}",
                )
            )

    holding_plans: List[HoldingT1Plan] = []
    for h in snapshot.holdings:
        quote = bundle.quotes.get(h.code)
        if quote is None:
            defense = f"{h.cost_price:.2f} 元（缺当日收盘价，暂以成本价参考）"
        else:
            defense = f"{quote.prev_close:.2f} 元（昨收）/ 当日低点 {quote.low_price:.2f} 元"
        holding_plans.append(
            HoldingT1Plan(
                code=h.code,
                name=h.name,
                strong_open="高开且换手充分、板块助攻同步：按分时均价线持有或分批兑现溢价。",
                flat_open="平开承接稳定：观察前 15 分钟量能与核心同伴强弱，不追高加仓。",
                weak_open="低开跌破关键防守位且反抽无力：优先减仓/退出，严禁弱市摊平。",
                defense_level=defense,
                invalidation=f"若跌破 {defense} 且板块同步走弱，次日计划失效并执行防守。",
            )
        )

    if not holding_plans:
        improvements.append("当前模拟盘空仓，次日仅在满足开盘确认信号且不触及禁区时考虑试错。")

    return SimReviewResult(
        trade_date=snapshot.trade_date,
        separation_notice=SEPARATION_NOTICE,
        funds=snapshot.funds,
        holdings=snapshot.holdings,
        today_entrusts=snapshot.today_entrusts,
        today_deals=snapshot.today_deals,
        attributions=tuple(attributions),
        improvement_checklist=tuple(dict.fromkeys(improvements)),
        holding_plans=tuple(holding_plans),
        ledger_deals_count=len(merged_deals),
        ledger_entrusts_count=len(merged_entrusts),
    )
