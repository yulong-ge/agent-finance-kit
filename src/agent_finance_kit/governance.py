"""Portfolio governance, ST exclusion, bull/bear mutual exclusivity, and guarded writes."""

from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Protocol, Sequence, Set, Tuple

from .errors import AuthorizationError, GovernanceError
from .evidence import is_st_name, validate_stock_code
from .models import (
    GovernanceExecutionResult,
    GovernancePlan,
    GroupActionItem,
    GroupDecision,
    MarketBundle,
)

BULL_GROUP = "多头风标"
BEAR_GROUP = "空头风标"
OFFENSE_GROUP = "今日进攻方向"
WATCHLIST_GROUP = "我的自选"

DEFAULT_PROTECTED_GROUPS: Dict[str, str] = {
    "波段": "skip_all",
    "识别度抱团": "readonly_status_only",
}

SEVEN_PANE_LAYOUT: Tuple[str, ...] = (
    "昨日首板",
    "昨日二板",
    "空头风标",
    "多头风标",
    "我的自选",
    "核心抱团",
    "今日进攻方向",
)


class PortfolioBackend(Protocol):
    def snapshot(self) -> Dict[str, List[str]]: ...
    def add_stock(self, group: str, code: str) -> None: ...
    def remove_stock(self, group: str, code: str) -> None: ...


