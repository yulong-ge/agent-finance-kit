---
name: long-image-portfolio-sync
description: 将带有浅黄色横向标题条的超长 A 股板块截图结构化分块，确认识别清单与 ST 过滤后，通过默认只读预览、自定义保护组、写前备份与子进程 CLI 调用安全同步自选股分组。
---

# 长图驱动的自选股批量同步

## 适用场景

- 高度 > 2000px、包含浅黄色横向标题条的长截图（检测色域前提：`RGB R > 200, G > 180, B < 170`，单行占比 > 30%，高度 > 10px）
- 需要先提取并人工核对「代码 ↔ 股票名称」清单，排除 ST/`*ST` 及全角变体后批量同步自选分组
- 写入前必须经过只读预览、自定义保护组检查、显式双开关确认、全量原子备份与写后回读核验

## 前置依赖

- 可选 `vision` extra（`Pillow` + `NumPy`）：仅 `smart_chunk.py` 分块时需要，运行 `uv sync --extra vision`
- 可选 `ths-favorite/.venv`：仅 `--backend ths --execute` 写入同花顺时需要（通过子进程调用 CLI，不在进程内 `import`）

## `ops_pending.json` 字段规范

操作清单必须是**非空 JSON 数组**，完整样例见 [examples/ops_pending.example.json](../../examples/ops_pending.example.json)：

| `type` | 必填字段 | 说明 |
|---|---|---|
| `add_only` | `group`, `stocks`, `names` | 仅向已存在分组补充缺失标的（不会新建组，不会删股） |
| `replace_same` | `group`, `new`, `names` | 仅在 `--mode replace` 允许：先增新标的，再**按实时快照差集**删除多余旧标的 |
| `create` | `group`, `stocks`, `names` | 创建新分组并写入标的（分组已存在时报错阻断） |
| `rename` | `old`, `new`, `new_stocks`, `names` | 仅在 `--mode replace` 允许：先建 `new` 并写入 `new_stocks`，再清空并删除 `old` |

`names` 为 `{代码: 股票名称}` 对象，用于 ST / `*ST` / `ＳＴ` / `＊ＳＴ` / `PT` 全半角识别阻断。缺失任一待写入标的的名称映射时默认报错阻断；仅在用户明确确认不含 ST 后，才允许追加 `--allow-missing-names`。

## 两阶段安全流程

### 阶段一：结构化分块与人工核对

```bash
uv run --extra vision python skills/long-image-portfolio-sync/scripts/smart_chunk.py \
  ./input/board.png ./runtime/stock_chunks \
  --max-content-height 680 --scale 1.5
```

逐块识别股票名称与代码后，由用户或已配置的核验数据源交叉核对代码归属与最新简称，排除 `ST`/`*ST` 及其全角变体；若存疑项较多，先请用户确认清单再生成 `ops_pending.json`。

### 阶段二：只读预览与授权同步

1. **零配置离线预览（使用仓库自带样例，不登录不写入）**：

```bash
uv run python skills/long-image-portfolio-sync/scripts/batch_sync.py \
  --ops examples/ops_pending.example.json \
  --state examples/portfolio_state.example.json \
  --mode replace \
  --protected-groups "长期持有"
```

2. **执行写入（本地 JSON 演练示例）**：

```bash
cp examples/portfolio_state.example.json /tmp/portfolio_state.json
uv run python skills/long-image-portfolio-sync/scripts/batch_sync.py \
  --ops examples/ops_pending.example.json \
  --backend local \
  --state /tmp/portfolio_state.json \
  --mode replace \
  --protected-groups "长期持有" \
  --execute \
  --confirm-write \
  --backup-dir /tmp/afk-backups
```

3. **执行写入（同花顺独立子进程 CLI）**：

```bash
uv run python skills/long-image-portfolio-sync/scripts/batch_sync.py \
  --ops ./runtime/ops_pending.json \
  --backend ths \
  --ths-dir ./ths-favorite \
  --ths-credentials ./ths-favorite/ths_credentials.json \
  --mode replace \
  --protected-groups "用户自定保护组1,用户自定保护组2" \
  --execute \
  --confirm-write \
  --backup-dir ./runtime/backups
```

## 安全护栏

- 默认保护分组为空（`DEFAULT_PROTECTED_GROUPS = ()`），由用户按需通过 `--protected-groups` 指定。
- 严格区分 `--mode append` 与 `--mode replace`；`append` 模式下禁止 `replace_same` 与 `rename`。
- 写入顺序固定为：全量快照 → 原子写备份（`0600`）并回读校验 → 先增后删（`replace_same` 按实时快照计算删除差集） → 全量回读校验目标组与非目标组不变性。
- 不含任何实盘下单功能。
