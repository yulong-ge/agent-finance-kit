"""Typed immutable data models shared across workflow modules."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Dict, List, Optional, Tuple


@dataclass(frozen=True)
class SourceMetadata:
    name: str
    provider: str
    role: str
    trade_date: date
    published_at: datetime
    url: Optional[str] = None


@dataclass(frozen=True)
class AnomalyRecord:
    code: str
    name: str
    theme: str
    consecutive_boards: int
    board_label: str
    is_limit_up: bool
    is_limit_down: bool
    is_broken_board: bool
    expound: str
    published_at: datetime
    source_name: str
    leader_candidate: bool = False
    offense_candidate: bool = False


@dataclass(frozen=True)
class QuoteRecord:
    code: str
    name: str
    trade_date: date
    open_price: float
    high_price: float
    low_price: float
    close_price: float
    prev_close: float
    pct_change: float
    volume: float
    amount: float
    is_limit_up: bool
    is_limit_down: bool
    published_at: datetime
    source_name: str


@dataclass(frozen=True)
class AuthorNote:
    author: str
    summary: str
    next_day_plan: str
    tickers: Tuple[str, ...]
    published_at: datetime
    source_ref: str
    is_t_day_fact: bool = True
    is_public_position: bool = False


@dataclass(frozen=True)
class OvernightItem:
    market: str
    summary: str
    as_of: datetime
    session_status: str  # "intraday" | "closed"
    source_ref: str


@dataclass(frozen=True)
class CitationDef:
    number: str
    label: str
    kind: str  # "web" | "local"
    url: Optional[str] = None


@dataclass(frozen=True)
class MarketBundle:
    trade_date: date
    prev_trade_date: date
    primary_anomaly_source: SourceMetadata
    independent_verification_source: SourceMetadata
    anomalies: Tuple[AnomalyRecord, ...]
    quotes: Dict[str, QuoteRecord]
    prev_day_board_counts: Dict[str, int]
    market_summary: Dict[str, Any]
    author_notes: Tuple[AuthorNote, ...]
    overnight_items: Tuple[OvernightItem, ...]
    citations: Dict[str, CitationDef]
    excluded_st_records: Tuple[Dict[str, str], ...] = ()
    watchlist_candidates: Tuple[str, ...] = ()
    is_synthetic: bool = False


@dataclass(frozen=True)
class GroupActionItem:
    code: str
    name: str
    reason: str
    destination: Optional[str] = None


@dataclass(frozen=True)
class GroupDecision:
    group_name: str
    group_type: str  # "benchmark" | "offense" | "theme" | "watchlist" | "protected"
    protection_mode: Optional[str]  # None | "skip_all" | "readonly_status_only"
    current: Tuple[Dict[str, Any], ...]
    proposed_add: Tuple[GroupActionItem, ...]
    proposed_remove: Tuple[GroupActionItem, ...]
    retained_or_pending: Tuple[GroupActionItem, ...]
    notes: str = ""


@dataclass(frozen=True)
class GovernancePlan:
    trade_date: date
    decisions: Tuple[GroupDecision, ...]
    excluded_st: Tuple[Dict[str, str], ...]
    selfstock_count: int
    selfstock_limit: int
    selfstock_trim_candidates: Tuple[GroupActionItem, ...]
    seven_pane_layout: Tuple[str, ...]


@dataclass(frozen=True)
class GovernanceExecutionResult:
    mode: str
    executed: bool
    backup_path: Optional[str]
    modified_groups: Tuple[str, ...]
    added: Dict[str, Tuple[str, ...]]
    removed: Dict[str, Tuple[str, ...]]
    verified: bool


@dataclass(frozen=True)
class SimFunds:
    total_assets: float
    market_value: float
    available_cash: float
    frozen_cash: float
    total_pnl: float


@dataclass(frozen=True)
class SimHolding:
    code: str
    name: str
    shares: int
    available_shares: int
    cost_price: float
    market_price: float
    market_value: float
    pnl: float
    pnl_pct: float
    entry_date: str


@dataclass(frozen=True)
class SimEntrust:
    date: str
    time: str
    code: str
    name: str
    side: str
    status: str
    entrust_qty: int
    filled_qty: int
    entrust_price: float
    avg_fill_price: float
    contract_id: str


@dataclass(frozen=True)
class SimDeal:
    date: str
    time: str
    code: str
    name: str
    side: str
    qty: int
    price: float
    amount: float
    contract_id: str
    deal_id: str
    source: str  # "today" | "history"
    fee: float = 0.0
    stamp_tax: float = 0.0
    other_fee: float = 0.0
    net_amount: Optional[float] = None


@dataclass(frozen=True)
class SimSnapshot:
    account_type: str  # Must be "simulated_readonly"
    trade_date: date
    fetched_at: datetime
    funds: SimFunds
    holdings: Tuple[SimHolding, ...]
    today_entrusts: Tuple[SimEntrust, ...]
    today_deals: Tuple[SimDeal, ...]
    history_deals: Tuple[SimDeal, ...] = ()
    is_synthetic: bool = False


@dataclass(frozen=True)
class TradeAttribution:
    code: str
    name: str
    side: str
    status: str
    cycle_alignment: str
    discipline_check: str
    rule_diagnosis: str
    evidence_basis: str


@dataclass(frozen=True)
class HoldingT1Plan:
    code: str
    name: str
    strong_open: str
    flat_open: str
    weak_open: str
    defense_level: str
    invalidation: str


@dataclass(frozen=True)
class SimReviewResult:
    trade_date: date
    separation_notice: str
    funds: SimFunds
    holdings: Tuple[SimHolding, ...]
    today_entrusts: Tuple[SimEntrust, ...]
    today_deals: Tuple[SimDeal, ...]
    attributions: Tuple[TradeAttribution, ...]
    improvement_checklist: Tuple[str, ...]
    holding_plans: Tuple[HoldingT1Plan, ...]
    ledger_deals_count: int
    ledger_entrusts_count: int


@dataclass(frozen=True)
class CycleAssessment:
    trade_date: date
    cycle_stage: str  # "冰点" | "修复" | "主升" | "退潮"
    evidences: Tuple[str, ...]
    max_boards: int
    board_counts: Dict[str, int]
    promotion_rate_label: str
    promotion_numerator: int
    promotion_denominator: int
    negative_feedback_count: int
    negative_feedback_boundary: str
    main_theme: str
    money_effect_stage: str  # "早期" | "中期" | "末期"
    allowed_tactics: Tuple[str, ...]
    forbidden_tactics: Tuple[str, ...]
    position_stance: str
    top_directions: Tuple[str, ...]
    high_board_stocks: Tuple[Dict[str, Any], ...]


@dataclass(frozen=True)
class ReviewGenerationResult:
    trade_date: date
    report_path: str
    receipt_path: str
    reused_existing: bool
    report_sha256: str
    verification: Dict[str, Any]


@dataclass(frozen=True)
class FeedEvent:
    event_key: str
    kind: str  # "dynamic" | "daily_review" | "post_market_video" | "teaching_video"
    title: str
    published_at: datetime
    fetched_at: datetime
    source_ref: str
    payload: Dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class RouteDecision:
    event_key: str
    kind: str
    channel: str  # "realtime" | "async_reader"
    reason: str
    published_at_cst: str
    matched_receipt_date: Optional[str] = None


@dataclass(frozen=True)
class VideoAsset:
    asset_id: str
    title: str
    authorized: bool
    authorization_basis: str
    declared_mode: str  # "full" | "full_subtitle" | "authorized_preview"
    declared_duration_sec: float
    media_duration_sec: float
    subtitle_coverage_ratio: float
    preview_authorized: bool = False


@dataclass(frozen=True)
class VideoClassification:
    asset_id: str
    mode: str
    is_complete: bool
    media_coverage_ratio: float
    subtitle_coverage_ratio: float
    incomplete_notice: Optional[str]


@dataclass(frozen=True)
class DeliveryOutcome:
    event_key: str
    trace: str
    channel: str
    status: str  # "verified" | "unchanged" | "failed"
    attempts: int
    fingerprint: str
    archive_ref: Optional[str] = None
    error: Optional[str] = None
