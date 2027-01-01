# `ths-favorite` 使用指南

本文档说明 `ths-favorite` 独立子包的 CLI 参数、动态分组、凭据文件与 Python API 用法。

## 1. 命令行工具

### 1.1 安装与入口

在仓库根目录进入 `ths-favorite/` 创建独立环境（推荐 `uv`）：

```bash
cd ths-favorite
uv venv .venv
uv pip install --python .venv/bin/python -e ".[cli]"
```

仅作库调用时省略 `[cli]` extra：

```bash
uv pip install --python .venv/bin/python -e .
```

所有命令通过 `.venv/bin/python main.py <command>` 调用，可使用 `--help` 查看帮助。

### 1.2 全局选项与环境变量

| 选项 / 环境变量 | 默认值 | 说明 |
| --- | --- | --- |
| `--username` / `--password` | `None` | 同时提供时执行移动端登录；仅提供 `--username` 时尝试读取该账号缓存。 |
| `--credentials-file` / `THS_CREDENTIALS_FILE` | `None` | 读取包含 `username`、`password` 的 JSON 文件（模板见 `ths_credentials.example.json`）。 |
| `--cookie-cache` / `THS_COOKIE_CACHE` | `ths_cookie_cache.json` | 覆盖 Cookie 缓存路径，有效期 24 小时，文件权限 `0600`。 |
| `THS_CACHE_DIR` | 当前目录 | 统一设置 Cookie、分组与“我的自选”缓存存放目录。 |
| `THS_DEVICE_IMEI` | 内置合成值 | 覆盖移动端登录请求的 Base64 设备标识。 |

### 1.3 子命令总览

| 子命令 | 作用 | 关键参数 |
| --- | --- | --- |
| `list` | 列出所有分组，或使用 `-g/--group` 查看单个分组内股票。 | `-g/--group <名称或ID>`、`--json` |
| `self list` | 列出“我的自选”虚拟分组中的股票。 | `--json` |
| `group add` | 新建静态分组，或传入 `-q` 创建问财动态分组。 | `name`：分组名称；`-q/--question <条件>`（可选） |
| `group del` | 删除现有分组（不可恢复）。 | `group`：名称或 ID |
| `group share` | 分享分组生成临时链接。 | `group`：名称或 ID；`valid_time`：有效期秒数 |
| `stock add` | 向分组添加股票。 | `group`：名称或 ID；`stock`：`代码.市场`（如 `600519.SH`） |
| `stock del` | 从分组删除股票。 | 与 `stock add` 相同 |

### 1.4 命令示例

```bash
# 使用凭据文件列出全部分组（表格或 JSON）
.venv/bin/python main.py --credentials-file ths_credentials.json list
.venv/bin/python main.py --credentials-file ths_credentials.json list --json

# 查看单个分组或“我的自选”
.venv/bin/python main.py list -g "消费"
.venv/bin/python main.py list -g 0_35 --json
.venv/bin/python main.py self list

# 增删股票
.venv/bin/python main.py stock add "消费" 600519.SH
.venv/bin/python main.py stock del "消费" 600519.SH
.venv/bin/python main.py stock add "我的自选" 600519.SH

# 静态分组与问财动态分组
.venv/bin/python main.py group add "长线跟踪"
.venv/bin/python main.py group add "均线多头" -q "连续3日站上20日均线"
.venv/bin/python main.py group del "消费"
.venv/bin/python main.py group share "长线跟踪" 604800
```

## 2. Python API

### 2.1 初始化 `PortfolioManager`

```python
from service import PortfolioManager

with PortfolioManager(
    username="13300000000",
    password="yourpass",
    cookie_cache_path="/tmp/ths_cookie_cache.json",
    cookie_cache_ttl_seconds=24 * 3600,
) as ths:
    ...
```

- 直接传入 `cookies`（字符串或字典）时跳过登录流程。
- 可通过 `api_client` 注入已配置的 `ApiClient` 实例。

### 2.2 缓存策略

- Cookie 缓存仅保存 Cookie 与时间戳，不保存明文密码，默认原子写入并设置 `0600` 权限。
- 分组列表缓存在 `ths_favorite_cache.json`，`get_all_groups(use_cache=True)` 在网络失败时可回退读取内存缓存。
- “我的自选”缓存在 `ths_self_stock_cache.json`，默认名称为 `我的自选`、保留 ID 为 `__selfstock__`。

### 2.3 常用方法

| 方法 | 说明 | 返回值 |
| --- | --- | --- |
| `get_all_groups(use_cache=False, include_self_stocks=False)` | 拉取并解析所有分组；可选并入“我的自选”。 | `Dict[str, StockGroup]` |
| `get_self_stocks(refresh=False, name=None)` | 拉取“我的自选”虚拟分组。 | `StockGroup` |
| `add_item_to_group(group, symbol)` | 添加股票，`symbol` 需带市场后缀（如 `000001.SZ`）。 | API 响应字典 |
| `delete_item_from_group(group, symbol)` | 删除股票。 | API 响应字典 |
| `add_group(name, question="")` | 创建静态分组（`question` 为空）或问财动态分组。 | API 响应字典 |
| `delete_group(group)` | 删除分组（不可恢复）。 | API 响应字典 |
| `share_group(group, valid_time)` | 创建有效期为 `valid_time` 秒的分享链接。 | `dict`（含 `share_url`） |
| `refresh_selfstock_detail(force=False)` | 刷新加入价格/时间缓存。 | 版本号或 `None` |
| `get_item_snapshot("600519.SH")` | 读取指定股票的加入价格/时间。 | `dict` 或 `None` |

### 2.4 错误处理

网络异常与业务错误分别抛出 `THSNetworkError` 与 `THSAPIError`：

```python
from exceptions import THSAPIError, THSNetworkError

try:
    ths.add_item_to_group("消费", "600519.SH")
except THSNetworkError as exc:
    print("网络异常:", exc)
except THSAPIError as exc:
    print("业务失败:", exc)
```
