#!/usr/bin/env python3
"""
问财 AI 对话接口 (逆向自 iwencai.com 网页版)

通过 SSE 流式接口调用问财 AI 大模型，获取自然语言分析回答。
与 pywencai / openapi 不同，这个接口返回的是 AI 生成的文字分析，而非纯数据表格。

用法:
    python3 iwencai_chat.py "贵州茅台怎么样"
    python3 iwencai_chat.py --cookie-file ~/.hermes/tools/wencai_cookie.json "宁德时代筹码分布"

依赖: Python3 标准库 (无第三方依赖)
认证: 需要问财 cookie (同 pywencai，~/.hermes/tools/wencai_cookie.json)
"""

import argparse
import json
import os
import secrets
import sys
import urllib.error
import urllib.request


API_URL = "https://www.iwencai.com/gateway/aime/stream-query"
DEFAULT_COOKIE_FILE = os.path.expanduser("~/.hermes/tools/wencai_cookie.json")


def load_cookie(cookie_file: str) -> str:
    """从 JSON 文件加载 cookie"""
    with open(cookie_file) as f:
        data = json.load(f)
    return data["cookie"]


def extract_user_id(cookie_str: str) -> str:
    """从 cookie 中提取 user_id"""
    for item in cookie_str.split("; "):
        if item.startswith("userid="):
            return item.split("=", 1)[1]
    return ""


def chat(question: str, cookie_str: str, deep_research: bool = True, timeout: int = 120) -> dict:
    """
    调用问财 AI 对话接口，返回自然语言分析结果。

    Args:
        question: 用户问题
        cookie_str: Cookie 字符串
        deep_research: 是否启用深度思考 (默认 True)
        timeout: 超时秒数 (默认 120，AI 生成可能较慢)

    Returns:
        {
            "text": str,          # AI 生成的完整自然语言文本
            "thinking_time": str, # 思考耗时
            "data_count": str,    # 参考资料数
            "calc_count": str,    # 计算次数
            "session_id": str,    # 会话 ID
            "raw_sections": list, # 原始 SSE 事件 (调试用)
        }
    """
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

    data = json.dumps(payload).encode()
    req = urllib.request.Request(API_URL, data=data, headers=headers, method="POST")

    try:
        resp = urllib.request.urlopen(req, timeout=timeout)
    except urllib.error.HTTPError as e:
        error_body = e.read().decode("utf-8", errors="replace")[:500]
        return {"error": f"HTTP {e.code}: {error_body}", "text": ""}
    except urllib.error.URLError as e:
        return {"error": f"网络错误: {e.reason}", "text": ""}

    # 解析 SSE 流
    text_parts = []  # 最终文字
    thinking_time = ""
    data_count = ""
    calc_count = ""
    raw_sections = []
    buffer = ""

    while True:
        try:
            chunk = resp.read(4096)
        except Exception:
            break
        if not chunk:
            break

        buffer += chunk.decode("utf-8", errors="replace")

        # 处理完整的 SSE 行
        while "\n" in buffer:
            line, buffer = buffer.split("\n", 1)
            line = line.strip()
            if not line.startswith("data:"):
                continue

            json_str = line[5:].strip()
            if not json_str:
                continue

            try:
                event = json.loads(json_str)
            except json.JSONDecodeError:
                continue

            answer_path = event.get("answer_path", "")

            # 收集 AI 生成的文字内容 (answer_path=other/openAnswer)
            if answer_path == "other/openAnswer":
                section = event.get("section", {})
                # 文字在 text_answer 字段中（流式逐字推送）
                text_answer = section.get("text_answer", "")
                if text_answer:
                    text_parts.append(text_answer)

            # 提取元信息 (answer_path=logs/baseInfo)
            if "base_info" in event:
                base = event.get("base_info", {})
                ti = base.get("thinking_time")
                if ti:
                    thinking_time = str(ti)
                dc = base.get("data_count")
                if dc:
                    data_count = str(dc)
                cc = base.get("calc_count")
                if cc:
                    calc_count = str(cc)

    full_text = "".join(text_parts)

    return {
        "text": full_text,
        "thinking_time": thinking_time,
        "data_count": data_count,
        "calc_count": calc_count,
        "session_id": session_id,
        "raw_sections": raw_sections[:5],  # 只保留前5个用于调试
    }


def main():
    parser = argparse.ArgumentParser(
        description="问财 AI 对话 - 获取自然语言分析回答",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例:
  python3 iwencai_chat.py "贵州茅台怎么样"
  python3 iwencai_chat.py "宁德时代目前的筹码分布情况"
  python3 iwencai_chat.py --no-deep "今日大盘走势"
  python3 iwencai_chat.py --json "比亚迪最近的业绩怎么样"
        """,
    )
    parser.add_argument("question", help="要问的问题")
    parser.add_argument("--cookie-file", default=DEFAULT_COOKIE_FILE, help="Cookie 文件路径")
    parser.add_argument("--no-deep", action="store_true", help="关闭深度思考 (更快)")
    parser.add_argument("--timeout", type=int, default=120, help="超时秒数 (默认 120)")
    parser.add_argument("--json", action="store_true", help="输出 JSON 格式")

    args = parser.parse_args()

    if not os.path.exists(args.cookie_file):
        print(f"错误: Cookie 文件不存在: {args.cookie_file}", file=sys.stderr)
        print("请先在浏览器登录 www.iwencai.com 并导出 cookie", file=sys.stderr)
        sys.exit(1)

    cookie_str = load_cookie(args.cookie_file)

    result = chat(
        question=args.question,
        cookie_str=cookie_str,
        deep_research=not args.no_deep,
        timeout=args.timeout,
    )

    if "error" in result:
        print(f"错误: {result['error']}", file=sys.stderr)
        sys.exit(1)

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        if result["text"]:
            print(result["text"])
        else:
            print("未获取到 AI 回答 (可能需要会员权限)", file=sys.stderr)

        # 打印元信息
        meta = []
        if result["thinking_time"]:
            meta.append(f"思考 {result['thinking_time']}秒")
        if result["data_count"]:
            meta.append(f"{result['data_count']} 条资料")
        if result["calc_count"]:
            meta.append(f"{result['calc_count']} 次计算")
        if meta:
            print(f"\n--- {' · '.join(meta)} ---", file=sys.stderr)


if __name__ == "__main__":
    main()
