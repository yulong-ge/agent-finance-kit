---
name: finance-delivery-routing
description: 按原帖发布时间分流盘中实时与盘后异步阅读通道，校验证件授权与视频完整性分级，并执行归档去重与下游独立重试。
---

# 财经事件分流与异步投递

## 核心规则

- 动态事件一律按**原帖发布时间**判定，禁止按抓取时间分流。
- 窗口：上次已验真复盘输出时间至随后北京时间 `15:00` 前的新动态走 `realtime`；盘后动态、复盘报告、盘后视频与教学视频走 `async_reader`。
- 视频输入必须已获授权；区分 `full`（完整）、`full_subtitle`（全字幕不完整）、`authorized_preview`（获准试看不完整）并显式输出不完整提示。
- 投递失败时仅重试下游账本，不重做或覆盖已验真上游归档。

## 常用命令

```bash
# 校验事件分流与视频授权分级
uv run agent-finance-kit route \
  --events ./examples/offline_demo/events_feed.json \
  --archive-dir ./runtime/offline-demo/archive

# 仅重试下游失败/挂起条目
uv run agent-finance-kit deliver \
  --state-dir ./runtime/offline-demo/delivery_state \
  --outbox-dir ./runtime/offline-demo/outbox \
  --retry-only
```

## 安全边界

- 本地离线通道仅写入指定输出目录，不连接真实群聊、订阅源或生产通知服务。
