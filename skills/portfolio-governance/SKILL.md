---
name: portfolio-governance
description: 执行 A 股自选与题材分组治理：排除 ST/全角 ST、覆盖非 ST 三连板及以上、维护多空互斥、保护手管分组，默认只读预览并在授权备份回读后写入。
---

# 自选与题材分组治理

## 核心规则

- 全局排除 `ST`、`*ST`、`SST`、`S*ST` 及全角变体（`ＳＴ`、`＊ＳＴ`）。
- 多头风标覆盖非 ST 三连板及以上全集；多头风标与空头风标严格互斥。
- 每个可维护组输出四栏：当前成员、拟新增与依据、拟移出与去向、保留或待核。
- 手管保护组（默认 `波段` 跳过编辑，`识别度抱团` 仅展示状态与风险信号）禁止写入。
- 补充（`append`）与替换（`replace`）严格区分；默认只读预览。

## 常用命令

```bash
# 默认只读预览（不修改本地文件，不接触云端）
uv run agent-finance-kit govern \
  --calendar-file ./runtime/calendar.txt \
  --bundle ./runtime/market_bundle.json \
  --portfolio ./runtime/portfolio_state.json \
  --mode append

# 显式授权写入本地分组文件（写前备份 + 写后回读校验）
uv run agent-finance-kit govern \
  --calendar-file ./runtime/calendar.txt \
  --bundle ./runtime/market_bundle.json \
  --portfolio ./runtime/portfolio_state.json \
  --mode replace \
  --execute \
  --confirm-write \
  --backup-dir ./runtime/backups
```

## 安全边界

- 任何自动写入都必须先预览并获明确授权，且保留写前备份与回读校验。
- 禁止实盘下单。
