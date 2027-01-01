# Agent Finance Kit

面向 AI Agent 与个人投资者的中国 A 股命令行工具集与安全操作 Skills——提供**同花顺自选管理**、**东方财富自选管理**、**问财 AI 流式问答**、**长图板块分块批量同步**，以及统一的**默认只读预览、ST/全角 ST 过滤、自定义保护组、写前原子备份与写后回读校验**安全护栏。

> **能力边界**：本仓库仅提供查询、自选维护与安全同步工具，**不包含实盘下单功能、不包含行情/资讯爬虫，也不提供投资建议**。

## 工具矩阵与依赖速查

| 工具 / 模块 | 平台 / 用途 | 认证方式 | 依赖 | 许可证 | 测试覆盖 |
| --- | --- | --- | --- | --- | --- |
| `agent-finance-kit` (`src/agent_finance_kit/`) | 代码校验互转、自选安全同步护栏 CLI | 无（`--backend local`）/ 委托子进程（`--backend ths`） | Python ≥ 3.10 标准库 | MIT | 离线单测 + 端到端冒烟 |
| `iwencai-chat/` | 问财 AI 流式对话 CLI | 浏览器 Cookie（`wencai_cookie.json`） | Python ≥ 3.10 标准库 | MIT | 离线 Mock SSE 单测 |
| `em-favorite/` | 东方财富自选股 CLI & Python API | 浏览器 Cookie（`config.json`） | `[em]`（`requests`） | MIT | 离线 Mock + `--dry-run` 冒烟 |
| `ths-favorite/` | 同花顺自选股 CLI & Python API | 移动端账号密码 / `--credentials-file` / Cookie 缓存 | 独立环境（`loguru`, `cryptography`, `requests`, `[cli]`） | GPL-3.0-or-later | 34 项离线 Mock 单测 |
| `skills/long-image-portfolio-sync/` | 长图浅黄标题条分块 + 批量安全同步 | 复用 `agent-finance-kit` 护栏 | 分块可选 `[vision]`（`pillow`, `numpy`） | MIT | 离线单测 + 子进程隔离校验 |

> 说明：所有自动化测试均采用离线合成数据与 Mock，不连接真实线上平台进行登录或云端写入。

## 架构与安全同步数据流

```mermaid
flowchart LR
    U["用户输入 / 长图分块\n(smart_chunk.py)"] --> S["Agent Skills\n(ths / em / iwencai / long-image-sync)"]
    S --> G["安全护栏 (src/agent_finance_kit/guard.py)\nST 阻断 · 自定义保护组 · 默认 dry-run · 写前备份与回读"]
    G --> L["LocalFilePortfolioBackend\n(本地 JSON 演练)"]
    G -->|"独立子进程 CLI\n(无进程内 import)"| THS["ths-favorite/main.py\n(GPL-3.0-or-later)"]
    S --> EM["em-favorite/main.py\n(MIT · requests)"]
    S --> WC["iwencai-chat/iwencai_chat.py\n(MIT · 纯标准库 SSE)"]
```

## 3 分钟 Quickstart

### 场景 1：零配置离线体验代码转换与安全同步预览

```bash
# 安装核心包与开发依赖（含 pytest）
uv sync --dev

# 校验并互转 A 股 / 创业板 / 港股代码格式
uv run agent-finance-kit symbol-check 600519.SH 300750.CYB 00700.HK

# 使用内置样例预览安全同步差集（零网络请求、不写入）
uv run agent-finance-kit sync-preview \
  --ops examples/ops_pending.example.json \
  --state examples/portfolio_state.example.json \
  --mode replace \
  --protected-groups "长期持有"

# 在临时目录真实演练备份、先增后删与回读校验
cp examples/portfolio_state.example.json /tmp/afk_state.json
uv run agent-finance-kit sync-apply \
  --ops examples/ops_pending.example.json \
  --backend local \
  --state /tmp/afk_state.json \
  --mode replace \
  --protected-groups "长期持有" \
  --execute \
  --confirm-write \
  --backup-dir /tmp/afk_backups
```

### 场景 2：配置问财 Cookie 发起 AI 问答（零第三方依赖）