class LocalFilePortfolioBackend:
    """Offline local-JSON portfolio backend with atomic writes and zero network access."""

    def __init__(self, state_path: Path | str) -> None:
        self._path = Path(state_path)

    @property
    def path(self) -> Path:
        return self._path

    def _load(self) -> Dict[str, List[str]]:
        if not self._path.is_file():
            raise GovernanceError(f"本地分组状态文件不存在: {self._path}")
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise GovernanceError(f"无法读取本地分组状态文件 {self._path}: {exc}") from exc
        if not isinstance(raw, dict):
            raise GovernanceError(f"分组状态文件必须为 JSON 对象: {self._path}")
        groups_obj = raw.get("groups", raw)
        if not isinstance(groups_obj, dict):
            raise GovernanceError(f"分组状态缺少 groups 对象: {self._path}")
        result: Dict[str, List[str]] = {}
        for gname, codes in groups_obj.items():
            if not isinstance(codes, list):
                raise GovernanceError(f"分组 {gname!r} 成员必须为列表")
            result[str(gname)] = [validate_stock_code(str(c)) for c in codes]
        return result

    def _save(self, groups: Dict[str, List[str]]) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"groups": {k: sorted(dict.fromkeys(v)) for k, v in groups.items()}}
        fd, tmp_name = tempfile.mkstemp(prefix=".portfolio_", suffix=".tmp", dir=str(self._path.parent))
        tmp_path = Path(tmp_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fp:
                json.dump(payload, fp, ensure_ascii=False, indent=2)
                fp.write("\n")
                fp.flush()
                os.fsync(fp.fileno())
            os.replace(tmp_path, self._path)
        finally:
            tmp_path.unlink(missing_ok=True)

    def snapshot(self) -> Dict[str, List[str]]:
        return {k: list(v) for k, v in self._load().items()}

    def add_stock(self, group: str, code: str) -> None:
        normalized = validate_stock_code(code)
        groups = self._load()
        members = groups.setdefault(group, [])
        if normalized not in members:
            members.append(normalized)
        self._save(groups)

    def remove_stock(self, group: str, code: str) -> None:
        normalized = validate_stock_code(code)
        groups = self._load()
        if group not in groups:
            raise GovernanceError(f"待移除分组不存在: {group}")
        groups[group] = [c for c in groups[group] if c != normalized]
        self._save(groups)


def _format_member_status(code: str, bundle: MarketBundle) -> Dict[str, Any]:
    quote = bundle.quotes.get(code)
    if quote is None:
        return {
            "code": code,
            "name": "待核验",
            "pct_change": None,
            "status": "缺少当日收盘行情",
        }
    status = "封涨停" if quote.is_limit_up else ("封跌停" if quote.is_limit_down else "正常收盘")
    return {
        "code": code,
        "name": quote.name,
        "pct_change": round(quote.pct_change, 2),
        "close": quote.close_price,
        "status": status,
    }


def _name_for(code: str, bundle: MarketBundle) -> str:
    quote = bundle.quotes.get(code)
    return quote.name if quote is not None else code


def _is_bear_signal(code: str, bundle: MarketBundle, anomaly_by_code: Mapping[str, List[Any]]) -> bool:
    quote = bundle.quotes.get(code)
    if quote is not None and (quote.is_limit_down or quote.pct_change <= -7.0):
        return True
    return any(a.is_limit_down for a in anomaly_by_code.get(code, []))


def evaluate_governance(
    bundle: MarketBundle,
    current_groups: Mapping[str, Sequence[str]],
    *,
    protected_groups: Optional[Mapping[str, str]] = None,
    selfstock_limit: int = 100,
    selfstock_trim_threshold: int = 95,
) -> GovernancePlan:
    """Compute four-column governance decisions with ST exclusion and bull/bear exclusivity."""
    if selfstock_limit <= 0 or selfstock_trim_threshold <= 0:
        raise GovernanceError("自选容量上限与精简阈值必须为正整数")

    protection = dict(DEFAULT_PROTECTED_GROUPS if protected_groups is None else protected_groups)
    normalized_groups: Dict[str, List[str]] = {
        str(gname): list(dict.fromkeys(validate_stock_code(c) for c in codes))
        for gname, codes in current_groups.items()
    }

    excluded_st_map: Dict[Tuple[str, str], Dict[str, str]] = {}
    for entry in bundle.excluded_st_records:
        excluded_st_map[(entry["code"], entry["origin"])] = dict(entry)

    anomaly_by_code: Dict[str, List[Any]] = {}
    theme_non_st: Dict[str, List[Any]] = {}
    for a in bundle.anomalies:
        if is_st_name(a.name):
            excluded_st_map[(a.code, f"anomaly:{a.theme}")] = {
                "code": a.code,
                "name": a.name,
                "origin": f"anomaly:{a.theme}",
            }
            continue
        anomaly_by_code.setdefault(a.code, []).append(a)
        theme_non_st.setdefault(a.theme, []).append(a)

    decisions: List[GroupDecision] = []

    # 1. 多头风标: 100% coverage of non-ST 3B+ plus qualified leaders.
    bull_current = normalized_groups.get(BULL_GROUP, [])
    bull_current_set = set(bull_current)
    bull_add: List[GroupActionItem] = []
    bull_remove: List[GroupActionItem] = []
    bull_retain: List[GroupActionItem] = []
    bull_add_codes: Set[str] = set()
    bull_remove_codes: Set[str] = set()

    required_bull_3b: Dict[str, Any] = {}
    for a in bundle.anomalies:
        if is_st_name(a.name):
            continue
        if a.consecutive_boards >= 3 or a.leader_candidate:
            if not _is_bear_signal(a.code, bundle, anomaly_by_code):
                required_bull_3b[a.code] = a

    for code, a in sorted(required_bull_3b.items()):
        if code not in bull_current_set:
            label = f"非ST {a.board_label}" if a.consecutive_boards >= 3 else "独立带动核心"
            bull_add.append(GroupActionItem(code=code, name=a.name, reason=f"{label} · {a.expound}"))
            bull_add_codes.add(code)

    for code in bull_current:
        quote = bundle.quotes.get(code)
        name = _name_for(code, bundle)
        if is_st_name(name):
            bull_remove.append(GroupActionItem(code=code, name=name, reason="ST 排除规则", destination="仅移出"))
            bull_remove_codes.add(code)
            excluded_st_map[(code, BULL_GROUP)] = {"code": code, "name": name, "origin": BULL_GROUP}
            continue
        if _is_bear_signal(code, bundle, anomaly_by_code):
            pct = f"{quote.pct_change:.2f}%" if quote else "跌停"
            bull_remove.append(
                GroupActionItem(code=code, name=name, reason=f"收盘负反馈 {pct}，触发多空互斥", destination=f"换入{BEAR_GROUP}")
            )
            bull_remove_codes.add(code)
        elif code in required_bull_3b:
            bull_retain.append(GroupActionItem(code=code, name=name, reason="仍满足非ST三连板及以上/龙头核验"))
        elif any(a.is_broken_board for a in anomaly_by_code.get(code, [])):
            bull_remove.append(
                GroupActionItem(code=code, name=name, reason="断板且失去独立带动性", destination="转自选观察")
            )
            bull_remove_codes.add(code)
        else:
            pct = f"{quote.pct_change:.2f}%" if quote else "缺行情"
            bull_retain.append(GroupActionItem(code=code, name=name, reason=f"待核：当日收盘 {pct}，保留观察承接"))

    projected_bull = (bull_current_set - bull_remove_codes) | bull_add_codes
    decisions.append(
        GroupDecision(
            group_name=BULL_GROUP,
            group_type="benchmark",
            protection_mode=None,
            current=tuple(_format_member_status(c, bundle) for c in bull_current),
            proposed_add=tuple(bull_add),
            proposed_remove=tuple(bull_remove),
            retained_or_pending=tuple(bull_retain),
            notes="覆盖非 ST 三连板及以上全集；触发跌停或跌幅≥7%时迁入空头风标。",
        )
    )

    # 2. 空头风标: non-ST limit-down or pct_change <= -7.0%.
    bear_current = normalized_groups.get(BEAR_GROUP, [])
    bear_current_set = set(bear_current)
    bear_add: List[GroupActionItem] = []
    bear_remove: List[GroupActionItem] = []
    bear_retain: List[GroupActionItem] = []
    bear_add_codes: Set[str] = set()
    bear_remove_codes: Set[str] = set()

    for code, quote in sorted(bundle.quotes.items()):
        if is_st_name(quote.name):
            continue
        if _is_bear_signal(code, bundle, anomaly_by_code):
            if code not in bear_current_set:
                tag = "收盘跌停" if quote.is_limit_down else f"大跌 {quote.pct_change:.2f}%"
                bear_add.append(GroupActionItem(code=code, name=quote.name, reason=f"负反馈代表（{tag}）"))
                bear_add_codes.add(code)

    for code in bear_current:
        quote = bundle.quotes.get(code)
        name = _name_for(code, bundle)
        if is_st_name(name):
            bear_remove.append(GroupActionItem(code=code, name=name, reason="ST 排除规则", destination="仅移出"))
            bear_remove_codes.add(code)
            excluded_st_map[(code, BEAR_GROUP)] = {"code": code, "name": name, "origin": BEAR_GROUP}
            continue
        if _is_bear_signal(code, bundle, anomaly_by_code):
            pct = f"{quote.pct_change:.2f}%" if quote else "跌停"
            bear_retain.append(GroupActionItem(code=code, name=name, reason=f"仍具负反馈特征（{pct}），继续观察"))
        else:
            pct = f"{quote.pct_change:.2f}%" if quote else "已修复"
            bear_remove.append(
                GroupActionItem(code=code, name=name, reason=f"负反馈缓解（{pct}），不再满足跌停/跌幅≥7%", destination="转自选观察")
            )
            bear_remove_codes.add(code)

    projected_bear = (bear_current_set - bear_remove_codes) | bear_add_codes
    overlap = sorted(projected_bull & projected_bear)
    if overlap:
        raise GovernanceError(f"多空互斥不变量被破坏，存在重叠标的: {overlap}")

    decisions.append(
        GroupDecision(
            group_name=BEAR_GROUP,
            group_type="benchmark",
            protection_mode=None,
            current=tuple(_format_member_status(c, bundle) for c in bear_current),
            proposed_add=tuple(bear_add),
            proposed_remove=tuple(bear_remove),
            retained_or_pending=tuple(bear_retain),
            notes="与多头风标严格互斥；修复至跌幅 <7% 且未跌停则列拟移出。",
        )
    )

    # 3. 今日进攻方向
    off_current = normalized_groups.get(OFFENSE_GROUP, [])
    off_current_set = set(off_current)
    off_add: List[GroupActionItem] = []
    off_remove: List[GroupActionItem] = []
    off_retain: List[GroupActionItem] = []

    for a in sorted(bundle.anomalies, key=lambda x: x.code):
        if is_st_name(a.name) or a.code in projected_bear:
            continue
        if a.offense_candidate and a.code not in off_current_set and not any(x.code == a.code for x in off_add):
            off_add.append(GroupActionItem(code=a.code, name=a.name, reason=f"晋级候选（{a.theme} · {a.board_label}）"))

    for code in off_current:
        quote = bundle.quotes.get(code)
        name = _name_for(code, bundle)
        if is_st_name(name):
            off_remove.append(GroupActionItem(code=code, name=name, reason="ST 排除规则", destination="仅移出"))
            excluded_st_map[(code, OFFENSE_GROUP)] = {"code": code, "name": name, "origin": OFFENSE_GROUP}
            continue
        if code in projected_bear or (quote is not None and quote.pct_change <= -7.0):
            pct = f"{quote.pct_change:.2f}%" if quote else "负反馈"
            off_remove.append(GroupActionItem(code=code, name=name, reason=f"属空头风标或大跌（{pct}）", destination="转空头风标或移出"))
        else:
            pct = f"{quote.pct_change:.2f}%" if quote else "缺行情"
            off_retain.append(GroupActionItem(code=code, name=name, reason=f"待核：当日 {pct}，需开盘承接确认"))

    decisions.append(
        GroupDecision(
            group_name=OFFENSE_GROUP,
            group_type="offense",
            protection_mode=None,
            current=tuple(_format_member_status(c, bundle) for c in off_current),
            proposed_add=tuple(off_add),
            proposed_remove=tuple(off_remove),
            retained_or_pending=tuple(off_retain),
            notes="剔除空头风标与破位旧票；仅纳入经同日独立核验的非 ST 候选。",
        )
    )

    # 4. 题材组双向差集 (excluding protected groups and reserved benchmark groups)
    reserved = {BULL_GROUP, BEAR_GROUP, OFFENSE_GROUP, WATCHLIST_GROUP} | set(protection.keys())
    for theme, theme_anomalies in sorted(theme_non_st.items()):
        if theme in reserved:
            continue
        cur = normalized_groups.get(theme, [])
        cur_set = set(cur)
        theme_codes = {a.code for a in theme_anomalies if not is_st_name(a.name)}
        by_code = {a.code: a for a in theme_anomalies}
        t_add: List[GroupActionItem] = []
        t_remove: List[GroupActionItem] = []
        t_retain: List[GroupActionItem] = []

        for code in sorted(theme_codes - cur_set):
            a = by_code[code]
            t_add.append(GroupActionItem(code=code, name=a.name, reason=f"当日{theme}异动（{a.board_label}）：{a.expound}"))

        for code in cur:
            name = _name_for(code, bundle)
            if is_st_name(name):
                t_remove.append(GroupActionItem(code=code, name=name, reason="ST 排除规则", destination="仅移出"))
                excluded_st_map[(code, theme)] = {"code": code, "name": name, "origin": theme}
                continue
            if code in theme_codes:
                a = by_code[code]
                t_retain.append(GroupActionItem(code=code, name=name, reason=f"仍在当日{theme}异动栏（{a.board_label}）"))
            else:
                quote = bundle.quotes.get(code)
                if quote is not None and (quote.is_limit_down or quote.pct_change <= -5.0):
                    t_remove.append(
                        GroupActionItem(
                            code=code,
                            name=name,
                            reason=f"不在当日{theme}异动栏且收盘走弱（{quote.pct_change:.2f}%）",
                            destination="转自选观察",
                        )
                    )
                else:
                    pct = f"{quote.pct_change:.2f}%" if quote else "缺行情"
                    t_retain.append(
                        GroupActionItem(code=code, name=name, reason=f"未入当日异动栏但跌幅可控（{pct}），待核去留")
                    )

        decisions.append(
            GroupDecision(
                group_name=theme,
                group_type="theme",
                protection_mode=None,
                current=tuple(_format_member_status(c, bundle) for c in cur),
                proposed_add=tuple(t_add),
                proposed_remove=tuple(t_remove),
                retained_or_pending=tuple(t_retain),
                notes="双向差集核对：新增为异动有而组内无；未入异动栏成员逐只列拟移出或待核理由。",
            )
        )

    # 5. 我的自选
    wl_current = normalized_groups.get(WATCHLIST_GROUP, [])
    wl_set = set(wl_current)
    wl_candidates: Set[str] = set()
    for code in bundle.watchlist_candidates:
        if not is_st_name(_name_for(code, bundle)):
            wl_candidates.add(code)
    for note in bundle.author_notes:
        if note.is_public_position:
            for code in note.tickers:
                if not is_st_name(_name_for(code, bundle)):
                    wl_candidates.add(code)
    for code in projected_bull:
        if not is_st_name(_name_for(code, bundle)):
            wl_candidates.add(code)

    wl_add = [
        GroupActionItem(code=c, name=_name_for(c, bundle), reason="核心风标或公开关注候选未覆盖")
        for c in sorted(wl_candidates - wl_set)
    ]
    wl_remove: List[GroupActionItem] = []
    wl_retain: List[GroupActionItem] = []
    for code in wl_current:
        name = _name_for(code, bundle)
        if is_st_name(name):
            wl_remove.append(GroupActionItem(code=code, name=name, reason="ST 排除规则", destination="仅移出"))
            excluded_st_map[(code, WATCHLIST_GROUP)] = {"code": code, "name": name, "origin": WATCHLIST_GROUP}
        else:
            quote = bundle.quotes.get(code)
            pct = f"{quote.pct_change:.2f}%" if quote else "缺行情"
            wl_retain.append(GroupActionItem(code=code, name=name, reason=f"当前自选留存（收盘 {pct}）"))

    trim_candidates: List[GroupActionItem] = []
    if len(wl_current) >= selfstock_trim_threshold:
        ranked = sorted(
            (c for c in wl_current if not is_st_name(_name_for(c, bundle)) and c not in projected_bull),
            key=lambda c: bundle.quotes[c].pct_change if c in bundle.quotes else 0.0,
        )
        for c in ranked[: max(1, len(wl_current) - selfstock_trim_threshold + 1)]:
            pct = f"{bundle.quotes[c].pct_change:.2f}%" if c in bundle.quotes else "缺行情"
            trim_candidates.append(
                GroupActionItem(
                    code=c,
                    name=_name_for(c, bundle),
                    reason=f"自选已达精简阈值（{len(wl_current)}/{selfstock_limit}），收盘表现相对靠后（{pct}）",
                    destination="人工精简候选",
                )
            )

    decisions.append(
        GroupDecision(
            group_name=WATCHLIST_GROUP,
            group_type="watchlist",
            protection_mode=None,
            current=tuple(_format_member_status(c, bundle) for c in wl_current),
            proposed_add=tuple(wl_add),
            proposed_remove=tuple(wl_remove),
            retained_or_pending=tuple(wl_retain),
            notes=f"当前 {len(wl_current)}/{selfstock_limit}；达到 {selfstock_trim_threshold} 只时单列精简候选。",
        )
    )

    # 6. 手管保护分组
    for gname, mode in sorted(protection.items()):
        cur = normalized_groups.get(gname, [])
        if mode == "skip_all":
            decisions.append(
                GroupDecision(
                    group_name=gname,
                    group_type="protected",
                    protection_mode="skip_all",
                    current=(),
                    proposed_add=(),
                    proposed_remove=(),
                    retained_or_pending=(),
                    notes="手管保护组：跳过编辑，不输出任何增删建议。",
                )
            )
        elif mode == "readonly_status_only":
            status_rows = []
            for c in cur:
                row = _format_member_status(c, bundle)
                pct = row["pct_change"]
                if pct is None:
                    row["signal"] = "缺当日行情待核"
                elif pct <= -5.0:
                    row["signal"] = "风险走弱"
                elif pct >= 5.0:
                    row["signal"] = "强势承接"
                else:
                    row["signal"] = "震荡承接"
                status_rows.append(row)
            decisions.append(
                GroupDecision(
                    group_name=gname,
                    group_type="protected",
                    protection_mode="readonly_status_only",
                    current=tuple(status_rows),
                    proposed_add=(),
                    proposed_remove=(),
                    retained_or_pending=(),
                    notes="手管保护组：仅展示成员现状与风险/承接信号，不提增删建议。",
                )
            )
        else:
            raise GovernanceError(f"未知的保护模式 {mode!r}（分组 {gname!r}）")

    return GovernancePlan(
        trade_date=bundle.trade_date,
        decisions=tuple(decisions),
        excluded_st=tuple(excluded_st_map[k] for k in sorted(excluded_st_map.keys())),
        selfstock_count=len(wl_current),
        selfstock_limit=selfstock_limit,
        selfstock_trim_candidates=tuple(trim_candidates),
        seven_pane_layout=SEVEN_PANE_LAYOUT,
    )


def _write_verified_backup(backup_dir: Path, snapshot: Mapping[str, List[str]]) -> Path:
    backup_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup_path = backup_dir / f"portfolio_backup_{ts}.json"
    payload = {k: sorted(v) for k, v in sorted(snapshot.items())}
    fd, tmp_name = tempfile.mkstemp(prefix=".backup_", suffix=".tmp", dir=str(backup_dir))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fp:
            json.dump(payload, fp, ensure_ascii=False, indent=2)
            fp.write("\n")
            fp.flush()
            os.fsync(fp.fileno())
        os.replace(tmp_path, backup_path)
    finally:
        tmp_path.unlink(missing_ok=True)
    readback = json.loads(backup_path.read_text(encoding="utf-8"))
    if readback != payload:
        raise GovernanceError(f"写前备份回读校验失败: {backup_path}")
    return backup_path


def apply_governance_plan(
    plan: GovernancePlan,
    backend: PortfolioBackend,
    *,
    mode: str = "append",
    execute: bool = False,
    confirm_write: bool = False,
    backup_dir: Optional[Path | str] = None,
    approved_groups: Optional[Set[str]] = None,
) -> GovernanceExecutionResult:
    """Apply a governance plan with default read-only preview, authorization, backup, and read-back."""
    if mode not in {"append", "replace"}:
        raise GovernanceError(f"无效同步模式: {mode!r}（仅支持 append 或 replace）")

    protected_names = {d.group_name for d in plan.decisions if d.protection_mode is not None}
    if approved_groups is not None:
        forbidden = sorted(set(approved_groups) & protected_names)
        if forbidden:
            raise AuthorizationError(f"禁止将手管保护分组纳入写入授权: {forbidden}")

    target_decisions = [
        d for d in plan.decisions
        if d.protection_mode is None and (approved_groups is None or d.group_name in approved_groups)
    ]

    planned_add: Dict[str, Tuple[str, ...]] = {}
    planned_remove: Dict[str, Tuple[str, ...]] = {}
    for d in target_decisions:
        for item in d.proposed_add:
            if is_st_name(item.name):
                raise GovernanceError(f"拒绝写入 ST/＊ST 标的: {item.code} ({item.name})")
        add_codes = tuple(dict.fromkeys(item.code for item in d.proposed_add))
        rem_codes = tuple(dict.fromkeys(item.code for item in d.proposed_remove)) if mode == "replace" else ()
        if add_codes:
            planned_add[d.group_name] = add_codes
        if rem_codes:
            planned_remove[d.group_name] = rem_codes

    if not execute:
        return GovernanceExecutionResult(
            mode=mode,
            executed=False,
            backup_path=None,
            modified_groups=tuple(sorted(set(planned_add) | set(planned_remove))),
            added=planned_add,
            removed=planned_remove,
            verified=False,
        )

    if not confirm_write:
        raise AuthorizationError("写入被拒绝：必须同时显式传入 execute=True 与 confirm_write=True")
    if backup_dir is None:
        raise AuthorizationError("写入被拒绝：必须提供写前备份目录 backup_dir")

    before = backend.snapshot()
    backup_path = _write_verified_backup(Path(backup_dir), before)

    expected = {k: set(v) for k, v in before.items()}
    touched: Set[str] = set()

    # Add first to preserve continuity before removing replaced members.
    for gname, codes in planned_add.items():
        touched.add(gname)
        target_set = expected.setdefault(gname, set())
        for code in codes:
            backend.add_stock(gname, code)
            target_set.add(code)

    if mode == "replace":
        for gname, codes in planned_remove.items():
            touched.add(gname)
            target_set = expected.setdefault(gname, set())
            for code in codes:
                if code not in set(planned_add.get(gname, ())):
                    backend.remove_stock(gname, code)
                    target_set.discard(code)

    after = backend.snapshot()
    mismatches: List[str] = []
    for gname in sorted(touched):
        if set(after.get(gname, [])) != expected.get(gname, set()):
            mismatches.append(
                f"分组 '{gname}' 回读不一致: expected={sorted(expected.get(gname, set()))} "
                f"actual={sorted(after.get(gname, []))}"
            )
    for gname in sorted(set(before.keys()) - touched):
        if set(after.get(gname, [])) != set(before.get(gname, [])):
            mismatches.append(f"未授权分组 '{gname}' 发生意外变动")
    if mismatches:
        raise GovernanceError("写后回读校验失败: " + "; ".join(mismatches))

    return GovernanceExecutionResult(
        mode=mode,
        executed=True,
        backup_path=str(backup_path),
        modified_groups=tuple(sorted(touched)),
        added=planned_add,
        removed=planned_remove,
        verified=True,
    )
