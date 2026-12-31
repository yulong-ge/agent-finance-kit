#!/usr/bin/env python3
"""
东方财富自选股管理工具 (em-favorite)
基于 myfavor.eastmoney.com/v4/webouter/ JSONP API

认证：只需浏览器 Cookie（appkey 来自网页端公开脚本）
支持：A股 / 港股 / 美股 / ETF / 北交所 / 板块
功能：列出分组、查看股票、添加/删除股票、创建/删除/重命名分组、置顶
"""

from __future__ import annotations

import argparse
import json
import os
import stat
import sys
import time
from typing import Any, Dict, List, Optional, Tuple

import requests


class EastMoneyError(RuntimeError):
    """东方财富接口请求、解析或配置错误。"""


def resolve_config_paths() -> Tuple[str, str, str]:
    """按环境变量 -> 当前目录 config.json -> XDG 风格默认目录解析配置路径。"""
    env_home = os.environ.get("EMFAVORITE_HOME")
    if env_home:
        home_dir = os.path.expanduser(env_home)
        return (
            home_dir,
            os.path.join(home_dir, "config.json"),
            os.path.join(home_dir, "em_cookie_cache.json"),
        )
    local_cfg = os.path.join(os.getcwd(), "config.json")
    if os.path.exists(local_cfg):
        home_dir = os.getcwd()
        return home_dir, local_cfg, os.path.join(home_dir, "em_cookie_cache.json")
    home_dir = os.path.expanduser("~/.config/agent-finance-kit/em-favorite")
    return (
        home_dir,
        os.path.join(home_dir, "config.json"),
        os.path.join(home_dir, "em_cookie_cache.json"),
    )


HOME_DIR, CONFIG_PATH, COOKIE_CACHE_PATH = resolve_config_paths()

# appkey 是东方财富网页端公开脚本中的全局标识
APPKEY = "e9166c7e9cdfad3aa3fd7d93b757e9b1"
API_BASE = "https://myfavor.eastmoney.com/v4/webouter"

DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    ),
    "Referer": "https://quote.eastmoney.com/zixuan",
    "Accept": "*/*",
}


# ── 认证 ──────────────────────────────────────────────
def load_config() -> Dict[str, Any]:
    """加载配置（Cookie）。"""
    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH, encoding="utf-8") as f:
                cfg = json.load(f)
        except (OSError, json.JSONDecodeError) as exc:
            raise EastMoneyError(f"配置文件解析失败: {CONFIG_PATH} ({exc})") from exc
        if not isinstance(cfg, dict):
            raise EastMoneyError(f"配置文件格式无效，期望 JSON 对象: {CONFIG_PATH}")
        return cfg

    if os.path.exists(COOKIE_CACHE_PATH):
        try:
            with open(COOKIE_CACHE_PATH, encoding="utf-8") as f:
                cache = json.load(f)
        except (OSError, json.JSONDecodeError) as exc:
            raise EastMoneyError(f"Cookie 缓存文件解析失败: {COOKIE_CACHE_PATH} ({exc})") from exc
        if not isinstance(cache, dict):
            raise EastMoneyError(f"Cookie 缓存文件格式无效，期望 JSON 对象: {COOKIE_CACHE_PATH}")
        valid_entries = [
            entry for entry in cache.values()
            if isinstance(entry, dict) and entry.get("cookie")
        ]
        if not valid_entries:
            return {}
        latest = max(valid_entries, key=lambda entry: float(entry.get("timestamp", 0)))
        return {"cookie": str(latest["cookie"])}

    return {}


def get_cookie() -> str:
    cfg = load_config()
    cookie = str(cfg.get("cookie") or "").strip()
    if not cookie or cookie == "从浏览器复制的东方财富 Cookie":
        raise EastMoneyError(
            f"未配置有效 Cookie（检查 {CONFIG_PATH} 或环境变量 EMFAVORITE_HOME）。"
            f"请先运行: uv run python {sys.argv[0]} login"
        )
    return cookie


