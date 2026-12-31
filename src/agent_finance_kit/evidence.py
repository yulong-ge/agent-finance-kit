"""Evidence validation, ST normalization, anti-backfill, and citation checks."""

from __future__ import annotations

import json
import math
import re
import unicodedata
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Tuple

from .calendar import TradingCalendar, verify_target_date
from .errors import EvidenceError
from .models import (
    AnomalyRecord,
    AuthorNote,
    CitationDef,
    MarketBundle,
    OvernightItem,
    QuoteRecord,
    SourceMetadata,
)

TZ_SHANGHAI = timezone(timedelta(hours=8))

FORBIDDEN_DAILY_PROVIDERS = frozenset(
    {
        "eastmoney_zt_pool",
        "eastmoney_limit_up_pool",
        "eastmoney_closing_limit_up_pool",
        "东财收盘涨停池",
        "东财涨停池",
    }
)

PLACEHOLDER_NAMES = frozenset({"?", "？", "--", "-", "N/A", "NA", "TBD", "UNKNOWN", "未知", "占位", "NULL", "NONE"})
_STOCK_CODE_RE = re.compile(r"^\d{6}\.(SH|SZ|BJ)$")
_ST_PREFIX_RE = re.compile(r"^(?:\*?S\*?T|S\*?ST|S\*?PT|\*?PT)")


def is_st_name(name: str) -> bool:
    """Detect ST, *ST, SST, S*ST and full-width/spaced variants via NFKC normalization."""
    if not isinstance(name, str):
        return False
    normalized = unicodedata.normalize("NFKC", name)
    compact = re.sub(r"\s+", "", normalized).upper()
    if not compact:
        return False
    return bool(_ST_PREFIX_RE.match(compact))


def validate_stock_code(code: str) -> str:
    if not isinstance(code, str):
        raise EvidenceError(f"证券代码必须为字符串，收到 {type(code).__name__}")
    normalized = code.strip().upper()
    if not _STOCK_CODE_RE.fullmatch(normalized):
        raise EvidenceError(f"证券代码格式无效，期望 6位数字.(SH|SZ|BJ): {code!r}")
    return normalized


def validate_stock_name(name: Any, context: str) -> str:
    if not isinstance(name, str):
        raise EvidenceError(f"{context}: 股票名称必须为字符串")
    cleaned = name.strip()
    if not cleaned or cleaned.upper() in PLACEHOLDER_NAMES:
        raise EvidenceError(f"{context}: 股票名称缺失或为占位值 {name!r}")
    return cleaned


def parse_aware_datetime(raw: Any, field_name: str) -> datetime:
    if not isinstance(raw, str) or not raw.strip():
        raise EvidenceError(f"{field_name}: 缺少有效时间字符串")
    try:
        dt = datetime.fromisoformat(raw.strip())
    except ValueError as exc:
        raise EvidenceError(f"{field_name}: 无效 ISO 时间格式 {raw!r}") from exc
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise EvidenceError(f"{field_name}: 时间必须包含显式时区偏移，拒绝 naive 时间 {raw!r}")
    return dt


def _require_iso_date(raw: Any, field_name: str) -> date:
    if not isinstance(raw, str):
        raise EvidenceError(f"{field_name}: 缺少有效 ISO 日期")
    text = raw.strip()
    try:
        parsed = date.fromisoformat(text)
    except ValueError as exc:
        raise EvidenceError(f"{field_name}: 无效 ISO 日期 {raw!r}") from exc
    if parsed.isoformat() != text:
        raise EvidenceError(f"{field_name}: 日期格式必须为 YYYY-MM-DD，收到 {raw!r}")
    return parsed


def _require_finite_float(raw: Any, field_name: str) -> float:
    if isinstance(raw, bool) or raw is None:
        raise EvidenceError(f"{field_name}: 缺失必需数值")
    try:
        val = float(raw)
    except (TypeError, ValueError) as exc:
        raise EvidenceError(f"{field_name}: 非有效数值 {raw!r}") from exc
    if not math.isfinite(val):
        raise EvidenceError(f"{field_name}: 数值非有限 ({raw!r})")
    return val


def _require_non_empty_str(raw: Any, field_name: str) -> str:
    if not isinstance(raw, str) or not raw.strip():
        raise EvidenceError(f"{field_name}: 缺少必需非空文本")
    return raw.strip()