1. 浏览器登录 `https://www.iwencai.com/chat`，按 `F12` → `Network` 发送一条测试提问，复制 `stream-query` 请求头中的 `Cookie`。
2. 复制模板并填写（权限设为 `0600`）：

```bash
cp iwencai-chat/wencai_cookie.example.json wencai_cookie.json
chmod 600 wencai_cookie.json
# 编辑 wencai_cookie.json 填入真实 Cookie 后运行：
uv run python iwencai-chat/iwencai_chat.py --cookie-file ./wencai_cookie.json --no-deep --json "今日大盘量能变化"
```

脱敏输出格式示例（数值与文本为示例格式）：

```json
{
  "text": "示例回答：当前市场成交额较上一交易日小幅放大，权重与成长板块轮动加快。",
  "thinking_time": "12",
  "data_count": "18",
  "calc_count": "3",
  "session_id": "00000000000000000000000000000000",
  "raw_sections": [
    {
      "answer_path": "other/openAnswer",
      "keys": ["answer_path", "base_info", "section"]
    }
  ]
}
```

### 场景 3：配置东方财富 / 同花顺并查询分组

**东方财富（`em-favorite`）**：

```bash
uv sync --extra em
# 离线预览（无需 Cookie）
uv run --extra em python em-favorite/main.py stockadd -g "观察池" 600519.SH --dry-run
# 交互式配置 Cookie 并查询
uv run --extra em python em-favorite/main.py login
uv run --extra em python em-favorite/main.py list
```

**同花顺（`ths-favorite`，独立 GPL-3.0-or-later 子包）**：

```bash
cd ths-favorite
uv venv .venv
uv pip install --python .venv/bin/python -e ".[cli]"
cp ths_credentials.example.json ths_credentials.json
chmod 600 ths_credentials.json
# 编辑填写 username/password 后列出分组（支持 --json 供外部脚本解析）
.venv/bin/python main.py --credentials-file ths_credentials.json list
```

脱敏表格输出格式示例（分组名、ID 与数量为示例格式）：

```text
共有 2 个分组:
| 分组名称   | 分组ID        |   股票数量 |
|------------|---------------|------------|
| 我的自选   | __selfstock__ |          5 |
| 观察池     | 0_1001        |          3 |
```

## 在 AI Agent 中安装和使用 Skills

仓库 `skills/` 目录提供 **4 个自包含技能**：

- `skills/ths-favorite/SKILL.md` — 同花顺自选查询、动态分组与凭据配置
- `skills/em-favorite/SKILL.md` — 东方财富自选查询、增删、置顶与 `--dry-run` 预览
- `skills/iwencai-chat/SKILL.md` — 问财 AI 流式对话与 Cookie 排查
- `skills/long-image-portfolio-sync/SKILL.md` — 浅黄标题条长图分块与两阶段安全同步

可将 `skills/` 下对应目录链接或复制到 Claude Code、Codex、Cursor、OpenClaw 等 Agent 的 skills 目录中，随后使用自然语言发起任务：

1. “用 `iwencai-chat` 问一下今日量能变化，输出 JSON 摘要。”
2. “用 `em-favorite` 帮我预览往 `观察池` 添加 `600519.SH`，先只跑 `--dry-run`。”
3. “用 `long-image-portfolio-sync` 切分这张板块长图，排除所有 ST 标的并保护 `长期持有` 组，先给我看预览结果。”

## 配置与安全最佳实践

- **凭据目录约定**：推荐将敏感文件统一保存在 `~/.config/agent-finance-kit/` 下并执行 `chmod 600`，切勿提交至 Git：
  - `em-favorite`：`EMFAVORITE_HOME` → `./config.json` → `~/.config/agent-finance-kit/em-favorite/config.json`
  - `iwencai-chat`：`--cookie-file` → `IWENCAI_COOKIE_FILE` → `./wencai_cookie.json` → `~/.config/agent-finance-kit/wencai_cookie.json`
  - `ths-favorite`：`--credentials-file` / `THS_CREDENTIALS_FILE`、`--cookie-cache` / `THS_COOKIE_CACHE`、`THS_CACHE_DIR`