def get_headers() -> Dict[str, str]:
    headers = dict(DEFAULT_HEADERS)
    headers["Cookie"] = get_cookie()
    return headers


# ── API 核心 ───────────────────────────────────────────
def _ts() -> int:
    return int(time.time() * 1000)


def _parse_jsonp(text: str) -> Dict[str, Any]:
    stripped = text.strip()
    if "(" in stripped and stripped.endswith(")"):
        json_str = stripped[stripped.index("(") + 1 : stripped.rindex(")")]
    else:
        json_str = stripped
    try:
        payload = json.loads(json_str)
    except json.JSONDecodeError:
        try:
            import demjson3  # type: ignore[import-not-found]
            payload = demjson3.decode(json_str)
        except ImportError as exc:
            raise EastMoneyError(f"响应非有效 JSON/JSONP: {json_str[:200]}") from exc
        except Exception as exc:
            raise EastMoneyError(f"JSONP 解码失败: {exc}") from exc
    if not isinstance(payload, dict):
        raise EastMoneyError("响应格式无效，期望 JSON 对象")
    return payload


def _request_with_cookie(path: str, cookie: str, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    headers = dict(DEFAULT_HEADERS)
    headers["Cookie"] = cookie
    url = f"{API_BASE}/{path}"
    full_params: Dict[str, Any] = {"appkey": APPKEY, "_": str(_ts())}
    if params:
        full_params.update(params)
    try:
        resp = requests.get(url, params=full_params, headers=headers, timeout=15)
    except requests.RequestException as exc:
        raise EastMoneyError(f"请求失败 ({path}): {exc}") from exc
    if resp.status_code != 200:
        raise EastMoneyError(f"HTTP {resp.status_code} ({path}): {resp.text[:200]}")
    return _parse_jsonp(resp.text)


def _request(path: str, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    return _request_with_cookie(path, get_cookie(), params=params)


def _check_result(data: Dict[str, Any]) -> Tuple[bool, Any]:
    if "state" not in data:
        raise EastMoneyError("响应缺少 state 字段")
    state = data.get("state")
    if state == 0:
        return True, data.get("data")
    return False, data.get("message", f"state={state}")


# ── 代码转换 ───────────────────────────────────────────
def to_em_code(code: str, entity_type: str = "stock") -> str:
    """
    标准代码 → 东方财富 sec_id 格式
    A股 .SH: 600519.SH → 1$600519
    A股 .SZ: 000001.SZ → 0$000001
    北交所 .BJ: 920001.BJ → 0$920001
    港股: 00700.HK → 116$00700
    美股: AAPL → 105$AAPL
    板块: BK1003 → 90$BK1003
    """
    normalized = code.strip().upper()
    if not normalized:
        raise ValueError("证券代码不能为空")
    if "$" in normalized:
        return normalized

    if normalized.endswith(".SH"):
        return f"1${normalized[:-3]}"
    if normalized.endswith(".SZ"):
        return f"0${normalized[:-3]}"
    if normalized.endswith(".BJ"):
        return f"0${normalized[:-3]}"
    if normalized.endswith(".HK"):
        return f"116${normalized[:-3]}"

    if len(normalized) == 8 and normalized[:2] in ("SH", "SZ", "BJ") and normalized[2:].isdigit():
        prefix, digits = normalized[:2], normalized[2:]
        return f"{'1' if prefix == 'SH' else '0'}${digits}"

    if normalized.isdigit():
        n = int(normalized)
        if 600000 <= n <= 699999:
            return f"1${normalized}"  # 上海主板 / 科创板
        if 500000 <= n <= 599999:
            return f"1${normalized}"  # 上海基金 / ETF
        if 900000 <= n <= 900999:
            return f"1${normalized}"  # 上海 B 股
        return f"0${normalized}"  # 深圳主板 / 创业板 / 基金 / 北交所

    if entity_type == "block" or normalized.startswith("BK"):
        return f"90${normalized}"
    if entity_type == "stockus":
        return f"105${normalized}"
    if entity_type == "stockhk":
        return f"116${normalized}"

    return normalized


# ── 分组操作 ───────────────────────────────────────────
def get_groups() -> List[Dict[str, Any]]:
    data = _request("ggdefstkindexinfos", {"g": 1})
    ok, result = _check_result(data)
    if not ok:
        raise EastMoneyError(f"获取分组失败: {result}")
    return result.get("ginfolist", []) if isinstance(result, dict) else []


def get_group_id(group_name: str) -> Optional[str]:
    for g in get_groups():
        if g.get("gname") == group_name:
            return g.get("gid")
    return None


def create_group(group_name: str) -> Optional[Any]:
    data = _request("ag", {"gn": group_name})
    ok, result = _check_result(data)
    if ok:
        print(f"✅ 分组 '{group_name}' 创建成功")
        return result
    print(f"❌ 创建失败: {result}", file=sys.stderr)
    return None


def del_group(group_name: Optional[str] = None, group_id: Optional[str] = None) -> bool:
    if not group_id:
        if not group_name:
            raise ValueError("必须提供 group_name 或 group_id")
        group_id = get_group_id(group_name)
        if not group_id:
            print(f"❌ 找不到分组: {group_name}", file=sys.stderr)
            return False
    data = _request("dg", {"g": group_id})
    ok, msg = _check_result(data)
    if ok:
        print("✅ 分组已删除")
        return True
    print(f"❌ 删除失败: {msg}", file=sys.stderr)
    return False


def rename_group(group_name: str, new_name: str) -> bool:
    gid = get_group_id(group_name)
    if not gid:
        print(f"❌ 找不到分组: {group_name}", file=sys.stderr)
        return False
    data = _request("mg", {"g": gid, "gn": new_name})
    ok, msg = _check_result(data)
    if ok:
        print(f"✅ 已重命名: {group_name} → {new_name}")
        return True
    print(f"❌ 重命名失败: {msg}", file=sys.stderr)
    return False


# ── 股票操作 ───────────────────────────────────────────
def list_stocks(group_name: Optional[str] = None, group_id: Optional[str] = None) -> List[str]:
    if not group_id:
        if not group_name:
            raise ValueError("必须提供 group_name 或 group_id")
        group_id = get_group_id(group_name)
        if not group_id:
            raise EastMoneyError(f"找不到分组: {group_name}")
    data = _request("gstkinfos", {"g": group_id})
    ok, result = _check_result(data)
    if not ok:
        raise EastMoneyError(f"获取分组股票失败: {result}")
    if not isinstance(result, dict):
        return []
    return [s.get("security", "") for s in result.get("stkinfolist", []) if isinstance(s, dict)]


def add_to_group(
    code: str,
    group_name: Optional[str] = None,
    group_id: Optional[str] = None,
    entity_type: str = "stock",
) -> bool:
    if not group_id:
        if not group_name:
            raise ValueError("必须提供 group_name 或 group_id")
        group_id = get_group_id(group_name)
        if not group_id:
            print(f"❌ 找不到分组: {group_name}", file=sys.stderr)
            return False
    em_code = to_em_code(code, entity_type)
    data = _request("as", {"g": group_id, "sc": em_code})
    ok, msg = _check_result(data)
    if ok:
        print(f"✅ {code} 已添加到 '{group_name or group_id}'")
        return True
    print(f"❌ 添加失败: {code} → {msg}", file=sys.stderr)
    return False


def remove_from_group(
    code: str,
    group_name: Optional[str] = None,
    group_id: Optional[str] = None,
    entity_type: str = "stock",
) -> bool:
    if not group_id:
        if not group_name:
            raise ValueError("必须提供 group_name 或 group_id")
        group_id = get_group_id(group_name)
        if not group_id:
            print(f"❌ 找不到分组: {group_name}", file=sys.stderr)
            return False
    em_code = to_em_code(code, entity_type)
    data = _request("ds", {"g": group_id, "sc": em_code})
    ok, msg = _check_result(data)
    if ok:
        print(f"✅ {code} 已从 '{group_name or group_id}' 删除")
        return True
    print(f"❌ 删除失败: {code} → {msg}", file=sys.stderr)
    return False


def set_stock_top(
    code: str,
    group_name: Optional[str] = None,
    group_id: Optional[str] = None,
    entity_type: str = "stock",
) -> bool:
    if not group_id:
        if not group_name:
            raise ValueError("必须提供 group_name 或 group_id")
        group_id = get_group_id(group_name)
        if not group_id:
            print(f"❌ 找不到分组: {group_name}", file=sys.stderr)
            return False
    em_code = to_em_code(code, entity_type)
    data = _request("has", {"g": group_id, "sc": em_code})
    ok, msg = _check_result(data)
    if ok:
        print(f"✅ {code} 已置顶")
        return True
    print(f"❌ 置顶失败: {code} → {msg}", file=sys.stderr)
    return False


# ── PortfolioManager（用于批量脚本）───────────────────
class PortfolioManager:
    """批量操作管理器，直接调用 API 并严格失败退出（fail-fast）。"""

    def __init__(self, cookie: Optional[str] = None) -> None:
        self._cookie = cookie.strip() if cookie else get_cookie()
        if not self._cookie:
            raise EastMoneyError("Cookie 不能为空")

    def _request(self, path: str, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        return _request_with_cookie(path, self._cookie, params=params)

    def get_groups(self) -> List[Dict[str, Any]]:
        data = self._request("ggdefstkindexinfos", {"g": 1})
        ok, result = _check_result(data)
        if not ok:
            raise EastMoneyError(f"获取分组失败: {result}")
        return result.get("ginfolist", []) if isinstance(result, dict) else []

    def get_group_id(self, name: str) -> Optional[str]:
        for g in self.get_groups():
            if g.get("gname") == name:
                return g.get("gid")
        return None

    def list_stocks(self, group_name: str) -> List[str]:
        gid = self.get_group_id(group_name)
        if not gid:
            raise EastMoneyError(f"找不到分组: {group_name}")
        data = self._request("gstkinfos", {"g": gid})
        ok, result = _check_result(data)
        if not ok:
            raise EastMoneyError(f"获取分组股票失败: {result}")
        if not isinstance(result, dict):
            return []
        return [s.get("security", "") for s in result.get("stkinfolist", []) if isinstance(s, dict)]

    def add_stock(self, group_name: str, code: str) -> bool:
        gid = self.get_group_id(group_name)
        if not gid:
            raise EastMoneyError(f"找不到分组: {group_name}")
        em = to_em_code(code)
        data = self._request("as", {"g": gid, "sc": em})
        ok, _ = _check_result(data)
        return ok

    def del_stock(self, group_name: str, code: str) -> bool:
        gid = self.get_group_id(group_name)
        if not gid:
            raise EastMoneyError(f"找不到分组: {group_name}")
        em = to_em_code(code)
        data = self._request("ds", {"g": gid, "sc": em})
        ok, _ = _check_result(data)
        return ok

    def create_group(self, name: str) -> bool:
        data = self._request("ag", {"gn": name})
        ok, _ = _check_result(data)
        return ok

    def del_group(self, name: str) -> bool:
        gid = self.get_group_id(name)
        if not gid:
            raise EastMoneyError(f"找不到分组: {name}")
        data = self._request("dg", {"g": gid})
        ok, _ = _check_result(data)
        return ok

    def rename_group(self, old_name: str, new_name: str) -> bool:
        gid = self.get_group_id(old_name)
        if not gid:
            raise EastMoneyError(f"找不到分组: {old_name}")
        data = self._request("mg", {"g": gid, "gn": new_name})
        ok, _ = _check_result(data)
        return ok


# ── CLI 命令 ───────────────────────────────────────────
def cmd_list(_args: argparse.Namespace) -> int:
    groups = get_groups()
    if not groups:
        print("没有自选分组")
        return 0
    print(f"共 {len(groups)} 个自选分组:\n")
    print("| 分组名 | ID | 股票数 | 来源 |")
    print("|--------|----|--------|------|")
    for g in groups:
        print(
            f"| {g.get('gname', '')} | {g.get('gid', '')} "
            f"| {g.get('stkennum', '?')} | {g.get('gsource', '')} |"
        )
    return 0


def cmd_list_group(args: argparse.Namespace) -> int:
    stocks = list_stocks(group_name=args.group)
    if not stocks:
        print(f"分组 '{args.group}' 为空")
        return 0
    print(f"分组 '{args.group}' 包含 {len(stocks)} 只股票:\n")
    print("| 代码 | 市场 |")
    print("|------|------|")
    for s in stocks:
        parts = s.split("$")
        if len(parts) > 1:
            market_flag, code = parts[0], parts[1]
            market = {"0": "SZ/BJ", "1": "SH", "116": "HK", "105": "US", "90": "板块"}.get(
                market_flag, market_flag
            )
        else:
            code, market = s, "?"
        print(f"| {code} | {market} |")
    return 0


def cmd_stock_add(args: argparse.Namespace) -> int:
    if args.dry_run:
        for code in args.codes:
            print(f"[DRY-RUN] 拟添加 {code} ({to_em_code(code)}) → 分组 '{args.group}'")
        return 0
    failed = 0
    for code in args.codes:
        if not add_to_group(code, group_name=args.group):
            failed += 1
        time.sleep(0.1)
    return 1 if failed else 0


def cmd_stock_del(args: argparse.Namespace) -> int:
    if args.dry_run:
        for code in args.codes:
            print(f"[DRY-RUN] 拟删除 {code} ({to_em_code(code)}) ← 分组 '{args.group}'")
        return 0
    failed = 0
    for code in args.codes:
        if not remove_from_group(code, group_name=args.group):
            failed += 1
        time.sleep(0.1)
    return 1 if failed else 0


def cmd_stock_top(args: argparse.Namespace) -> int:
    if args.dry_run:
        print(f"[DRY-RUN] 拟置顶 {args.code} ({to_em_code(args.code)}) @ 分组 '{args.group}'")
        return 0
    return 0 if set_stock_top(args.code, group_name=args.group) else 1


def cmd_group_add(args: argparse.Namespace) -> int:
    if args.dry_run:
        print(f"[DRY-RUN] 拟创建分组 '{args.name}'")
        return 0
    return 0 if create_group(args.name) is not None else 1


def cmd_group_del(args: argparse.Namespace) -> int:
    if args.dry_run:
        print(f"[DRY-RUN] 拟删除分组 '{args.name}'")
        return 0
    if not args.force:
        confirm = input(f"确认删除分组 '{args.name}'？(y/N) ")
        if confirm.lower() != "y":
            print("已取消")
            return 0
    return 0 if del_group(group_name=args.name) else 1


def cmd_group_rename(args: argparse.Namespace) -> int:
    if args.dry_run:
        print(f"[DRY-RUN] 拟重命名分组 '{args.old}' → '{args.new}'")
        return 0
    return 0 if rename_group(args.old, args.new) else 1


def cmd_login(_args: argparse.Namespace) -> int:
    """配置 Cookie（唯一需要的认证信息）。"""
    print("=" * 50)
    print("  东方财富自选股认证配置")
    print("=" * 50)
    print()
    print("获取 Cookie 步骤：")
    print("1. 浏览器打开 https://quote.eastmoney.com/zixuan")
    print("2. 登录东方财富账号")
    print("3. F12 → Application → Cookies → .eastmoney.com")
    print("4. 或：F12 → Network → 刷新 → 点任意请求 → 复制 Cookie 头")
    print()
    print("粘贴 Cookie（一行完整复制）：")
    cookie = input("> ").strip()

    if not cookie:
        print("❌ Cookie 不能为空", file=sys.stderr)
        return 1

    config_dir = os.path.dirname(CONFIG_PATH) or "."
    os.makedirs(config_dir, exist_ok=True)
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump({"cookie": cookie}, f, indent=2, ensure_ascii=False)
    if os.name == "posix":
        os.chmod(CONFIG_PATH, stat.S_IRUSR | stat.S_IWUSR)

    print(f"\n✅ 配置已保存到 {CONFIG_PATH}")
    print("验证中...")
    try:
        groups = get_groups()
        print(f"✅ 认证成功！共 {len(groups)} 个分组")
        return 0
    except EastMoneyError as exc:
        print(f"❌ 验证失败: {exc}", file=sys.stderr)
        return 1


def cmd_verify(_args: argparse.Namespace) -> int:
    """验证认证是否有效。"""
    try:
        groups = get_groups()
        print(f"✅ 认证有效！共 {len(groups)} 个分组")
        for g in groups[:10]:
            print(f"  - {g.get('gname', '')} ({g.get('stkennum', 0)} 只)")
        return 0
    except EastMoneyError as exc:
        print(f"❌ 认证失败: {exc}", file=sys.stderr)
        return 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="东方财富自选股管理工具",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例:
  uv run python main.py login
  uv run python main.py list
  uv run python main.py listgroup -g "自选股"
  uv run python main.py stockadd -g "自选股" 600519.SH 000001.SZ --dry-run
  uv run python main.py stockdel -g "自选股" 600519.SH --dry-run
  uv run python main.py groupadd "新能源" --dry-run
  uv run python main.py groupdel "新能源" --dry-run
  uv run python main.py grouprename "旧名" "新名" --dry-run
  uv run python main.py verify
        """,
    )
    sub = parser.add_subparsers(dest="command")

    sub.add_parser("login", help="配置 Cookie").set_defaults(func=cmd_login)
    sub.add_parser("list", help="列出所有分组").set_defaults(func=cmd_list)

    p_lg = sub.add_parser("listgroup", help="查看分组股票")
    p_lg.add_argument("-g", "--group", required=True)
    p_lg.set_defaults(func=cmd_list_group)

    p_sa = sub.add_parser("stockadd", help="添加股票到分组")
    p_sa.add_argument("-g", "--group", required=True)
    p_sa.add_argument("--dry-run", action="store_true", help="只读预览，不发请求")
    p_sa.add_argument("codes", nargs="+")
    p_sa.set_defaults(func=cmd_stock_add)

    p_sd = sub.add_parser("stockdel", help="从分组删除股票")
    p_sd.add_argument("-g", "--group", required=True)
    p_sd.add_argument("--dry-run", action="store_true", help="只读预览，不发请求")
    p_sd.add_argument("codes", nargs="+")
    p_sd.set_defaults(func=cmd_stock_del)

    p_st = sub.add_parser("stocktop", help="置顶股票")
    p_st.add_argument("-g", "--group", required=True)
    p_st.add_argument("--dry-run", action="store_true", help="只读预览，不发请求")
    p_st.add_argument("code")
    p_st.set_defaults(func=cmd_stock_top)

    p_ga = sub.add_parser("groupadd", help="创建分组")
    p_ga.add_argument("name")
    p_ga.add_argument("--dry-run", action="store_true", help="只读预览，不发请求")
    p_ga.set_defaults(func=cmd_group_add)

    p_gd = sub.add_parser("groupdel", help="删除分组")
    p_gd.add_argument("name")
    p_gd.add_argument("-f", "--force", action="store_true")
    p_gd.add_argument("--dry-run", action="store_true", help="只读预览，不发请求")
    p_gd.set_defaults(func=cmd_group_del)

    p_gr = sub.add_parser("grouprename", help="重命名分组")
    p_gr.add_argument("old")
    p_gr.add_argument("new")
    p_gr.add_argument("--dry-run", action="store_true", help="只读预览，不发请求")
    p_gr.set_defaults(func=cmd_group_rename)

    sub.add_parser("verify", help="验证认证").set_defaults(func=cmd_verify)
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not args.command:
        parser.print_help()
        return 0

    try:
        if args.command != "login" and not getattr(args, "dry_run", False):
            get_cookie()
        return int(args.func(args))
    except (EastMoneyError, ValueError) as exc:
        print(f"❌ 错误: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
