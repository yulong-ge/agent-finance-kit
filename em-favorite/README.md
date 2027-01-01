# em-favorite

东方财富自选股管理工具（MIT License），基于 `myfavor.eastmoney.com/v4/webouter/` JSONP 接口实现，支持 A 股、港股、美股、ETF、北交所与板块的分组查询及维护（不含实盘下单功能）。

## 安装依赖

在仓库根目录执行：

```bash
uv sync --extra em
```

或免安装项目直接运行：

```bash
uv run --with requests python em-favorite/main.py --help
```

## 获取 Cookie 与配置

1. 打开浏览器访问 `https://quote.eastmoney.com/zixuan` 并登录东方财富账号。
2. 按 `F12` 打开开发者工具 → `Network` → 刷新页面 → 选中发往 `myfavor.eastmoney.com` 的任意请求 → 复制完整 `Cookie` 请求头。
3. 运行交互式配置（写入权限自动设为 `0600`）：

```bash
uv run --extra em python em-favorite/main.py login
```

或手动复制模板 `em-favorite/config.example.json` 为 `config.json` 并填入 `cookie` 字段。

配置文件按以下顺序解析：

1. 环境变量 `EMFAVORITE_HOME` 指向目录下的 `config.json`
2. 当前工作目录下的 `./config.json`
3. `~/.config/agent-finance-kit/em-favorite/config.json`

## 完整命令列表

| 命令 | 说明 | 支持 `--dry-run` |
|---|---|---|
| `login` | 交互式保存 Cookie 并立即验证 | 否 |
| `verify` | 校验当前 Cookie 是否有效并预览前 10 个分组 | 否 |
| `list` | 列出全部自选分组及股票数量 | 否 |
| `listgroup -g <分组名>` | 列出指定分组内的股票代码与市场 | 否 |
| `stockadd -g <分组名> <代码...>` | 向分组添加一只或多只证券 | 是 |
| `stockdel -g <分组名> <代码...>` | 从分组删除一只或多只证券 | 是 |
| `stocktop -g <分组名> <代码>` | 将指定证券在分组内置顶 | 是 |
| `groupadd <分组名>` | 创建自选分组 | 是 |
| `groupdel <分组名> [-f]` | 删除自选分组（`-f/--force` 跳过交互确认） | 是 |
| `grouprename <旧名> <新名>` | 重命名自选分组 | 是 |

## 常用示例

```bash
# 离线预览（无需 Cookie，不发网络请求）
uv run --extra em python em-favorite/main.py stockadd -g "自选股" 600519.SH 000001.SZ --dry-run
uv run --extra em python em-favorite/main.py stocktop -g "自选股" 600519.SH --dry-run

# 在线查询（需有效 Cookie）
uv run --extra em python em-favorite/main.py verify
uv run --extra em python em-favorite/main.py list
uv run --extra em python em-favorite/main.py listgroup -g "自选股"
```

输出格式示例（以下分组名、ID 与成员均为脱敏示例）：

```text
共 2 个自选分组:

| 分组名 | ID | 股票数 | 来源 |
|--------|----|--------|------|
| 自选股 | 123456 | 2 | 0 |
| 观察池 | 234567 | 1 | 0 |
```

## Python API 与错误处理

`PortfolioManager` 对 HTTP 非 200、网络异常、非法 JSON/JSONP 以及业务状态 `state != 0` 均抛出 `EastMoneyError`：

```python
import sys
sys.path.insert(0, "em-favorite")

from main import EastMoneyError, PortfolioManager

pm = PortfolioManager()
try:
    groups = pm.get_groups()
    pm.add_stock("观察池", "600519.SH")
except EastMoneyError as exc:
    print(f"调用失败: {exc}")
```

## 代码格式映射

| 输入示例 | 转换结果 | 说明 |
|---|---|---|
| `600519.SH` / `sh688001` | `1$600519` / `1$688001` | 沪市主板、科创板、沪 ETF、沪 B 股 |
| `000001.SZ` / `920001.BJ` | `0$000001` / `0$920001` | 深市主板、创业板、深 ETF、北交所 |
| `00700.HK` | `116$00700` | 港股 |
| `AAPL`（`entity_type="stockus"`） | `105$AAPL` | 美股 |
| `BK1003` | `90$BK1003` | 东财板块 |

## 常见问题

- **`ModuleNotFoundError: No module named 'requests'`**：请先执行 `uv sync --extra em`，或使用 `uv run --with requests python em-favorite/main.py ...`。
- **提示响应非有效 JSON/JSONP**：通常是 Cookie 过期被重定向到登录页，重新复制浏览器 Cookie 后执行 `verify`。
