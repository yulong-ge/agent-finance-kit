"""Cycle/sentiment assessment, 8-chapter review rendering, and strict format verification."""

from __future__ import annotations

import re
from collections import Counter
from typing import Any, Dict, List, Optional, Tuple

from .calendar import TradingCalendar
from .errors import ValidationError
from .evidence import TZ_SHANGHAI, is_st_name
from .models import (
    CitationDef,
    CycleAssessment,
    GovernancePlan,
    GroupDecision,
    MarketBundle,
    SimReviewResult,
)

REQUIRED_CHAPTER_HEADERS: Tuple[str, ...] = (
    "## 一、操作方向与分组裁决",
    "## 二、今天发生了什么",
    "## 三、梯队与连板情绪",
    "## 四、资金方向与题材承接",
    "## 五、市场分歧与次日验证",
    "## 六、隔夜与外围映射",
    "## 七、周期判断与赚钱效应",
    "## 八、数据来源与口径说明",
)

REQUIRED_CH1_SUBHEADERS: Tuple[str, ...] = (
    "### 1.1",
    "### 1.2",
    "### 1.3",
    "### 1.4",
    "### 1.5",
)


def _cell(value: str) -> str:
    return value.replace("|", "／").replace("\n", " ").strip()


def _sanitize_prose(text: str) -> str:
    # Convert accidental half-width ST markers to full-width so prose has no stray single '*'.
    return text.replace("*ST", "＊ＳＴ").replace("*st", "＊ＳＴ")


def assess_cycle_and_sentiment(bundle: MarketBundle) -> CycleAssessment:
    """Assess market cycle and ladder sentiment strictly excluding ST / full-width ST stocks."""
    non_st_anomalies = [a for a in bundle.anomalies if not is_st_name(a.name)]
    board_by_code: Dict[str, int] = {}
    theme_counter: Counter[str] = Counter()
    for a in non_st_anomalies:
        if a.consecutive_boards > board_by_code.get(a.code, 0):
            board_by_code[a.code] = a.consecutive_boards
        theme_counter[a.theme] += 1

    board_counts = {
        "1B": sum(1 for b in board_by_code.values() if b == 1),
        "2B": sum(1 for b in board_by_code.values() if b == 2),
        "3B": sum(1 for b in board_by_code.values() if b == 3),
        "4B+": sum(1 for b in board_by_code.values() if b >= 4),
    }
    max_boards = max(board_by_code.values(), default=0)

    # Promotion rate uses verifiable previous-day counts as denominator.
    prev_1b = bundle.prev_day_board_counts.get("1B", 0)
    prev_2b = bundle.prev_day_board_counts.get("2B", 0)
    denom = prev_1b + prev_2b
    numer = board_counts["2B"] + board_counts["3B"]
    if denom > 0:
        rate_label = f"{numer}/{denom}（{numer / denom * 100:.1f}%）"
    else:
        rate_label = "无分母（前日 1B/2B 样本为空，不计算）"

    neg_feedback = [
        q for q in bundle.quotes.values()
        if not is_st_name(q.name) and (q.is_limit_down or q.pct_change <= -7.0)
    ]
    neg_count = len(neg_feedback)
    neg_boundary = "同日独立核验收盘样本（非 ST 跌停或跌幅≥7%）"

    up_count = float(bundle.market_summary["up_count"])
    down_count = float(bundle.market_summary["down_count"])
    if max_boards >= 4 and neg_count <= 2 and up_count >= down_count:
        cycle_stage = "主升"
        money_stage = "中期"
        stance = "偏积极但不追一致性加速，聚焦核心分歧承接"
        allowed = ("核心线分歧低吸", "强承接换手接力")
        forbidden = ("后排跟风追高", "弱势退潮抄底", "ST/＊ＳＴ 标的")
    elif max_boards >= 3 and neg_count <= 3:
        cycle_stage = "修复"
        money_stage = "早期"
        stance = "控制试错仓位，以开盘承接验证为主"
        allowed = ("核心反包确认", "前排换手试错")
        forbidden = ("无量一字排板", "逆势补仓", "ST/＊ＳＴ 标的")
    elif neg_count >= 5 or max_boards <= 1:
        cycle_stage = "退潮"
        money_stage = "末期"
        stance = "防守优先，降低频率与总仓位"
        allowed = ("空仓观望", "极小仓位防守反抽")
        forbidden = ("高位接力", "跌停撬板", "ST/＊ＳＴ 标的")
    else:
        cycle_stage = "冰点"
        money_stage = "早期"
        stance = "等待情绪止跌与新节点确认"
        allowed = ("观察止跌信号", "核心首板试错")
        forbidden = ("重仓博弈", "ST/＊ＳＴ 标的")

    evidences = (
        f"非 ST 最高连板高度 {max_boards} 板（3B={board_counts['3B']}，4B+={board_counts['4B+']}）",
        f"非 ST 负反馈样本 {neg_count} 只（口径：{neg_boundary}）",
        f"市场涨跌家数 {int(up_count)} / {int(down_count)}，成交额 {bundle.market_summary['turnover_yi']} 亿元",
    )

    top_themes = [t for t, _ in theme_counter.most_common(2)] or ["暂无主线确认"]
    high_boards = []
    for a in sorted(non_st_anomalies, key=lambda x: (-x.consecutive_boards, x.code)):
        if a.consecutive_boards >= 3:
            quote = bundle.quotes[a.code]
            high_boards.append(
                {
                    "code": a.code,
                    "name": a.name,
                    "theme": a.theme,
                    "boards": a.consecutive_boards,
                    "board_label": a.board_label,
                    "pct_change": round(quote.pct_change, 2),
                }
            )

    return CycleAssessment(
        trade_date=bundle.trade_date,
        cycle_stage=cycle_stage,
        evidences=evidences,
        max_boards=max_boards,
        board_counts=board_counts,
        promotion_rate_label=rate_label,
        promotion_numerator=numer,
        promotion_denominator=denom,
        negative_feedback_count=neg_count,
        negative_feedback_boundary=neg_boundary,
        main_theme=top_themes[0],
        money_effect_stage=money_stage,
        allowed_tactics=allowed,
        forbidden_tactics=forbidden,
        position_stance=stance,
        top_directions=tuple(top_themes),
        high_board_stocks=tuple(high_boards),
    )