def _parse_source(raw: Any, expected_role: str, trade_date: date) -> SourceMetadata:
    if not isinstance(raw, Mapping):
        raise EvidenceError(f"{expected_role}: 数据源元信息必须为对象")
    name = _require_non_empty_str(raw.get("name"), f"{expected_role}.name")
    provider = _require_non_empty_str(raw.get("provider"), f"{expected_role}.provider")
    role = _require_non_empty_str(raw.get("role"), f"{expected_role}.role")
    if role != expected_role:
        raise EvidenceError(f"{expected_role}.role 期望 {expected_role!r}，收到 {role!r}")

    normalized_provider = provider.casefold()
    if normalized_provider in FORBIDDEN_DAILY_PROVIDERS or name.casefold() in FORBIDDEN_DAILY_PROVIDERS:
        raise EvidenceError(f"{expected_role}: 日常复盘禁止依赖东财收盘涨停池 ({provider})")

    src_date = _require_iso_date(raw.get("trade_date"), f"{expected_role}.trade_date")
    if src_date != trade_date:
        raise EvidenceError(
            f"{expected_role}.trade_date={src_date.isoformat()} 与目标交易日 {trade_date.isoformat()} 不一致"
        )
    published_at = parse_aware_datetime(raw.get("published_at"), f"{expected_role}.published_at")
    if published_at.astimezone(TZ_SHANGHAI).date() > trade_date:
        raise EvidenceError(
            f"{expected_role}.published_at 晚于目标交易日 {trade_date.isoformat()}，禁止跨日回填"
        )
    url_raw = raw.get("url")
    url: Optional[str] = None
    if url_raw is not None:
        if not isinstance(url_raw, str) or not url_raw.startswith(("https://", "http://")):
            raise EvidenceError(f"{expected_role}.url 格式无效: {url_raw!r}")
        url = url_raw.strip()
    return SourceMetadata(
        name=name,
        provider=provider,
        role=role,
        trade_date=src_date,
        published_at=published_at,
        url=url,
    )


def _parse_citations(raw: Any) -> Dict[str, CitationDef]:
    if raw is None:
        raise EvidenceError("缺少必需字段 citations")
    if not isinstance(raw, Mapping):
        raise EvidenceError("citations 必须为对象")
    out: Dict[str, CitationDef] = {}
    for key, entry in raw.items():
        num = str(key).strip()
        if not num.isdigit() or int(num) <= 0:
            raise EvidenceError(f"引用编号无效: {key!r}")
        if not isinstance(entry, Mapping):
            raise EvidenceError(f"引用 [{num}] 必须为对象")
        label = _require_non_empty_str(entry.get("label"), f"citations[{num}].label")
        kind = _require_non_empty_str(entry.get("kind"), f"citations[{num}].kind")
        url_raw = entry.get("url")
        if kind == "web":
            if not isinstance(url_raw, str) or not url_raw.startswith("https://"):
                raise EvidenceError(f"网页引用 [{num}] 必须提供 https:// URL")
            url = url_raw.strip()
        elif kind == "local":
            if url_raw is not None:
                raise EvidenceError(f"本地引用 [{num}] 不得混写 URL，应置为 null")
            url = None
        else:
            raise EvidenceError(f"引用 [{num}] kind 无效: {kind!r}（仅支持 web 或 local）")
        out[num] = CitationDef(number=num, label=label, kind=kind, url=url)
    return out


