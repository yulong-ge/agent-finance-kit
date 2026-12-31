# 人工构造离线样例说明

本目录所有文件均为**人工构造的虚构离线测试数据**（`is_synthetic: true`），不含任何真实账户、真实自选、私有链接、原始字幕或付费教学内容。

| 文件 | 用途 |
|------|------|
| `calendar.txt` | 示例交易日历（2026-06-08 至 2026-06-19 工作日） |
| `market_bundle.json` | 异动主源、同日独立核验行情、ST/全角 ST 示例、公开观点与分离脚注 |
| `portfolio_state.json` | 本地自选与分组状态（含手管保护组 `波段`、`识别度抱团`） |
| `sim_account.json` | 只读模拟盘快照（资金、持仓、委托、成交与历史账本） |
| `events_feed.json` | 盘中实时 vs 盘后异步分流事件与三种视频授权分级示例 |

## 替换为自有本地数据

在本地工作目录中按相同 JSON 结构准备自有数据文件，并通过 CLI 指定路径（建议输出写入已被 `.gitignore` 忽略的 `./runtime/` 目录）：

```bash
uv run agent-finance-kit review \
  --calendar-file ./runtime/calendar.txt \
  --bundle ./runtime/market_bundle.json \
  --portfolio ./runtime/portfolio_state.json \
  --sim ./runtime/sim_account.json \
  --archive-dir ./runtime/archive
```
