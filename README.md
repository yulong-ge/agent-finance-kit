# Agent Finance Kit

一套面向 AI Agent 与本地研究者的中国 A 股脱敏复盘、自选与题材治理、只读模拟盘归因、异步投递分流与多平台自选工具集。

核心工作流包（`agent-finance-kit`）仅依赖 **Python 3.10+ 标准库**，默认离线、默认只读预览、遵循 fail-fast 原则，**不包含任何实盘下单能力**。

## 立即运行离线样例（可直接复制）

```bash
uv run agent-finance-kit demo --output-dir ./runtime/offline-demo
```

重复执行同一命令将自动验证幂等性（既有已验真报告优先复用，下游投递返回 `unchanged`，不会重复写入）：

```bash
uv run agent-finance-kit demo --output-dir ./runtime/offline-demo
```

## 工具与能力总览

| 模块 | 路径 | 说明 |
|------|------|------|
| **核心工作流 CLI/库** | [`src/agent_finance_kit/`](./src/agent_finance_kit) | 交易日与证据强校验、八章复盘生成与验真、ST/全角 ST 排除与多空互斥治理、只读模拟盘归因、盘中实时/盘后异步分流、视频授权与完整性分级、去重投递与下游独立重试 |
| **经验手册（中文）** | [`docs/astock-workflow-handbook.md`](./docs/astock-workflow-handbook.md) | 脱敏沉淀的复盘结构、分组裁决、七栏盯盘、模拟盘隔离与投递分流规范 |
| **离线合成样例** | [`examples/offline_demo/`](./examples/offline_demo) | 明确标注的人工构造数据，不含真实账户/自选/字幕/私有 ID |
| **防泄露扫描脚本** | [`scripts/scan_leaks.py`](./scripts/scan_leaks.py) | 检查凭据、私有路径、内网 IP、文档/群 ID、敏感文件名与图片元数据 |
| **同花顺自选工具** | [`ths-favorite/`](./ths-favorite) | 可选外接工具：同花顺分组查询/增删、Cookie 原子私有权限缓存（`0600`） |
| **东方财富自选工具** | [`em-favorite/`](./em-favorite) | 可选外接工具：东方财富自选 CRUD、环境变量配置、`--dry-run` 与 fail-fast 错误退出 |
| **问财 AI 对话** | [`iwencai-chat/`](./iwencai-chat) | 可选外接工具：纯标准库 SSE 流式接口、增量 UTF-8 解码与错误显式透出 |
| **Agent Skills** | [`skills/`](./skills) | `astock-review-workflow`、`portfolio-governance`、`finance-delivery-routing`、`long-image-portfolio-sync`、`ths-favorite`、`em-favorite`、`iwencai-chat` |

## 可直接运行 vs 可选外接服务 vs 未实测项

| 类别 | 内容 |
|------|------|
| **开箱即用（离线）** | `agent-finance-kit` 全部 CLI 与库能力（日历校验、双源证据校验、防跨日回填、八章报告生成与校验、四栏治理预览、隔离本地文件写入与备份回读、模拟盘归因、事件分流、视频授权/完整性分级、投递去重与下游重试、`scan_leaks.py`、`iwencai-chat` 离线 mock 测试、`em-favorite` `--dry-run` 与单元测试、`long-image-portfolio-sync` 只读预览与分块逻辑） |
| **可选外接服务与依赖** | 同花顺移动端账号或 Cookie（`ths-favorite` 依赖 `loguru`、`cryptography`、`requests`，CLI 可选 `tabulate`、`wcwidth`）；东方财富网页 Cookie（`em-favorite` 依赖 `requests`）；问财 Cookie（`iwencai-chat` 仅依赖标准库）；长图分块工具 `smart_chunk.py` 可选依赖 `Pillow`、`NumPy` |
| **未实测项与安全边界** | 离线开发与 GitHub CI **不执行**任何真实平台登录、线上 Cookie 校验、云端自选写入、群消息通知或付费内容抓取；所有云端写入必须由用户在本地显式授权、先备份再回读；**禁止实盘下单** |

## 安装与验证

```bash
# 安装核心包与开发测试依赖
uv sync --dev

# 运行核心离线测试套件
uv run pytest -v tests

# 运行 ths-favorite 单元测试
PYTHONPATH=ths-favorite uv run --no-project \
  --with pytest --with loguru --with cryptography --with requests --with tabulate --with wcwidth \
  pytest -v ths-favorite/tests

# 运行防泄露扫描
uv run python scripts/scan_leaks.py --tracked
```

## 许可证核对说明

当前仓库许可证元数据尚待维护者人工确认，本文如实记录核对现状（未擅自变更任何许可文件）：

- 根目录 [`LICENSE`](./LICENSE) 正文为 **MIT License** 文本，但末尾附有一行第三方来源说明，导致 GitHub `licenseInfo` 自动识别为 **`Other`**。
- [`ths-favorite/pyproject.toml`](./ths-favorite/pyproject.toml) 与 [`ths-favorite/README.md`](./ths-favorite/README.md) 明确声明 **`GPL-3.0-or-later`**（其致谢上游仓库未在 GitHub 元数据中声明标准 SPDX 许可证）。
- [`em-favorite/`](./em-favorite) 致谢参考的 `zvtvz/eastmoneypy` 在 GitHub 上为 **MIT**。
- 根目录新增核心包 `src/agent_finance_kit/` 仅依赖 Python 标准库，无新增第三方运行时依赖。
- **待人工确认**：是否需要按子目录拆分/明示许可证边界（例如保留 `ths-favorite` 的 `GPL-3.0-or-later` 并清理根目录 `LICENSE` 附注，使其正确被识别），请由仓库维护者决定。

## 致谢

- `sunnysab/ths-favorite` — 同花顺自选股工具原始参考
- `zvtvz/eastmoneypy` — 东方财富 API 参考
