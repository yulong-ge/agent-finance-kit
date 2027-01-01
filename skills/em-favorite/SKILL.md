---
name: em-favorite
description: 使用 em-favorite 管理东方财富自选股分组（查询、增删股票、置顶、分组 CRUD），支持 --dry-run 离线预览与环境变量配置。
---

# 东方财富自选股管理 (`em-favorite`)

## 依赖安装

```bash
uv sync --extra em
```

或免安装项目直接运行：`uv run --with requests python em-favorite/main.py --help`。

## 配置与解析顺序

1. 环境变量 `EMFAVORITE_HOME` 指向目录下的 `config.json`
2. 当前工作目录下的 `./config.json`
3. `~/.config/agent-finance-kit/em-favorite/config.json`

运行 `uv run --extra em python em-favorite/main.py login` 交互式粘贴浏览器 Cookie（从 `https://quote.eastmoney.com/zixuan` 的 `myfavor.eastmoney.com` 请求头复制，自动设 `0600` 权限）；或复制 `em-favorite/config.example.json` 为 `config.json` 后填写。

## 常用命令

```bash
# 离线预览（无需 Cookie，不发网络请求）
uv run --extra em python em-favorite/main.py stockadd -g "观察池" 600519.SH 000001.SZ --dry-run
uv run --extra em python em-favorite/main.py stockdel -g "观察池" 600519.SH --dry-run
uv run --extra em python em-favorite/main.py stocktop -g "观察池" 600519.SH --dry-run
uv run --extra em python em-favorite/main.py groupadd "新能源" --dry-run
uv run --extra em python em-favorite/main.py groupdel "新能源" --dry-run
uv run --extra em python em-favorite/main.py grouprename "旧名" "新名" --dry-run

# 在线校验与查询（需有效 Cookie）
uv run --extra em python em-favorite/main.py verify
uv run --extra em python em-favorite/main.py list
uv run --extra em python em-favorite/main.py listgroup -g "观察池"
```

## 错误处理与安全边界

- 无论 CLI 还是 `PortfolioManager` API，HTTP 非 200、网络错误、非法 JSON/JSONP 及业务状态 `state != 0` 均抛出 `EastMoneyError` 并以非零码退出。
- 写操作前建议先用 `--dry-run` 预览确认；本工具不含实盘下单功能。