def _fmt_action_list(items: Tuple[Any, ...], include_dest: bool = False) -> str:
    if not items:
        return "无（已逐项核验）"
    parts = []
    for item in items:
        suffix = f" -> 去向：{item.destination}" if include_dest and item.destination else ""
        parts.append(f"{item.name}({item.code})：{_sanitize_prose(item.reason)}{suffix}")
    return "；".join(parts)


def _render_group_block(decision: GroupDecision) -> List[str]:
    lines = [f"#### 分组：{decision.group_name}"]
    if decision.protection_mode == "skip_all":
        lines.append(f"- **状态**：{decision.notes}")
        lines.append("")
        return lines
    if decision.protection_mode == "readonly_status_only":
        lines.append(f"- **状态**：{decision.notes}")
        if decision.current:
            lines.append("| 代码 | 名称 | 收盘涨跌幅% | 状态 | 风险/承接信号 |")
            lines.append("| --- | --- | ---: | --- | --- |")
            for row in decision.current:
                pct = f"{row['pct_change']:.2f}" if row["pct_change"] is not None else "-"
                lines.append(
                    f"| {_cell(row['code'])} | {_cell(_sanitize_prose(row['name']))} "
                    f"| {pct} | {_cell(row['status'])} | {_cell(row.get('signal', '-'))} |"
                )
        else:
            lines.append("- 当前无成员。")
        lines.append("")
        return lines

    cur_str = "、".join(
        f"{_sanitize_prose(row['name'])}({row['code']}, {row['pct_change']:.2f}%)"
        if row["pct_change"] is not None
        else f"{_sanitize_prose(row['name'])}({row['code']}, 缺行情)"
        for row in decision.current
    ) or "无"
    lines.append(f"- **当前成员**（{len(decision.current)} 只）：{cur_str}")
    lines.append(f"- **拟新增与依据**：{_fmt_action_list(decision.proposed_add)}")
    lines.append(f"- **拟移出与去向**：{_fmt_action_list(decision.proposed_remove, include_dest=True)}")
    lines.append(f"- **保留或待核**：{_fmt_action_list(decision.retained_or_pending)}")
    if decision.notes:
        lines.append(f"- **规则说明**：{_sanitize_prose(decision.notes)}")
    lines.append("")
    return lines


