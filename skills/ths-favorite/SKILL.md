---
name: ths-favorite
description: 使用 ths-favorite（独立 GPL-3.0-or-later 子包）管理同花顺自选股分组（查询、JSON 输出、增删股票、创建静态或问财动态分组、分享链接），支持凭据文件与 0600 权限 Cookie 缓存。
---

# 同花顺自选股管理 (`ths-favorite`)

## 安装（独立环境，推荐 `uv`）

```bash
cd ths-favorite
uv venv .venv
uv pip install --python .venv/bin/python -e ".[cli]"
```

运行离线测试：

```bash
PYTHONPATH=. .venv/bin/pytest -v tests
```

## 认证与配置

- **凭据文件**：复制 `ths-favorite/ths_credentials.example.json` 为 `ths_credentials.json`（权限设为 `0600`，切勿提交），通过 `--credentials-file ths-favorite/ths_credentials.json` 或环境变量 `THS_CREDENTIALS_FILE` 传入。
- **直接参数**：也可使用 `--username <账号> --password <密码>`。
- **Cookie 缓存**：自动以 `0600` 权限原子写入 `ths_cookie_cache.json`（仅保存 Cookie 与时间戳，不落盘明文密码）；可通过 `--cookie-cache`、`THS_COOKIE_CACHE` 或 `THS_CACHE_DIR` 指定路径。
- **网页与移动端不互通**：浏览器网页端导出的 Cookie 无法用于移动端接口（`ugc.10jqka.com.cn`）。若遇 `401`，请使用本工具的移动端账号密码登录流程刷新 Cookie。

## 常用命令（仓库根目录执行）

```bash
# 查看全部分组（表格或 JSON）
ths-favorite/.venv/bin/python ths-favorite/main.py --credentials-file ths-favorite/ths_credentials.json list
ths-favorite/.venv/bin/python ths-favorite/main.py --credentials-file ths-favorite/ths_credentials.json list --json

# 查看单个分组或“我的自选”
ths-favorite/.venv/bin/python ths-favorite/main.py list -g "<分组名或ID>"
ths-favorite/.venv/bin/python ths-favorite/main.py self list

# 增删股票（市场后缀见 ths-favorite/constant.py：SH/SZ/BJ/CYB/KC/SHETF/SZETF/HK/US）
ths-favorite/.venv/bin/python ths-favorite/main.py stock add "<分组名>" 600519.SH
ths-favorite/.venv/bin/python ths-favorite/main.py stock del "<分组名>" 600519.SH

# 创建静态分组与问财动态分组
ths-favorite/.venv/bin/python ths-favorite/main.py group add "长线跟踪"
ths-favorite/.venv/bin/python ths-favorite/main.py group add "均线多头" -q "连续3日站上20日均线"
```

## 安全边界与许可

- 批量修改前请先备份全量分组快照，并通过根目录 `agent-finance-kit sync-apply --backend ths`（子进程调用，默认只读预览 + `--execute --confirm-write --backup-dir` + `--protected-groups`）执行。
- 禁止在未获用户确认时删除分组或修改用户指定保护组。
- `ths-favorite/` 独立适用 GPL-3.0-or-later（完整正文见 `ths-favorite/LICENSE`），不含实盘下单功能。