def load_and_validate_market_bundle(
    source: Path | str | Mapping[str, Any],
    calendar: TradingCalendar,
    *,
    expected_trade_date: Optional[date | str] = None,
) -> MarketBundle:
    """Load and strictly validate a market evidence bundle against calendar and traceability invariants."""
    if isinstance(source, Mapping):
        data: Mapping[str, Any] = source
    else:
        bundle_path = Path(source)
        if not bundle_path.is_file():
            raise EvidenceError(f"行情证据文件不存在: {bundle_path}")
        try:
            loaded = json.loads(bundle_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise EvidenceError(f"无法解析行情证据文件 {bundle_path}: {exc}") from exc
        if not isinstance(loaded, dict):
            raise EvidenceError(f"行情证据根节点必须为 JSON 对象: {bundle_path}")
        data = loaded

    trade_date = _require_iso_date(data.get("trade_date"), "trade_date")
    verify_target_date(trade_date, calendar)
    if expected_trade_date is not None:
        exp = _require_iso_date(expected_trade_date, "expected_trade_date") if isinstance(expected_trade_date, str) else expected_trade_date
        if trade_date != exp:
            raise EvidenceError(
                f"证据包交易日 {trade_date.isoformat()} 与目标交易日 {exp.isoformat()} 不一致"
            )
    prev_trade_date = calendar.prev_trade_day(trade_date)

    primary = _parse_source(data.get("primary_anomaly_source"), "primary_anomaly", trade_date)
    verifier = _parse_source(data.get("independent_verification_source"), "independent_verification", trade_date)
    if primary.provider.casefold() == verifier.provider.casefold():
        raise EvidenceError("异动主源与同日独立核验源不能是同一 provider")

    raw_quotes = data.get("quotes")
    if not isinstance(raw_quotes, list) or not raw_quotes:
        raise EvidenceError("缺少必需的非空 quotes 行情核验列表")

    quotes: Dict[str, QuoteRecord] = {}
    excluded_st: List[Dict[str, str]] = []
    for idx, row in enumerate(raw_quotes):
        ctx = f"quotes[{idx}]"
        if not isinstance(row, Mapping):
            raise EvidenceError(f"{ctx} 必须为对象")
        code = validate_stock_code(row.get("code"))
        name = validate_stock_name(row.get("name"), ctx)
        q_date = _require_iso_date(row.get("trade_date"), f"{ctx}.trade_date")
        if q_date != trade_date:
            raise EvidenceError(f"{ctx}: 行情日期 {q_date.isoformat()} 与 {trade_date.isoformat()} 不一致")
        pub_at = parse_aware_datetime(row.get("published_at"), f"{ctx}.published_at")
        if pub_at.astimezone(TZ_SHANGHAI).date() > trade_date:
            raise EvidenceError(f"{ctx}: 行情时间晚于目标交易日 {trade_date.isoformat()}，禁止跨日回填")
        if code in quotes:
            raise EvidenceError(f"{ctx}: 重复的独立核验行情代码 {code}")
        rec = QuoteRecord(
            code=code,
            name=name,
            trade_date=q_date,
            open_price=_require_finite_float(row.get("open"), f"{ctx}.open"),
            high_price=_require_finite_float(row.get("high"), f"{ctx}.high"),
            low_price=_require_finite_float(row.get("low"), f"{ctx}.low"),
            close_price=_require_finite_float(row.get("close"), f"{ctx}.close"),
            prev_close=_require_finite_float(row.get("prev_close"), f"{ctx}.prev_close"),
            pct_change=_require_finite_float(row.get("pct_change"), f"{ctx}.pct_change"),
            volume=_require_finite_float(row.get("volume"), f"{ctx}.volume"),
            amount=_require_finite_float(row.get("amount"), f"{ctx}.amount"),
            is_limit_up=bool(row.get("is_limit_up", False)),
            is_limit_down=bool(row.get("is_limit_down", False)),
            published_at=pub_at,
            source_name=_require_non_empty_str(row.get("source_name", verifier.name), f"{ctx}.source_name"),
        )
        if rec.low_price > rec.high_price or rec.prev_close <= 0:
            raise EvidenceError(f"{ctx}: OHLC 价格约束异常 ({code})")
        if is_st_name(name):
            excluded_st.append({"code": code, "name": name, "origin": "quotes"})
        quotes[code] = rec

    raw_anomalies = data.get("anomalies")
    if not isinstance(raw_anomalies, list) or not raw_anomalies:
        raise EvidenceError("缺少必需的非空 anomalies 异动主源列表")

    anomalies: List[AnomalyRecord] = []
    seen_anomaly_keys: set[Tuple[str, str]] = set()
    for idx, row in enumerate(raw_anomalies):
        ctx = f"anomalies[{idx}]"
        if not isinstance(row, Mapping):
            raise EvidenceError(f"{ctx} 必须为对象")
        code = validate_stock_code(row.get("code"))
        name = validate_stock_name(row.get("name"), ctx)
        theme = _require_non_empty_str(row.get("theme"), f"{ctx}.theme")
        pub_at = parse_aware_datetime(row.get("published_at"), f"{ctx}.published_at")
        if pub_at.astimezone(TZ_SHANGHAI).date() > trade_date:
            raise EvidenceError(f"{ctx}: 异动发布时间晚于目标交易日 {trade_date.isoformat()}，禁止跨日回填")

        # Require independent same-day quote verification and exact name consistency.
        quote = quotes.get(code)
        if quote is None:
            raise EvidenceError(f"{ctx}: 异动标的 {code} ({name}) 缺少同日独立核验行情")
        if quote.name != name:
            raise EvidenceError(
                f"{ctx}: 名称核验不一致 ({code}): 主源={name!r}, 独立核验源={quote.name!r}"
            )
        boards = row.get("consecutive_boards", 0)
        if isinstance(boards, bool) or not isinstance(boards, int) or boards < 0:
            raise EvidenceError(f"{ctx}.consecutive_boards 必须为非负整数")
        key = (code, theme)
        if key in seen_anomaly_keys:
            raise EvidenceError(f"{ctx}: 重复的异动记录 {code} @ {theme}")
        seen_anomaly_keys.add(key)
        if is_st_name(name):
            excluded_st.append({"code": code, "name": name, "origin": f"anomaly:{theme}"})
        anomalies.append(
            AnomalyRecord(
                code=code,
                name=name,
                theme=theme,
                consecutive_boards=boards,
                board_label=_require_non_empty_str(row.get("board_label", f"{boards}B" if boards else "趋势异动"), f"{ctx}.board_label"),
                is_limit_up=bool(row.get("is_limit_up", False)),
                is_limit_down=bool(row.get("is_limit_down", False)),
                is_broken_board=bool(row.get("is_broken_board", False)),
                expound=_require_non_empty_str(row.get("expound"), f"{ctx}.expound"),
                published_at=pub_at,
                source_name=_require_non_empty_str(row.get("source_name", primary.name), f"{ctx}.source_name"),
                leader_candidate=bool(row.get("leader_candidate", False)),
                offense_candidate=bool(row.get("offense_candidate", False)),
            )
        )

    raw_prev_counts = data.get("prev_day_board_counts")
    if not isinstance(raw_prev_counts, Mapping):
        raise EvidenceError("缺少必需字段 prev_day_board_counts")
    prev_day_board_counts: Dict[str, int] = {}
    for k, v in raw_prev_counts.items():
        if isinstance(v, bool) or not isinstance(v, int) or v < 0:
            raise EvidenceError(f"prev_day_board_counts[{k!r}] 必须为非负整数")
        prev_day_board_counts[str(k)] = v

    market_summary = data.get("market_summary")
    if not isinstance(market_summary, Mapping):
        raise EvidenceError("缺少必需字段 market_summary")
    for req_key in ("turnover_yi", "up_count", "down_count", "limit_up_count", "limit_down_count"):
        if req_key not in market_summary:
            raise EvidenceError(f"market_summary 缺少必需字段 {req_key}")
        _require_finite_float(market_summary[req_key], f"market_summary.{req_key}")

    raw_notes = data.get("author_notes", [])
    if not isinstance(raw_notes, list):
        raise EvidenceError("author_notes 必须为列表")
    author_notes: List[AuthorNote] = []
    for idx, row in enumerate(raw_notes):
        ctx = f"author_notes[{idx}]"
        if not isinstance(row, Mapping):
            raise EvidenceError(f"{ctx} 必须为对象")
        pub_at = parse_aware_datetime(row.get("published_at"), f"{ctx}.published_at")
        is_t_fact = bool(row.get("is_t_day_fact", True))
        if is_t_fact and pub_at.astimezone(TZ_SHANGHAI).date() > trade_date:
            raise EvidenceError(
                f"{ctx}: 晚于 {trade_date.isoformat()} 的观点不得标记为 T 日盘中事实（禁止跨日回填）"
            )
        tickers = tuple(validate_stock_code(c) for c in row.get("tickers", []))
        author_notes.append(
            AuthorNote(
                author=_require_non_empty_str(row.get("author"), f"{ctx}.author"),
                summary=_require_non_empty_str(row.get("summary"), f"{ctx}.summary"),
                next_day_plan=_require_non_empty_str(row.get("next_day_plan"), f"{ctx}.next_day_plan"),
                tickers=tickers,
                published_at=pub_at,
                source_ref=_require_non_empty_str(row.get("source_ref"), f"{ctx}.source_ref"),
                is_t_day_fact=is_t_fact,
                is_public_position=bool(row.get("is_public_position", False)),
            )
        )

    raw_overnight = data.get("overnight_items", [])
    if not isinstance(raw_overnight, list):
        raise EvidenceError("overnight_items 必须为列表")
    overnight_items: List[OvernightItem] = []
    for idx, row in enumerate(raw_overnight):
        ctx = f"overnight_items[{idx}]"
        if not isinstance(row, Mapping):
            raise EvidenceError(f"{ctx} 必须为对象")
        status = _require_non_empty_str(row.get("session_status"), f"{ctx}.session_status")
        if status not in {"intraday", "closed"}:
            raise EvidenceError(f"{ctx}.session_status 必须为 intraday 或 closed")
        overnight_items.append(
            OvernightItem(
                market=_require_non_empty_str(row.get("market"), f"{ctx}.market"),
                summary=_require_non_empty_str(row.get("summary"), f"{ctx}.summary"),
                as_of=parse_aware_datetime(row.get("as_of"), f"{ctx}.as_of"),
                session_status=status,
                source_ref=_require_non_empty_str(row.get("source_ref"), f"{ctx}.source_ref"),
            )
        )

    citations = _parse_citations(data.get("citations"))
    watchlist_candidates = tuple(validate_stock_code(c) for c in data.get("watchlist_candidates", []))

    return MarketBundle(
        trade_date=trade_date,
        prev_trade_date=prev_trade_date,
        primary_anomaly_source=primary,
        independent_verification_source=verifier,
        anomalies=tuple(anomalies),
        quotes=quotes,
        prev_day_board_counts=prev_day_board_counts,
        market_summary=dict(market_summary),
        author_notes=tuple(author_notes),
        overnight_items=tuple(overnight_items),
        citations=citations,
        excluded_st_records=tuple(excluded_st),
        watchlist_candidates=watchlist_candidates,
        is_synthetic=bool(data.get("is_synthetic", False)),
    )