def _citation_markers(bundle: MarketBundle, kind_filter: Optional[str] = None) -> str:
    keys = [
        k for k, c in sorted(bundle.citations.items(), key=lambda kv: int(kv[0]))
        if kind_filter is None or c.kind == kind_filter
    ]
    return "".join(f"[^{k}]" for k in keys)


def render_review_markdown(
    bundle: MarketBundle,
    calendar: TradingCalendar,
    cycle: CycleAssessment,
    plan: GovernancePlan,
    sim_review: SimReviewResult,
) -> str:
    """Render a strict 8-chapter daily A-share review report in Markdown."""
    next_td = calendar.next_trade_day(bundle.trade_date)
    t_str = bundle.trade_date.isoformat()
    synthetic_banner = "> 【人工构造离线样例 · 仅用于本地流程验证，不构成任何投资建议】\n" if bundle.is_synthetic else ""
    cite_all = _citation_markers(bundle)

    lines: List[str] = [
        f"# 复盘 {t_str} → {next_td.isoformat()} 盘前",
        "",
    ]
    if synthetic_banner:
        lines.append(synthetic_banner.rstrip("\n"))
        lines.append("")

    # Chapter 1
    lines += [
        REQUIRED_CHAPTER_HEADERS[0],
        "",
        "### 1.1 明日操作方向",
        "",
        f"- **基调与仓位倾向**：当前周期「{cycle.cycle_stage}」，{_sanitize_prose(cycle.position_stance)}。{cite_all}",
        f"- **优先观察方向**：{'、'.join(cycle.top_directions)}",
        f"- **允许手法**：{'、'.join(cycle.allowed_tactics)}",
        f"- **明确禁区**：{'、'.join(cycle.forbidden_tactics)}",
        "- **开盘验证与失效条件**：关注核心方向前 15 分钟承接与成交额变化；若板块整体高开低走并出现批量负反馈则放弃试错。",
        "",
        "### 1.2 公开观点与次日预案（严格区分作者与时间）",
        "",
    ]
    if bundle.author_notes:
        for note in bundle.author_notes:
            ts = note.published_at.astimezone(TZ_SHANGHAI).strftime("%Y-%m-%d %H:%M+08:00")
            scope = "T日Fact" if note.is_t_day_fact else "跨日补充"
            pos_tag = "含公开持仓/关注" if note.is_public_position else "公开观点"
            tickers = "、".join(note.tickers) if note.tickers else "未点名具体代码"
            lines.append(
                f"- **{_sanitize_prose(note.author)}**（{ts} · {scope} · {pos_tag} · 出处：{note.source_ref}）："
                f"{_sanitize_prose(note.summary)}；次日预案：{_sanitize_prose(note.next_day_plan)}；标的：{tickers}。"
            )
    else:
        lines.append("- 当日无已校验的公开观点条目。")
    lines += [
        "",
        "### 1.3 分组裁决与双向差集（默认只读预览）",
        "",
        f"- **ST 排除审计**：本次已排除 {len(plan.excluded_st)} 条 ST/＊ＳＴ 记录"
        + (
            "（" + "、".join(f"{_sanitize_prose(x['name'])}({x['code']})" for x in plan.excluded_st) + "）"
            if plan.excluded_st else ""
        )
        + "。",
        "",
    ]
    for decision in plan.decisions:
        lines.extend(_render_group_block(decision))

    lines += [
        "### 1.4 裁决行动汇总与七栏盯盘布局",
        "",
        "| 分组 | 拟新增 | 拟移出（含去向） | 需人工确认 |",
        "| --- | --- | --- | --- |",
    ]
    for d in plan.decisions:
        if d.protection_mode is not None:
            lines.append(f"| {_cell(d.group_name)} | 无（手管保护） | 无（手管保护） | 否（只读跳过） |")
            continue
        add_summary = "、".join(f"{_sanitize_prose(x.name)}({x.code})" for x in d.proposed_add) or "无"
        rem_summary = "、".join(
            f"{_sanitize_prose(x.name)}({x.code})→{x.destination or '移出'}" for x in d.proposed_remove
        ) or "无"
        need_confirm = "是" if (d.proposed_add or d.proposed_remove) else "否"
        lines.append(f"| {_cell(d.group_name)} | {_cell(add_summary)} | {_cell(rem_summary)} | {need_confirm} |")

    lines += [
        "",
        f"- **七栏盯盘布局**：{'｜'.join(plan.seven_pane_layout)}",
        f"- **自选容量**：{plan.selfstock_count}/{plan.selfstock_limit}"
        + (
            f"（触发精简提醒：{'、'.join(x.name + '(' + x.code + ')' for x in plan.selfstock_trim_candidates)}）"
            if plan.selfstock_trim_candidates else ""
        ),
        "- **授权边界**：本报告仅形成只读裁决预览，不构成云端写入授权；补充与替换严格区分，写入前必须备份并写后回读。",
        "",
        "### 1.5 当日模拟盘只读快照、逐笔归因与风险预案",
        "",
        f"- **隔离声明**：{sim_review.separation_notice}",
        f"- **资产快照**：总资产 {sim_review.funds.total_assets:,.2f}｜持仓市值 {sim_review.funds.market_value:,.2f}｜可用资金 {sim_review.funds.available_cash:,.2f}｜总盈亏 {sim_review.funds.total_pnl:,.2f}",
        f"- **账本累计**：历史成交 {sim_review.ledger_deals_count} 笔｜委托留痕 {sim_review.ledger_entrusts_count} 笔",
        "",
    ]
    if sim_review.attributions:
        lines += [
            "| 代码 | 名称 | 方向 | 状态 | 周期匹配 | 纪律核验 | 诊断 |",
            "| --- | --- | --- | --- | --- | --- | --- |",
        ]
        for a in sim_review.attributions:
            lines.append(
                f"| {_cell(a.code)} | {_cell(_sanitize_prose(a.name))} | {_cell(a.side)} "
                f"| {_cell(a.status)} | {_cell(a.cycle_alignment)} | {_cell(a.discipline_check)} "
                f"| {_cell(_sanitize_prose(a.rule_diagnosis))} |"
            )
        lines.append("")
    if sim_review.holding_plans:
        lines += ["#### 模拟持仓次日应对预案", ""]
        for hp in sim_review.holding_plans:
            lines.append(
                f"- **{_sanitize_prose(hp.name)}({hp.code})**：强开={hp.strong_open} 平开={hp.flat_open} "
                f"弱开={hp.weak_open} 防守位={hp.defense_level}。"
            )
        lines.append("")
    lines.append("#### 改进清单")
    for item in sim_review.improvement_checklist:
        lines.append(f"- {_sanitize_prose(item)}")
    lines.append("")

    # Chapter 2
    ms = bundle.market_summary
    lines += [
        REQUIRED_CHAPTER_HEADERS[1],
        "",
        f"- **成交额**：{ms['turnover_yi']} 亿元",
        f"- **涨跌家数**：上涨 {int(ms['up_count'])} 家，下跌 {int(ms['down_count'])} 家",
        f"- **涨跌停统计**（口径：非 ST 统计主口径）：涨停 {int(ms['limit_up_count'])} 家，跌停 {int(ms['limit_down_count'])} 家",
        "",
    ]

    # Chapter 3
    lines += [
        REQUIRED_CHAPTER_HEADERS[2],
        "",
        f"- **最高连板（排除 ST/＊ＳＴ）**：{cycle.max_boards} 板",
        f"- **连板数量分布**：1B={cycle.board_counts['1B']}，2B={cycle.board_counts['2B']}，3B={cycle.board_counts['3B']}，4B+={cycle.board_counts['4B+']}（不重列 1B/2B 全表）",
        f"- **晋级率口径**：{cycle.promotion_rate_label}",
        f"- **负反馈统计**：{cycle.negative_feedback_count} 只（样本边界：{cycle.negative_feedback_boundary}）",
        "",
    ]
    if cycle.high_board_stocks:
        lines += [
            "| 代码 | 名称 | 题材 | 连板标签 | 收盘涨跌幅% |",
            "| --- | --- | --- | --- | ---: |",
        ]
        for hb in cycle.high_board_stocks:
            lines.append(
                f"| {_cell(hb['code'])} | {_cell(_sanitize_prose(hb['name']))} "
                f"| {_cell(hb['theme'])} | {_cell(hb['board_label'])} | {hb['pct_change']:.2f} |"
            )
        lines.append("")

    # Chapter 4
    lines += [
        REQUIRED_CHAPTER_HEADERS[3],
        "",
    ]
    theme_counts: Counter[str] = Counter(a.theme for a in bundle.anomalies if not is_st_name(a.name))
    for theme, cnt in theme_counts.most_common():
        lines.append(f"- **{theme}**：同日核验异动 {cnt} 只。")
    lines.append("")

    # Chapter 5
    lines += [
        REQUIRED_CHAPTER_HEADERS[4],
        "",
        "- 主线分歧围绕前排承接持续性与后排跟风淘汰展开；次日以竞价量能、换手率和同题材助攻验证强弱。",
        "",
    ]

    # Chapter 6
    lines += [
        REQUIRED_CHAPTER_HEADERS[5],
        "",
    ]
    if bundle.overnight_items:
        for ov in bundle.overnight_items:
            ts = ov.as_of.astimezone(TZ_SHANGHAI).strftime("%Y-%m-%d %H:%M+08:00")
            state_label = "盘中" if ov.session_status == "intraday" else "已收盘"
            lines.append(f"- **{ov.market}**（{ts}，{state_label}）：{_sanitize_prose(ov.summary)}（来源：{ov.source_ref}）")
    else:
        lines.append("- 当日无外围/隔夜关联记录。")
    lines.append("")

    # Chapter 7
    lines += [
        REQUIRED_CHAPTER_HEADERS[6],
        "",
        f"- **周期四档判断**：{cycle.cycle_stage}",
        f"- **赚钱效应阶段**：{cycle.main_theme} — {cycle.money_effect_stage}",
        "- **同日支撑证据**：",
    ]
    for ev in cycle.evidences:
        lines.append(f"  - {_sanitize_prose(ev)}")
    lines += [
        f"- **次日优先排序**：{'、'.join(cycle.top_directions)}",
        "",
    ]

    # Chapter 8
    prim = bundle.primary_anomaly_source
    ver = bundle.independent_verification_source
    lines += [
        REQUIRED_CHAPTER_HEADERS[7],
        "",
        f"- **异动主源**：{prim.name}（provider={prim.provider}，交易日={prim.trade_date.isoformat()}，发布时间={prim.published_at.astimezone(TZ_SHANGHAI).isoformat()}）",
        f"- **同日独立核验源**：{ver.name}（provider={ver.provider}，交易日={ver.trade_date.isoformat()}，发布时间={ver.published_at.astimezone(TZ_SHANGHAI).isoformat()}）",
        "- **数据源约束**：日常复盘不依赖东财收盘涨停池；晚于目标交易日 T 的观点禁止回填为 T 日盘中事实。",
        "",
        "## 引用源",
        "",
    ]
    for num in sorted(bundle.citations.keys(), key=int):
        c = bundle.citations[num]
        if c.kind == "web" and c.url:
            lines.append(f"[^{num}]: [{c.label}]({c.url})")
        else:
            lines.append(f"[^{num}]: {c.label}")
    lines.append("")
    return "\n".join(lines)