- **默认只读与双开关确认**：`sync-apply` 与 `batch_sync.py` 默认不写入；执行变更必须同时传入 `--execute --confirm-write --backup-dir <目录>`。
- **自定义保护组**：`DEFAULT_PROTECTED_GROUPS` 默认为空，请按个人分组名通过 `--protected-groups "组A,组B"` 显式保护。
- **ST 校验边界**：操作清单中的每个待写入标的应提供 `names` 映射以完成全半角 `ST` / `*ST` / `PT` 阻断；缺失时默认阻断（仅在人工确认不含 ST 后才允许显式传入 `--allow-missing-names`）。
- **先增后删与实时差集**：`replace_same` 会先添加目标新标的，再按**实时快照差集**移除多余旧标的，并在写前完成 `0600` 原子备份与回读、写后完成全量回读与非目标组不变性校验。

## 常见故障排查（Troubleshooting）

### 常见问题表

| 现象 | 常见原因 | 排查与解决 |
| --- | --- | --- |
| `ths-favorite` 返回 `401` | 网页浏览器导出的 Cookie 与移动端 API 不互通 | 使用 `ths-favorite/main.py --credentials-file ...` 或 `--username/--password` 走移动端登录获取缓存 |
| `em-favorite` 提示 `响应非有效 JSON/JSONP` | 浏览器 Cookie 过期或被重定向至登录页 | 重新从 `quote.eastmoney.com/zixuan` 复制 `myfavor.eastmoney.com` 请求头 Cookie 后运行 `verify` |
| `iwencai-chat` 提示未获取到回答或流中断 | Cookie 失效、无权限或长耗时连接断开 | 重新抓取 `stream-query` 请求 Cookie，或加上 `--no-deep` / 调大 `--timeout` |
| `ModuleNotFoundError: requests` / `PIL` | 未安装对应 optional extra | 运行 `uv sync --extra em` 或 `uv sync --extra vision`；`ths-favorite` 请使用其独立 `ths-favorite/.venv` |
| `batch_sync.py` 提示缺少名称映射 | `ops_pending.json` 未为目标代码提供 `names` | 补齐 `{代码: 股票简称}` 字段（参考 `examples/ops_pending.example.json`），或人工确认后传入 `--allow-missing-names` |

### 市场后缀对照表

| 后缀 | 同花顺内部码 | 东方财富格式 | 适用范围 |
| --- | --- | --- | --- |
| `SH` | `17` | `1$<code>` | 上交所主板 |
| `KC` | `18` | `1$<code>` | 科创板 |
| `SHETF` | `20` | `1$<code>` | 上交所 ETF |
| `SZ` | `33` | `0$<code>` | 深交所主板 |
| `CYB` | `38` | `0$<code>` | 创业板 |
| `SZETF` | `36` | `0$<code>` | 深交所 ETF |
| `BJ` | `71` | `0$<code>` | 北交所 |
| `HK` | `55` | `116$<code>` | 港股 |
| `US` | `61` | `105$<code>` | 美股 |
| `BKxxxx` | 不支持 | `90$BKxxxx` | 东财板块指数 |

## 许可证边界与致谢

- **根目录与除 `ths-favorite/` 外的全部目录**（含 `src/agent_finance_kit/`、`em-favorite/`、`iwencai-chat/`、`skills/`、`examples/`、`tests/`）：采用 **MIT License**，完整文本见根目录 [LICENSE](LICENSE)。
- **`ths-favorite/` 子目录**：独立采用 **GNU General Public License v3.0 or later (GPL-3.0-or-later)**，完整文本见 [ths-favorite/LICENSE](ths-favorite/LICENSE)。根目录 MIT 代码仅通过独立子进程调用 `ths-favorite/main.py` CLI，不在进程内 `import` 其 Python 模块。
- **详细边界与上游致谢**：见 [NOTICE](NOTICE)。感谢 [`sunnysab/ths-favorite`](https://github.com/sunnysab/ths-favorite)（含 `@Kerwin1202` 等贡献者）与 [`zvtvz/eastmoneypy`](https://github.com/zvtvz/eastmoneypy) 的开源工作。

## 开发测试

```bash
uv run pytest -v tests
PYTHONPATH=ths-favorite uv run --no-project \
  --with pytest --with loguru --with cryptography --with requests --with tabulate --with wcwidth \
  pytest -v ths-favorite/tests
```
