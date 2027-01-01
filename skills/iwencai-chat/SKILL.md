---
name: iwencai-chat
description: 使用纯标准库 iwencai-chat 调用问财 AI SSE 流式对话接口（零第三方依赖），支持显式 Cookie 路径、增量 UTF-8 解码与 JSON 输出。
---

# 问财 AI 对话 (`iwencai-chat`)

## 依赖

零第三方依赖，仅需 Python 3.10+ 标准库。

## 获取 Cookie 与配置

1. 在浏览器打开 `https://www.iwencai.com/chat` 并登录。
2. 按 `F12` → `Network` → 发送任意提问 → 找到 `stream-query` 请求 → 复制 `Request Headers` 中的 `Cookie` 值（建议包含 `userid=`）。
3. 复制 `iwencai-chat/wencai_cookie.example.json` 为 `wencai_cookie.json`（权限设为 `0600`，切勿提交）并填入真实 Cookie。

配置解析顺序：

1. `--cookie-file <路径>`
2. 环境变量 `IWENCAI_COOKIE_FILE`
3. 当前工作目录下的 `./wencai_cookie.json`
4. `~/.config/agent-finance-kit/wencai_cookie.json`

## 常用命令

```bash
uv run python iwencai-chat/iwencai_chat.py --help
uv run python iwencai-chat/iwencai_chat.py --cookie-file ./wencai_cookie.json "今日市场量能变化"
uv run python iwencai-chat/iwencai_chat.py --no-deep --json "某标的筹码结构"
```

## 返回字段与安全边界

- `--json` 返回 `text`、`thinking_time`、`data_count`、`calc_count`、`session_id` 与前 5 条 SSE 事件摘要 `raw_sections`（出错时附带 `error`）。
- 拒绝空 Cookie 或模板占位文本；流中断或未返回正文均以非零码退出。
- 本工具仅用于自然语言问答查询，不含实盘下单功能。
