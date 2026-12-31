---
name: long-image-portfolio-sync
description: 将超长 A 股板块截图按黄色标题条结构化分块，人工核对识别清单后，通过默认只读预览与显式授权流程批量同步自选股分组。
---

# 长图驱动的自选股批量同步

## 适用场景

- 高度 > 2000px、带有黄色横条板块标题的板块截图
- 需要先提取、交叉校验代码与名称，再生成与现有分组的差集方案
- 写入前必须经过人工确认、全量备份、授权开关与写后回读核验

## 前置依赖

- 可选视觉识别工具或本地 OCR
- 可选 `Pillow` + `NumPy`（用于 `smart_chunk.py`）
- 可选 `ths-favorite`（仅在 `--execute` 写入同花顺时使用）

## 两阶段安全流程

1. **阶段一：结构化分块与识别核对**
   - 切勿均匀切割长图；使用 `smart_chunk.py` 按黄色标题条切分：
     ```bash
     uv run --with pillow --with numpy python skills/long-image-portfolio-sync/scripts/smart_chunk.py \
       ./input/board.png ./runtime/stock_chunks \
       --max-content-height 680 --scale 1.5
     ```
   - 逐块识别并做名称↔代码权威核对（注意 Sina API 需设置 `gbk` 编码）。
   - 排除 `ST`、`*ST` 及全角变体（如 `ＳＴ`、`＊ＳＴ`）。
   - 将存疑行、模糊名称与北交所代码单独列出，先请用户确认识别清单。

2. **阶段二：只读预览、授权备份与回读核验**
   - 准备 `ops_pending.json`（支持 `add_only` / `create` / `replace_same` / `rename`）。
   - **默认只读预览**（不登录、不写入云端）：
     ```bash
     uv run python skills/long-image-portfolio-sync/scripts/batch_sync.py \
       --ops ./runtime/ops_pending.json \
       --mode append
     ```
   - 仅在用户明确批复范围后执行写入；`append` 模式拒绝删除性操作，`replace` 模式仅限已批准的维护组；手管保护分组（默认 `波段,识别度抱团`）始终拒绝自动化修改：
     ```bash
     uv run python skills/long-image-portfolio-sync/scripts/batch_sync.py \
       --ops ./runtime/ops_pending.json \
       --ths-dir ./ths-favorite \
       --mode replace \
       --execute \
       --confirm-write \
       --backup-dir ./runtime/backups
     ```
   - 脚本执行顺序：全量拉取快照 → 原子写入并回读校验备份 → 先增后删 → 写后全量回读核对目标组一致且非目标组无变动。

## 关键规则

- 补充与替换严格区分；禁止在未获明确批复时清空旧组。
- 新建分组后适当等待缓存刷新再加股。
- 动态规则分组（自动筛选类）与用户手动管理分组不得混入批量替换。
- 本技能不包含任何实盘下单功能。
