#!/usr/bin/env python3
"""
问财 AI 对话接口 (SSE 流式接口)

用法:
    uv run python iwencai_chat.py "某股票筹码分布"
    uv run python iwencai_chat.py --cookie-file /path/to/wencai_cookie.json "今日大盘走势"

依赖: Python 3 标准库（无第三方依赖）
认证: 环境变量 IWENCAI_COOKIE_FILE、当前目录 wencai_cookie.json，
      或 ~/.config/agent-finance-kit/wencai_cookie.json
"""

from __future__ import annotations

import argparse
import codecs
import json
import os
import secrets
import sys
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional


API_URL = "https://www.iwencai.com/gateway/aime/stream-query"
PLACEHOLDER_COOKIE = "从浏览器复制的问财 Cookie"


def resolve_default_cookie_file() -> str:
    env_path = os.environ.get("IWENCAI_COOKIE_FILE")
    if env_path:
        return os.path.expanduser(env_path)
    local_path = os.path.join(os.getcwd(), "wencai_cookie.json")
    if os.path.exists(local_path):
        return local_path
    return os.path.expanduser("~/.config/agent-finance-kit/wencai_cookie.json")


DEFAULT_COOKIE_FILE = resolve_default_cookie_file()


def load_cookie(cookie_file: str) -> str:
    """从 JSON 文件加载并校验 Cookie。"""
    with open(cookie_file, encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict):
        raise ValueError(f"Cookie 文件格式无效，期望 JSON 对象: {cookie_file}")
    cookie = data.get("cookie")
    if not isinstance(cookie, str) or not cookie.strip():
        raise ValueError(f"Cookie 文件缺少非空 'cookie' 字段: {cookie_file}")
    cleaned = cookie.strip()
    if cleaned == PLACEHOLDER_COOKIE:
        raise ValueError(f"Cookie 文件仍是占位文本，请填入真实 Cookie: {cookie_file}")
    return cleaned


def extract_user_id(cookie_str: str) -> str:
    """从 Cookie 字符串中提取 userid（兼容分号后有无空格）。"""
    for item in cookie_str.split(";"):
        segment = item.strip()
        if segment.startswith("userid="):
            return segment.split("=", 1)[1].strip()
    return ""


def _process_sse_line(
    raw_line: str,
    text_parts: List[str],
    raw_sections: List[Dict[str, Any]],
    meta: Dict[str, str],
) -> None:
    line = raw_line.strip()
    if not line.startswith("data:"):
        return
    json_str = line[5:].strip()
    if not json_str or json_str == "[DONE]":
        return
    try:
        event = json.loads(json_str)
    except json.JSONDecodeError:
        return
    if not isinstance(event, dict):
        return

    answer_path = str(event.get("answer_path", ""))
    if len(raw_sections) < 5:
        raw_sections.append({"answer_path": answer_path, "keys": sorted(event.keys())})

    if answer_path == "other/openAnswer":
        section = event.get("section")
        if isinstance(section, dict):
            text_answer = section.get("text_answer", "")
            if isinstance(text_answer, str) and text_answer:
                text_parts.append(text_answer)

    base = event.get("base_info")
    if isinstance(base, dict):
        for src_key, dst_key in (
            ("thinking_time", "thinking_time"),
            ("data_count", "data_count"),
            ("calc_count", "calc_count"),
        ):
            val = base.get(src_key)
            if val is not None and str(val) != "":
                meta[dst_key] = str(val)


