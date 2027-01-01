# 同花顺自选股管理工具 (`ths-favorite`)

用于管理同花顺自选股的独立 GPL-3.0-or-later 子包，支持账号密码移动端登录（或显式 Cookie 注入）、查询/增删分组与股票、创建问财动态分组、分享分组链接，以及结构化 `--json` 输出（不含实盘下单功能）。

## 项目功能

- 通过同花顺账号密码（CLI 参数或 `--credentials-file`）调用移动端登录流程获取会话 Cookie，或显式注入 Cookie
- 获取全部自选股分组并自动附带 `selfstock_detail` 接口的加入价格/时间
- 将“我的自选”作为虚拟分组（ID: `__selfstock__`）统一暴露
- 支持静态分组与问财动态分组（`group add -q/--question`）创建及删除
- 向指定分组添加/删除股票，生成短期分享链接
- `list --json` / `list -g <分组> --json` / `self list --json` 输出结构化 JSON，供外部编排脚本以子进程方式调用
- 本地缓存自选股数据与会话 Cookie（权限 `0600`）

> 同花顺的“自选列表更新推送”依赖基于 TCP 长连接的 v4 协议，本工具不提供长连接推送，建议按需定时刷新分组。

## 安装方法（推荐使用 `uv`）

在 `agent-finance-kit` 仓库内进入本目录创建独立虚拟环境：

```bash
cd ths-favorite
uv venv .venv
uv pip install --python .venv/bin/python -e ".[cli]"
```

仅作为 Python 库调用时可省略 `[cli]` extra：

```bash
uv pip install --python .venv/bin/python -e .
```

运行测试：

```bash
PYTHONPATH=. .venv/bin/pytest -v tests
```

## 快速开始

### 1. 账号密码或凭据文件登录

方式 A：直接传入参数：

```bash
.venv/bin/python main.py --username 13300000000 --password yourpass list
```

方式 B：使用 `ths_credentials.json` 凭据文件（推荐，避免密码留在 shell 历史中）：

```bash
cp ths_credentials.example.json ths_credentials.json
chmod 600 ths_credentials.json
# 编辑填写 username 和 password 后执行：
.venv/bin/python main.py --credentials-file ths_credentials.json list
```

也可通过环境变量 `THS_CREDENTIALS_FILE` 指定默认凭据文件路径。登录成功后会话 Cookie 会以 `0600` 权限原子写入缓存文件。

### 2. 复用缓存与结构化输出

```bash
.venv/bin/python main.py list
.venv/bin/python main.py list --json
.venv/bin/python main.py list -g "观察池"
.venv/bin/python main.py self list
```

### 3. Python API

```python
from service import PortfolioManager

with PortfolioManager(
    username="your_account",
    password="your_password",
) as portfolio:
    groups = portfolio.get_all_groups()
    self_group = portfolio.get_self_stocks()
    print(len(groups), len(self_group.items))
```

显式注入 Cookie：

```python
from service import PortfolioManager

with PortfolioManager(cookies="userid=...; sessionid=...") as portfolio:
    groups = portfolio.get_all_groups()
    print(groups.keys())
```

## 常用命令

```bash
# 查看分组（表格或 JSON）
.venv/bin/python main.py list
.venv/bin/python main.py list --json
.venv/bin/python main.py list -g "消费"
.venv/bin/python main.py self list

# 添加 / 删除股票
.venv/bin/python main.py stock add "消费" 600519.SH
.venv/bin/python main.py stock del "消费" 600519.SH
.venv/bin/python main.py stock add "我的自选" 600519.SH
.venv/bin/python main.py stock del "我的自选" 600519.SH

# 分组管理（含问财动态分组）
.venv/bin/python main.py group add "长线跟踪"
.venv/bin/python main.py group add "均线多头" -q "连续3日站上20日均线"
.venv/bin/python main.py group del "消费"
.venv/bin/python main.py group share "消费" 604800
```

更完整的 CLI / API 参数说明见 [使用指南](TUTORIAL.md)。

## 认证、缓存与环境变量

`PortfolioManager` 按传入参数决定认证方式：

- 同时提供 `username` 和 `password`：调用移动端登录流程获取 Cookie。
- 通过 CLI `--credentials-file` 或环境变量 `THS_CREDENTIALS_FILE`：从 JSON 文件读取 `username` 与 `password`。
- 仅提供 `username`：读取该账号对应的缓存，未命中时报错提示补充密码。
- 提供 `cookies`：直接复用显式传入的 Cookie。
- 未提供认证参数：读取最近一次有效的凭据缓存；未命中时保持未登录态。

缓存与设备标识配置：

- Cookie 缓存默认文件名为 `ths_cookie_cache.json`，可通过 `--cookie-cache`、`THS_COOKIE_CACHE` 或 `THS_CACHE_DIR` 覆盖，默认有效期 24 小时，仅保存 Cookie 与时间戳（不落盘明文密码），文件权限为 `0600`。
- 分组缓存与“我的自选”缓存分别为 `ths_favorite_cache.json` 与 `ths_self_stock_cache.json`，同样受 `THS_CACHE_DIR` 或 `THS_GROUP_CACHE` / `THS_SELF_STOCK_CACHE` 控制。
- 移动端登录请求中的默认合成设备标识可通过 `THS_DEVICE_IMEI`（Base64 字符串）覆盖。
- 网页端浏览器导出的 Cookie 与移动端 API（`ugc.10jqka.com.cn`）不互通；遇到 `401` 时需通过本工具的移动端登录流程获取 Cookie。

## 股票代码与市场后缀

格式为 `code.market`，常用市场缩写与 [constant.py](constant.py) 保持一致：

| 后缀 | 内部代码 | 含义 |
|---|---|---|
| `SH` | `17` | 上海证券交易所 |
| `SHETF` | `20` | 上交所 ETF |
| `SZ` | `33` | 深圳证券交易所 |
| `SZETF` | `36` | 深交所 ETF |
| `CYB` | `38` | 创业板 |
| `KC` | `18` | 科创板 |
| `BJ` | `71` | 北京证券交易所 |
| `HK` | `55` | 香港联合交易所 |
| `US` | `61` | 美股 |
| `ZS` | `48` | 指数 |
| `JJ` | `39` | 基金 |
| `ZQ` | `45` | 债券 |

## 注意事项

- “我的自选”（ID: `__selfstock__`）使用基于 Cookie 的自选接口（`t.10jqka.com.cn`），复用当前会话 Cookie。
- 若 `selfstock_detail` 接口临时失败，`get_all_groups()` 与 `get_self_stocks()` 仍返回基础股票列表，仅缺少加入价格与时间增强信息。
- 批量增删前请先备份全量分组快照，建议使用根目录 `agent-finance-kit sync-apply --backend ths` 通过子进程护栏执行。

## 授权协议与致谢

本子目录基于 [sunnysab/ths-favorite](https://github.com/sunnysab/ths-favorite)（含 `@Kerwin1202` 等贡献）衍生维护，独立采用 **GNU General Public License v3.0 or later (GPL-3.0-or-later)** 授权。完整许可文本见本目录 [LICENSE](LICENSE)。
