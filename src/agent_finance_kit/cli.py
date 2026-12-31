"""Command-line entry point for the sanitized offline finance workflow."""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from .calendar import TradingCalendar, verify_target_date
from .delivery import (
    DeliveryCoordinator,
    LocalFileChannel,
    archive_and_verify_report,
    report_status,
)
from .errors import FinanceKitError
from .evidence import TZ_SHANGHAI, load_and_validate_market_bundle, parse_aware_datetime
from .governance import LocalFilePortfolioBackend, apply_governance_plan, evaluate_governance
from .models import FeedEvent, VideoAsset
from .review import assess_cycle_and_sentiment, render_review_markdown, verify_review_markdown
from .routing import classify_video_asset, route_event
from .sim_account import analyze_sim_session, load_sim_snapshot


def _default_demo_dir() -> Path:
    packaged = Path(__file__).resolve().parent / "demo_data"
    if packaged.is_dir():
        return packaged
    repo_fallback = Path(__file__).resolve().parents[2] / "examples" / "offline_demo"
    if repo_fallback.is_dir():
        return repo_fallback
    raise FileNotFoundError("未找到内置离线样例目录 demo_data 或 examples/offline_demo")


def _load_events_payload(path: Path) -> Dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"事件样例文件必须为 JSON 对象: {path}")
    return data


def _build_feed_event(raw: Dict[str, Any]) -> FeedEvent:
    return FeedEvent(
        event_key=str(raw["event_key"]),
        kind=str(raw["kind"]),
        title=str(raw["title"]),
        published_at=parse_aware_datetime(raw["published_at"], f"event[{raw['event_key']}].published_at"),
        fetched_at=parse_aware_datetime(raw["fetched_at"], f"event[{raw['event_key']}].fetched_at"),
        source_ref=str(raw["source_ref"]),
        payload=dict(raw.get("payload", {})),
    )


def _build_video_asset(raw: Dict[str, Any]) -> VideoAsset:
    return VideoAsset(
        asset_id=str(raw["asset_id"]),
        title=str(raw["title"]),
        authorized=bool(raw["authorized"]),
        authorization_basis=str(raw["authorization_basis"]),
        declared_mode=str(raw["declared_mode"]),
        declared_duration_sec=float(raw["declared_duration_sec"]),
        media_duration_sec=float(raw["media_duration_sec"]),
        subtitle_coverage_ratio=float(raw["subtitle_coverage_ratio"]),
        preview_authorized=bool(raw.get("preview_authorized", False)),
    )