def verify_review_markdown(
    md_text: str,
    *,
    expected_citations: Optional[Dict[str, CitationDef]] = None,
) -> Dict[str, Any]:
    """Fail-fast structural and citation audit for generated 8-chapter review Markdown."""
    if not isinstance(md_text, str) or not md_text.strip():
        raise ValidationError("复盘报告为空")

    lines = md_text.splitlines()
    if not lines[0].startswith("# 复盘 "):
        raise ValidationError(f"报告首行必须为 '# 复盘 ...'，收到 {lines[0]!r}")

    positions: List[int] = []
    for header in REQUIRED_CHAPTER_HEADERS:
        matches = [idx for idx, line in enumerate(lines) if line.strip() == header]
        if len(matches) != 1:
            raise ValidationError(f"章节标题缺失或重复: {header!r} (count={len(matches)})")
        positions.append(matches[0])

    if positions != sorted(positions):
        raise ValidationError("八章标题顺序异常，必须严格保持 一 至 八 顺序")

    ch1_lines = lines[positions[0] : positions[1]]
    for sub in REQUIRED_CH1_SUBHEADERS:
        if not any(line.startswith(sub) for line in ch1_lines):
            raise ValidationError(f"第一章缺少必需子节: {sub}")

    # Check table column balance.
    table_buf: List[Tuple[int, int]] = []
    for lineno, line in enumerate(lines, 1):
        stripped = line.strip()
        if stripped.startswith("|") and stripped.endswith("|"):
            cols = len(stripped.strip("|").split("|"))
            table_buf.append((lineno, cols))
        else:
            if table_buf:
                expected_cols = table_buf[0][1]
                for ln, cols in table_buf[1:]:
                    if cols != expected_cols:
                        raise ValidationError(f"第 {ln} 行表格列数不一致: 期望 {expected_cols}，实际 {cols}")
                table_buf = []
    if table_buf:
        expected_cols = table_buf[0][1]
        for ln, cols in table_buf[1:]:
            if cols != expected_cols:
                raise ValidationError(f"第 {ln} 行表格列数不一致: 期望 {expected_cols}，实际 {cols}")

    # Check stray single half-width '*' outside bold '**...**' and bullet markers.
    for lineno, line in enumerate(lines, 1):
        stripped = line.lstrip()
        if stripped.startswith("* "):
            stripped = stripped[2:]
        no_bold = re.sub(r"\*\*[^*]+\*\*", "", stripped)
        if "*" in no_bold:
            raise ValidationError(f"第 {lineno} 行存在落单半角星号: {line[:80]!r}")

    # Check footnote definitions and usage.
    defs: Dict[str, str] = {}
    for match in re.finditer(r"^\[\^(\d+)\]:[ \t]*(.+)$", md_text, re.M):
        num, body = match.group(1), match.group(2).strip()
        if num in defs and defs[num] != body:
            raise ValidationError(f"脚注 [^{num}] 定义冲突")
        # Disallow mixing a markdown web link with trailing explanation text on one footnote line.
        if re.search(r"\[[^\]]+\]\(https?://[^)]+\)\s+\S+", body):
            raise ValidationError(f"脚注 [^{num}] 混写了网页链接与附加说明文字")
        defs[num] = body

    used = set(re.findall(r"\[\^(\d+)\](?!:)", md_text))
    undefined = sorted(used - set(defs.keys()), key=int)
    if undefined:
        raise ValidationError(f"存在未定义引用角标: {undefined}")

    if expected_citations is not None:
        missing = sorted(set(expected_citations.keys()) - set(defs.keys()), key=int)
        if missing:
            raise ValidationError(f"报告缺少必需引用定义: {missing}")

    return {
        "valid": True,
        "chapters": len(REQUIRED_CHAPTER_HEADERS),
        "citations_used": sorted(used, key=int),
        "citations_defined": sorted(defs.keys(), key=int),
    }
