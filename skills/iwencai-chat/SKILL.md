---
name: iwencai-chat
description: 使用 iwencai-chat 通过纯标准库调用问财 AI SSE 流式对话接口（无第三方依赖），支持显式 Cookie 路径与分块 UTF-8 解码。
---

# 问财 AI 对话 (iwencai-chat)

## 配置解析顺序

1. `--cookie-file` 显式参数
2. 环境变量 `IWENCAI_COOKIE_FILE`
3. 当前工作目录下的 `./wencai_cookie.json`
4. `~/.config/agent-finance-kit/wencai_cookie.json`

复制 `iwencai-chat/wencai_cookie.example.json` 为 `wencai_cookie.json` 后填入 Cookie，切勿提交。

## 常用命令

```bash
uv run python iwencai-chat/iwencai_chat.py --cookie-file ./wencai_cookie.json "今日市场热点梳理"
uv run python iwencai-chat/iwencai_chat.py --no-deep --json "某标的筹码结构"
```

## 边界说明

- 纯 Python 标准库实现，无第三方依赖。
- 拒绝空 Cookie 或占位文本；流式中断或返回空正文均返回非零退出码。
- 离线 CI 仅用 mock SSE 流测试解码与错误处理，不连接真实线上服务。
