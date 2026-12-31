---
name: astock-review-workflow
description: 使用离线强校验流程核对交易日、验证异动主源与独立收盘核验源、生成八章 A 股复盘报告并执行归档回读验真。
---

# A 股八章复盘工作流

## 适用场景

- 校验目标交易日 `T` 与外部标记文件是否一致
- 校验异动主源与同日独立核验行情，拦截跨日回填与东财收盘涨停池依赖
- 生成并校验八章复盘 Markdown（`一` 至 `八`，`1.1`~`1.5` 归属第一章）与分离脚注

## 常用命令

```bash
# 完整离线合成样例演示
uv run agent-finance-kit demo --output-dir ./runtime/offline-demo

# 单独校验交易日
uv run agent-finance-kit calendar --calendar-file ./runtime/calendar.txt --date 2026-06-12

# 生成并归档八章复盘（既有 verified 报告优先复用）
uv run agent-finance-kit review \
  --calendar-file ./runtime/calendar.txt \
  --bundle ./runtime/market_bundle.json \
  --portfolio ./runtime/portfolio_state.json \
  --sim ./runtime/sim_account.json \
  --archive-dir ./runtime/archive

# 校验任意复盘 Markdown 的八章结构与引用完整性
uv run agent-finance-kit verify-report --report ./runtime/archive/2026-06-12/fupan_report_0612.md
```

## 安全与边界

- 缺失必需配置、字段、有效日期或独立核验行情时必须失败退出，禁止补占位数字。
- 模拟盘快照仅限 `simulated_readonly`，与实盘和外部公开观点严格隔离。
- 不依赖东财收盘涨停池，不包含实盘下单接口。
