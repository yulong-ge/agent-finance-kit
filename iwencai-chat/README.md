# iwencai-chat

问财 AI 流式对话命令行工具（MIT License），仅依赖 Python 3 标准库，通过 Server-Sent Events（SSE）协议调用 `www.iwencai.com/gateway/aime/stream-query` 并使用增量 UTF-8 解码器拼接回答（不含实盘下单功能）。

## 依赖

零第三方依赖，仅需 Python >= 3.10。

## 获取 Cookie 与配置

1. 打开浏览器访问 `https://www.iwencai.com/chat` 并登录账号。
2. 按 `F12` 打开开发者工具 → `Network` → 在页面发送一条测试提问。
3. 找到 `stream-query` 请求 → 在 `Request Headers` 中复制完整 `Cookie` 值（建议包含 `userid=` 字段）。
4. 复制模板 `iwencai-chat/wencai_cookie.example.json` 为 `wencai_cookie.json`，将 `cookie` 字段替换为真实值，并将文件权限设为 `0600`：

```bash
cp iwencai-chat/wencai_cookie.example.json wencai_cookie.json
chmod 600 wencai_cookie.json
```

Cookie 文件按以下顺序解析：

1. `--cookie-file <路径>`
2. 环境变量 `IWENCAI_COOKIE_FILE`
3. 当前工作目录下的 `./wencai_cookie.json`
4. `~/.config/agent-finance-kit/wencai_cookie.json`

## 命令与选项

```bash
uv run python iwencai-chat/iwencai_chat.py --help
uv run python iwencai-chat/iwencai_chat.py --cookie-file ./wencai_cookie.json "今日大盘量能变化"
uv run python iwencai-chat/iwencai_chat.py --no-deep --json "某标的筹码结构"
```

| 选项 | 默认值 | 说明 |
|---|---|---|
| `question` | 必填 | 提交给问财 AI 的自然语言问题 |
| `--cookie-file` | 按解析顺序查找 | 显式指定 Cookie JSON 文件路径 |
| `--no-deep` | 关闭（即默认开启深度思考） | 关闭深度思考模式，缩短等待时间 |
| `--timeout` | `120` | HTTP 请求与流读取超时秒数 |
| `--json` | 关闭 | 以 JSON 格式打印完整结果与元信息 |

## JSON 输出字段说明

| 字段 | 类型 | 说明 |
|---|---|---|
| `text` | `string` | 拼接后的 `other/openAnswer` 正文内容 |
| `thinking_time` | `string` | 接口返回的思考耗时（秒） |
| `data_count` | `string` | 引用的资料条数 |
| `calc_count` | `string` | 执行的计算次数 |
| `session_id` | `string` | 本次请求生成的随机 32 位十六进制会话标识 |
| `raw_sections` | `array` | 前 5 个 SSE 事件的 `answer_path` 与顶层键摘要（便于排查协议变更） |
| `error` | `string`（仅异常时） | HTTP 错误、网络错误或流式读取中断原因 |

脱敏输出格式示例（以下数值与文本均为示例格式）：

```json
{
  "text": "示例回答：当前市场成交额较上一交易日小幅放大，权重与成长板块轮动加快。",
  "thinking_time": "12",
  "data_count": "18",
  "calc_count": "3",
  "session_id": "00000000000000000000000000000000",
  "raw_sections": [
    {
      "answer_path": "other/openAnswer",
      "keys": ["answer_path", "base_info", "section"]
    }
  ]
}
```

## 常见问题

- **提示未获取到 AI 回答**：Cookie 已失效或当前账号无对应对话权限。重新在浏览器抓取 `stream-query` 请求的 `Cookie` 后重试。
- **提示流式读取中断**：网络抖动或服务端提前关闭连接。可尝试加上 `--no-deep` 或增大 `--timeout`。
- **提示占位文本或格式无效**：确认 JSON 文件根节点为对象且 `cookie` 字段为非空真实字符串。