def chat(question: str, cookie_str: str, deep_research: bool = True, timeout: int = 120) -> Dict[str, Any]:
    """调用问财 AI 对话接口，返回自然语言分析结果。"""
    if not question.strip():
        raise ValueError("question 不能为空")
    if not cookie_str.strip():
        raise ValueError("cookie_str 不能为空")

    session_id = secrets.token_hex(16)
    user_id = extract_user_id(cookie_str)

    payload = {
        "version": "3.4.1",
        "session_id": session_id,
        "user_id": user_id,
        "source": "Ths_iwencai_Xuangu",
        "input_type": "typewrite",
        "question": question,
        "deviceType": "browser",
        "add_info": {
            "merge_repeat": True,
            "async_generate_data": True,
            "urp": {"is_lowcode": 1, "component_version": "1.1.4"},
        },
        "entity_info": {},
        "events": [
            {"event_name": "auto_agent", "event_type": "user_input"},
            {
                "event_name": "ab_test",
                "event_type": "front_trigger",
                "content": {"deep_research": 1 if deep_research else 0},
            },
        ],
    }

    headers = {
        "Content-Type": "application/json",
        "Cookie": cookie_str,
        "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/146.0.0.0 Safari/537.36",
        "Referer": "https://www.iwencai.com/chat",
        "Origin": "https://www.iwencai.com",
        "Accept": "text/event-stream",
    }

    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(API_URL, data=data, headers=headers, method="POST")

    try:
        resp_ctx = urllib.request.urlopen(req, timeout=timeout)
    except urllib.error.HTTPError as exc:
        error_body = exc.read().decode("utf-8", errors="replace")[:500]
        return {"error": f"HTTP {exc.code}: {error_body}", "text": ""}
    except urllib.error.URLError as exc:
        return {"error": f"网络错误: {exc.reason}", "text": ""}

    text_parts: List[str] = []
    raw_sections: List[Dict[str, Any]] = []
    meta: Dict[str, str] = {"thinking_time": "", "data_count": "", "calc_count": ""}
    # Incremental decoding preserves UTF-8 multi-byte characters split across 4096-byte reads.
    decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
    buffer = ""
    stream_error: Optional[str] = None

    with resp_ctx as resp:
        while True:
            try:
                chunk = resp.read(4096)
            except Exception as exc:
                stream_error = f"流式读取中断: {exc}"
                break
            if not chunk:
                buffer += decoder.decode(b"", final=True)
                break
            buffer += decoder.decode(chunk, final=False)
            while "\n" in buffer:
                line, buffer = buffer.split("\n", 1)
                _process_sse_line(line, text_parts, raw_sections, meta)

    if buffer.strip():
        _process_sse_line(buffer, text_parts, raw_sections, meta)

    result: Dict[str, Any] = {
        "text": "".join(text_parts),
        "thinking_time": meta["thinking_time"],
        "data_count": meta["data_count"],
        "calc_count": meta["calc_count"],
        "session_id": session_id,
        "raw_sections": raw_sections,
    }
    if stream_error:
        result["error"] = stream_error
    return result


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="问财 AI 对话 - 获取自然语言分析回答",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例:
  uv run python iwencai_chat.py "某股票筹码分布"
  uv run python iwencai_chat.py --no-deep "今日大盘走势"
  uv run python iwencai_chat.py --json --cookie-file ./wencai_cookie.json "问题"
        """,
    )
    parser.add_argument("question", help="要问的问题")
    parser.add_argument(
        "--cookie-file",
        default=resolve_default_cookie_file(),
        help="Cookie 文件路径（默认读取 IWENCAI_COOKIE_FILE / ./wencai_cookie.json）",
    )
    parser.add_argument("--no-deep", action="store_true", help="关闭深度思考 (更快)")
    parser.add_argument("--timeout", type=int, default=120, help="超时秒数 (默认 120)")
    parser.add_argument("--json", action="store_true", help="输出 JSON 格式")
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if not os.path.exists(args.cookie_file):
        print(f"错误: Cookie 文件不存在: {args.cookie_file}", file=sys.stderr)
        print("请先在浏览器登录 www.iwencai.com 并导出 cookie，或设置 --cookie-file / IWENCAI_COOKIE_FILE", file=sys.stderr)
        return 1

    try:
        cookie_str = load_cookie(args.cookie_file)
        result = chat(
            question=args.question,
            cookie_str=cookie_str,
            deep_research=not args.no_deep,
            timeout=args.timeout,
        )
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 1

    if "error" in result:
        if args.json:
            print(json.dumps(result, ensure_ascii=False, indent=2))
        print(f"错误: {result['error']}", file=sys.stderr)
        return 1

    if not result["text"]:
        if args.json:
            print(json.dumps(result, ensure_ascii=False, indent=2))
        print("未获取到 AI 回答（可能需要权限或 Cookie 已失效）", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(result["text"])

    meta = []
    if result["thinking_time"]:
        meta.append(f"思考 {result['thinking_time']}秒")
    if result["data_count"]:
        meta.append(f"{result['data_count']} 条资料")
    if result["calc_count"]:
        meta.append(f"{result['calc_count']} 次计算")
    if meta:
        print(f"\n--- {' · '.join(meta)} ---", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