def _run_demo(args: argparse.Namespace) -> Dict[str, Any]:
    demo_dir = Path(args.examples_dir) if args.examples_dir else _default_demo_dir()
    out_dir = Path(args.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    cal = TradingCalendar.from_file(demo_dir / "calendar.txt")
    bundle = load_and_validate_market_bundle(demo_dir / "market_bundle.json", cal)
    verify_target_date(bundle.trade_date, cal)

    portfolio_copy = out_dir / "portfolio_state.json"
    if not portfolio_copy.exists():
        shutil.copyfile(demo_dir / "portfolio_state.json", portfolio_copy)
    backend = LocalFilePortfolioBackend(portfolio_copy)
    current_groups = backend.snapshot()

    cycle = assess_cycle_and_sentiment(bundle)
    plan = evaluate_governance(bundle, current_groups)
    gov_preview = apply_governance_plan(plan, backend, mode="append", execute=False)

    sim_snap = load_sim_snapshot(demo_dir / "sim_account.json")
    sim_review = analyze_sim_session(sim_snap, bundle, cycle)

    md = render_review_markdown(bundle, cal, cycle, plan, sim_review)
    archive_dir = out_dir / "archive"
    archive_receipt = archive_and_verify_report(
        bundle.trade_date.isoformat(),
        md,
        archive_dir,
        source_uri="local://offline-demo/review",
        delivered_at=datetime(2026, 6, 12, 18, 30, tzinfo=TZ_SHANGHAI),
    )

    events_data = _load_events_payload(demo_dir / "events_feed.json")
    prior_receipts = list(events_data.get("prior_verified_receipts", []))
    coordinator = DeliveryCoordinator(
        state_dir=out_dir / "delivery_state",
        realtime_channel=LocalFileChannel(out_dir / "outbox_realtime", "realtime"),
        async_channel=LocalFileChannel(out_dir / "outbox_async", "async_reader"),
    )

    routing_results = []
    delivery_results = []
    for raw_ev in events_data.get("events", []):
        ev = _build_feed_event(raw_ev)
        decision = route_event(ev, prior_receipts)
        routing_results.append(asdict(decision))
        outcome = coordinator.deliver(
            ev.event_key,
            decision.channel,
            {"title": ev.title, "kind": ev.kind, "published_at": decision.published_at_cst},
            archive_ref=archive_receipt["report_path"],
        )
        delivery_results.append(asdict(outcome))

    video_results = [
        asdict(classify_video_asset(_build_video_asset(raw_v)))
        for raw_v in events_data.get("videos", [])
    ]

    (out_dir / "governance_preview.json").write_text(
        json.dumps({"plan": asdict(plan), "execution": asdict(gov_preview)}, ensure_ascii=False, indent=2, default=str) + "\n",
        encoding="utf-8",
    )
    (out_dir / "sim_review.json").write_text(
        json.dumps(asdict(sim_review), ensure_ascii=False, indent=2, default=str) + "\n",
        encoding="utf-8",
    )
    summary = {
        "mode": "offline_synthetic_demo",
        "trade_date": bundle.trade_date.isoformat(),
        "cycle_stage": cycle.cycle_stage,
        "excluded_st_count": len(plan.excluded_st),
        "governance_executed": gov_preview.executed,
        "report_status": archive_receipt["status"],
        "report_reused_existing": archive_receipt["reused_existing"],
        "report_path": archive_receipt["report_path"],
        "receipt_path": archive_receipt["receipt_path"],
        "routing": routing_results,
        "delivery": delivery_results,
        "videos": video_results,
    }
    (out_dir / "demo_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return summary


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="agent-finance-kit",
        description="脱敏、强校验、默认只读的 A 股复盘与自选治理离线工作流工具",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_demo = sub.add_parser("demo", help="运行完整的人工构造离线样例端到端流程")
    p_demo.add_argument("--output-dir", required=True, help="隔离输出目录")
    p_demo.add_argument("--examples-dir", help="自定义样例目录（默认内置离线样例）")

    p_cal = sub.add_parser("calendar", help="校验目标交易日")
    p_cal.add_argument("--calendar-file", required=True)
    p_cal.add_argument("--date", required=True)
    p_cal.add_argument("--target-date-file")

    p_rev = sub.add_parser("review", help="生成并归档八章复盘报告")
    p_rev.add_argument("--calendar-file", required=True)
    p_rev.add_argument("--bundle", required=True)
    p_rev.add_argument("--portfolio", required=True)
    p_rev.add_argument("--sim", required=True)
    p_rev.add_argument("--archive-dir", required=True)
    p_rev.add_argument("--revise", action="store_true")

    p_gov = sub.add_parser("govern", help="自选与题材治理（默认只读预览）")
    p_gov.add_argument("--calendar-file", required=True)
    p_gov.add_argument("--bundle", required=True)
    p_gov.add_argument("--portfolio", required=True)
    p_gov.add_argument("--mode", choices=("append", "replace"), default="append")
    p_gov.add_argument("--execute", action="store_true")
    p_gov.add_argument("--confirm-write", action="store_true")
    p_gov.add_argument("--backup-dir")

    p_sim = sub.add_parser("sim-review", help="模拟盘只读归因与 T+1 预案")
    p_sim.add_argument("--calendar-file", required=True)
    p_sim.add_argument("--bundle", required=True)
    p_sim.add_argument("--sim", required=True)

    p_rt = sub.add_parser("route", help="按原帖时间分流盘中实时/异步阅读事件")
    p_rt.add_argument("--events", required=True)
    p_rt.add_argument("--archive-dir")
    p_rt.add_argument("--strict-receipts", action="store_true")

    p_del = sub.add_parser("deliver", help="基于本地目录的投递或下游独立重试")
    p_del.add_argument("--state-dir", required=True)
    p_del.add_argument("--outbox-dir", required=True)
    p_del.add_argument("--retry-only", action="store_true")

    p_ver = sub.add_parser("verify-report", help="校验八章复盘报告格式与引用完整性")
    p_ver.add_argument("--report", required=True)
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "demo":
            result = _run_demo(args)
        elif args.command == "calendar":
            cal = TradingCalendar.from_file(args.calendar_file)
            target = verify_target_date(args.date, cal, target_date_file=args.target_date_file)
            result = {
                "trade_date": target.isoformat(),
                "prev_trade_date": cal.prev_trade_day(target).isoformat(),
                "next_trade_date": cal.next_trade_day(target).isoformat(),
                "verified": True,
            }
        elif args.command == "review":
            cal = TradingCalendar.from_file(args.calendar_file)
            bundle = load_and_validate_market_bundle(args.bundle, cal)
            backend = LocalFilePortfolioBackend(args.portfolio)
            cycle = assess_cycle_and_sentiment(bundle)
            plan = evaluate_governance(bundle, backend.snapshot())
            sim_review = analyze_sim_session(load_sim_snapshot(args.sim), bundle, cycle)
            md = render_review_markdown(bundle, cal, cycle, plan, sim_review)
            result = archive_and_verify_report(
                bundle.trade_date.isoformat(),
                md,
                args.archive_dir,
                source_uri=f"local://review/{bundle.trade_date.isoformat()}",
                revise=args.revise,
            )
        elif args.command == "govern":
            cal = TradingCalendar.from_file(args.calendar_file)
            bundle = load_and_validate_market_bundle(args.bundle, cal)
            backend = LocalFilePortfolioBackend(args.portfolio)
            plan = evaluate_governance(bundle, backend.snapshot())
            execution = apply_governance_plan(
                plan,
                backend,
                mode=args.mode,
                execute=args.execute,
                confirm_write=args.confirm_write,
                backup_dir=args.backup_dir,
            )
            result = {"plan": asdict(plan), "execution": asdict(execution)}
        elif args.command == "sim-review":
            cal = TradingCalendar.from_file(args.calendar_file)
            bundle = load_and_validate_market_bundle(args.bundle, cal)
            cycle = assess_cycle_and_sentiment(bundle)
            result = asdict(analyze_sim_session(load_sim_snapshot(args.sim), bundle, cycle))
        elif args.command == "route":
            data = _load_events_payload(Path(args.events))
            receipts: List[Dict[str, Any]] = list(data.get("prior_verified_receipts", []))
            if args.archive_dir:
                for p in sorted(Path(args.archive_dir).glob("????-??-??/report_delivery.json")):
                    receipts.append(report_status(p.parent.name, args.archive_dir))
            decisions = [
                asdict(route_event(_build_feed_event(ev), receipts, strict_receipts=args.strict_receipts))
                for ev in data.get("events", [])
            ]
            videos = [asdict(classify_video_asset(_build_video_asset(v))) for v in data.get("videos", [])]
            result = {"routing": decisions, "videos": videos}
        elif args.command == "deliver":
            coordinator = DeliveryCoordinator(
                state_dir=args.state_dir,
                realtime_channel=LocalFileChannel(Path(args.outbox_dir) / "realtime", "realtime"),
                async_channel=LocalFileChannel(Path(args.outbox_dir) / "async_reader", "async_reader"),
            )
            if args.retry_only:
                result = {"retried": [asdict(o) for o in coordinator.retry_downstream()]}
            else:
                raise FinanceKitError("deliver 命令当前请配合 --retry-only 使用，或运行 demo 体验完整投递链路")
        elif args.command == "verify-report":
            text = Path(args.report).read_text(encoding="utf-8")
            result = verify_review_markdown(text)
        else:
            raise FinanceKitError(f"未知命令: {args.command}")
    except (FinanceKitError, OSError, json.JSONDecodeError, KeyError, ValueError) as exc:
        print(json.dumps({"ok": False, "error_type": type(exc).__name__, "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1

    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
