#!/usr/bin/env python3
"""
东方财富自选股管理工具 (em-favorite)
基于 myfavor.eastmoney.com/v4/webouter/ JSONP API 逆向

认证：只需浏览器 Cookie（appkey 是全局硬编码的）
支持：A股 / 港股 / 美股 / ETF / 板块
功能：列出分组、查看股票、添加/删除股票、创建/删除/重命名分组、置顶
"""

import argparse
import json
import os
import sys
import time
import random
from pathlib import Path

import requests

# ── 常量 ──────────────────────────────────────────────
HOME_DIR = os.environ.get("EMFAVORITE_HOME",
                          os.path.expanduser("~/.hermes/tools/em-favorite"))
CONFIG_PATH = os.path.join(HOME_DIR, "config.json")
COOKIE_CACHE_PATH = os.path.join(HOME_DIR, "em_cookie_cache.json")

# appkey 是东财全局硬编码的（从 zixuan/build/index.js 逆向获取）
APPKEY = "e9166c7e9cdfad3aa3fd7d93b757e9b1"
API_BASE = "https://myfavor.eastmoney.com/v4/webouter"

DEFAULT_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Referer": "https://quote.eastmoney.com/zixuan",
    "Accept": "*/*",
}


# ── 认证 ──────────────────────────────────────────────
def load_config():
    """加载配置（Cookie）"""
    # 优先从 config.json 读取
    if os.path.exists(CONFIG_PATH):
        with open(CONFIG_PATH) as f:
            cfg = json.load(f)
        return cfg
    # 回退到 cookie cache
    if os.path.exists(COOKIE_CACHE_PATH):
        with open(COOKIE_CACHE_PATH) as f:
            cache = json.load(f)
        latest_key = max(cache.keys(), key=lambda k: cache[k].get("timestamp", 0))
        return {"cookie": cache[latest_key].get("cookie", "")}
    return {}


def get_cookie():
    cfg = load_config()
    cookie = cfg.get("cookie", "")
    if not cookie:
        print(f"❌ 未配置 Cookie。请运行: python {sys.argv[0]} login")
        sys.exit(1)
    return cookie


def get_headers():
    headers = dict(DEFAULT_HEADERS)
    headers["Cookie"] = get_cookie()
    return headers


# ── API 核心 ───────────────────────────────────────────
def _ts():
    return int(time.time() * 1000)


def _request(path, params=None):
    """发起 JSONP GET 请求并解析结果"""
    headers = get_headers()
    ts = _ts()
    url = f"{API_BASE}/{path}"

    full_params = {"appkey": APPKEY, "_": str(ts)}
    if params:
        full_params.update(params)

    resp = requests.get(url, params=full_params, headers=headers, timeout=15)

    if resp.status_code != 200:
        raise Exception(f"HTTP {resp.status_code}: {resp.text[:200]}")

    text = resp.text

    # parse JSONP: jQuery_xxx({...})
    if "(" in text and text.rstrip().endswith(")"):
        json_str = text[text.index("(") + 1: text.rindex(")")]
    else:
        json_str = text

    try:
        return json.loads(json_str)
    except json.JSONDecodeError:
        try:
            import demjson3
            return demjson3.decode(json_str)
        except ImportError:
            raise Exception(f"Failed to parse: {json_str[:300]}")


def _check_result(data):
    """检查 API 返回，返回 (success, data_or_none)"""
    state = data.get("state", 0)
    if state == 0:
        return True, data.get("data")
    return False, data.get("message", f"state={state}")


# ── 代码转换 ───────────────────────────────────────────
def to_em_code(code, entity_type="stock"):
    """
    标准代码 → 东方财富 sec_id 格式
    A股 .SH: 600519 → 1$600519
    A股 .SZ: 000001 → 0$000001
    港股: 00700 → 116$00700
    美股: AAPL → 105$AAPL
    板块: BK1003 → 90$BK1003
    """
    code = code.strip()
    if "$" in code:
        return code

    if code.endswith(".SH"):
        return f"1${code[:-3]}"
    if code.endswith(".SZ"):
        return f"0${code[:-3]}"
    if code.endswith(".BJ"):
        return f"0${code[:-3]}"
    if code.endswith(".HK"):
        return f"116${code[:-3]}"

    if code.isdigit():
        n = int(code)
        if 600000 <= n <= 800000:
            return f"1${code}"  # 上海主板
        if 688000 <= n <= 689999:
            return f"1${code}"  # 科创板
        if 500000 <= n <= 599999:
            return f"1${code}"  # 上海基金/ETF (51xxxx, 56xxxx, 58xxxx)
        return f"0${code}"  # 深圳（含创业板 30xxxx、基金 15xxxx/16xxxx）

    if entity_type == "block" or code.startswith("BK"):
        return f"90${code}"
    if entity_type == "stockus":
        return f"105${code}"
    if entity_type == "stockhk":
        return f"116${code}"

    return code


# ── 分组操作 ───────────────────────────────────────────
def get_groups():
    """获取所有自选组合列表"""
    data = _request("ggdefstkindexinfos", {"g": 1})
    ok, result = _check_result(data)
    if not ok:
        raise Exception(f"获取分组失败: {result}")
    return result.get("ginfolist", []) if result else []


def get_group_id(group_name):
    for g in get_groups():
        if g.get("gname") == group_name:
            return g.get("gid")
    return None


def create_group(group_name):
    data = _request("ag", {"gn": group_name})
    ok, result = _check_result(data)
    if ok:
        print(f"✅ 分组 '{group_name}' 创建成功")
        return result
    print(f"❌ 创建失败: {result}")
    return None


def del_group(group_name=None, group_id=None):
    if not group_id:
        group_id = get_group_id(group_name)
        if not group_id:
            print(f"❌ 找不到分组: {group_name}")
            return False
    data = _request("dg", {"g": group_id})
    ok, msg = _check_result(data)
    if ok:
        print(f"✅ 分组已删除")
        return True
    print(f"❌ 删除失败: {msg}")
    return False


def rename_group(group_name, new_name):
    gid = get_group_id(group_name)
    if not gid:
        print(f"❌ 找不到分组: {group_name}")
        return False
    data = _request("mg", {"g": gid, "gn": new_name})
    ok, msg = _check_result(data)
    if ok:
        print(f"✅ 已重命名: {group_name} → {new_name}")
        return True
    print(f"❌ 重命名失败: {msg}")
    return False


# ── 股票操作 ───────────────────────────────────────────
def list_stocks(group_name=None, group_id=None):
    if not group_id:
        group_id = get_group_id(group_name)
        if not group_id:
            print(f"❌ 找不到分组: {group_name}")
            return []
    data = _request("gstkinfos", {"g": group_id})
    ok, result = _check_result(data)
    if not ok or not result:
        return []
    stocks = result.get("stkinfolist", [])
    return [s.get("security", "") for s in stocks]


def add_to_group(code, group_name=None, group_id=None, entity_type="stock"):
    if not group_id:
        group_id = get_group_id(group_name)
        if not group_id:
            print(f"❌ 找不到分组: {group_name}")
            return False
    em_code = to_em_code(code, entity_type)
    data = _request("as", {"g": group_id, "sc": em_code})
    ok, msg = _check_result(data)
    if ok:
        print(f"✅ {code} 已添加到 '{group_name}'")
        return True
    print(f"❌ 添加失败: {code} → {msg}")
    return False


def remove_from_group(code, group_name=None, group_id=None, entity_type="stock"):
    """从分组删除股票 — 补全了 eastmoneypy 缺失的功能"""
    if not group_id:
        group_id = get_group_id(group_name)
        if not group_id:
            print(f"❌ 找不到分组: {group_name}")
            return False
    em_code = to_em_code(code, entity_type)
    data = _request("ds", {"g": group_id, "sc": em_code})
    ok, msg = _check_result(data)
    if ok:
        print(f"✅ {code} 已从 '{group_name}' 删除")
        return True
    print(f"❌ 删除失败: {code} → {msg}")
    return False


def set_stock_top(code, group_name=None, group_id=None, entity_type="stock"):
    """置顶股票"""
    if not group_id:
        group_id = get_group_id(group_name)
        if not group_id:
            print(f"❌ 找不到分组: {group_name}")
            return False
    em_code = to_em_code(code, entity_type)
    data = _request("has", {"g": group_id, "sc": em_code})
    ok, msg = _check_result(data)
    if ok:
        print(f"✅ {code} 已置顶")
        return True
    print(f"❌ 置顶失败: {code} → {msg}")
    return False


# ── PortfolioManager（用于批量脚本）───────────────────
class PortfolioManager:
    """批量操作管理器，直接调用 API，绕过 CLI 开销"""

    def __init__(self, cookie=None):
        if cookie:
            self._cookie = cookie
        else:
            self._cookie = get_cookie()

    def _request(self, path, params=None):
        headers = dict(DEFAULT_HEADERS)
        headers["Cookie"] = self._cookie
        ts = _ts()
        url = f"{API_BASE}/{path}"
        full_params = {"appkey": APPKEY, "_": str(ts)}
        if params:
            full_params.update(params)
        resp = requests.get(url, params=full_params, headers=headers, timeout=15)
        text = resp.text
        if "(" in text and text.rstrip().endswith(")"):
            json_str = text[text.index("(") + 1: text.rindex(")")]
        else:
            json_str = text
        try:
            return json.loads(json_str)
        except json.JSONDecodeError:
            return {}

    def get_groups(self):
        data = self._request("ggdefstkindexinfos", {"g": 1})
        if data.get("state", -1) == 0:
            return data.get("data", {}).get("ginfolist", [])
        return []

    def get_group_id(self, name):
        for g in self.get_groups():
            if g.get("gname") == name:
                return g.get("gid")
        return None

    def list_stocks(self, group_name):
        gid = self.get_group_id(group_name)
        if not gid:
            return []
        data = self._request("gstkinfos", {"g": gid})
        if data.get("state", -1) == 0:
            stocks = data.get("data", {}).get("stkinfolist", [])
            return [s.get("security", "") for s in stocks]
        return []

    def add_stock(self, group_name, code):
        gid = self.get_group_id(group_name)
        if not gid:
            return False
        em = to_em_code(code)
        data = self._request("as", {"g": gid, "sc": em})
        return data.get("state", -1) == 0

    def del_stock(self, group_name, code):
        gid = self.get_group_id(group_name)
        if not gid:
            return False
        em = to_em_code(code)
        data = self._request("ds", {"g": gid, "sc": em})
        return data.get("state", -1) == 0

    def create_group(self, name):
        data = self._request("ag", {"gn": name})
        return data.get("state", -1) == 0

    def del_group(self, name):
        gid = self.get_group_id(name)
        if not gid:
            return False
        data = self._request("dg", {"g": gid})
        return data.get("state", -1) == 0

    def rename_group(self, old_name, new_name):
        gid = self.get_group_id(old_name)
        if not gid:
            return False
        data = self._request("mg", {"g": gid, "gn": new_name})
        return data.get("state", -1) == 0


# ── CLI 命令 ───────────────────────────────────────────
def cmd_list(args):
    groups = get_groups()
    if not groups:
        print("没有自选分组")
        return
    print(f"共 {len(groups)} 个自选分组:\n")
    print(f"| 分组名 | ID | 股票数 | 来源 |")
    print(f"|--------|----|--------|------|")
    for g in groups:
        print(f"| {g.get('gname','')} | {g.get('gid','')} | {g.get('stkennum', '?')} | {g.get('gsource','')} |")


def cmd_list_group(args):
    stocks = list_stocks(group_name=args.group)
    if not stocks:
        print(f"分组 '{args.group}' 为空或不存在")
        return
    print(f"分组 '{args.group}' 包含 {len(stocks)} 只股票:\n")
    print(f"| 代码 | 市场 |")
    print(f"|------|------|")
    for s in stocks:
        parts = s.split("$")
        if len(parts) > 1:
            market_flag, code = parts[0], parts[1]
            market = {"0": "SZ", "1": "SH", "116": "HK", "105": "US", "90": "板块"}.get(market_flag, market_flag)
        else:
            code, market = s, "?"
        print(f"| {code} | {market} |")


def cmd_stock_add(args):
    for code in args.codes:
        add_to_group(code, group_name=args.group)
        time.sleep(0.1)


def cmd_stock_del(args):
    for code in args.codes:
        remove_from_group(code, group_name=args.group)
        time.sleep(0.1)


def cmd_stock_top(args):
    set_stock_top(args.code, group_name=args.group)


def cmd_group_add(args):
    create_group(args.name)


def cmd_group_del(args):
    if not args.force:
        confirm = input(f"确认删除分组 '{args.name}'？(y/N) ")
        if confirm.lower() != 'y':
            print("已取消")
            return
    del_group(group_name=args.name)


def cmd_group_rename(args):
    rename_group(args.old, args.new)


def cmd_login(args):
    """配置 Cookie（唯一需要的认证信息）"""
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
        print("❌ Cookie 不能为空")
        return

    config = {"cookie": cookie}
    os.makedirs(HOME_DIR, exist_ok=True)
    with open(CONFIG_PATH, "w") as f:
        json.dump(config, f, indent=2, ensure_ascii=False)
    os.chmod(CONFIG_PATH, 0o600)

    print(f"\n✅ 配置已保存到 {CONFIG_PATH}")
    print("验证中...")
    try:
        groups = get_groups()
        print(f"✅ 认证成功！共 {len(groups)} 个分组")
    except Exception as e:
        print(f"❌ 验证失败: {e}")
        print("请检查 Cookie 是否正确")


def cmd_verify(args):
    """验证认证是否有效"""
    try:
        groups = get_groups()
        print(f"✅ 认证有效！共 {len(groups)} 个分组")
        for g in groups[:10]:
            print(f"  - {g.get('gname','')} ({g.get('stkennum',0)} 只)")
    except Exception as e:
        print(f"❌ 认证失败: {e}")


def main():
    parser = argparse.ArgumentParser(
        description="东方财富自选股管理工具",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例:
  python main.py login                    # 配置 Cookie
  python main.py list                     # 列出所有分组
  python main.py listgroup -g "自选股"     # 查看分组股票
  python main.py stockadd -g "自选股" 600519 000001  # 添加股票
  python main.py stockdel -g "自选股" 600519         # 删除股票
  python main.py groupadd "新能源"                    # 创建分组
  python main.py groupdel "新能源"                    # 删除分组
  python main.py grouprename "旧名" "新名"            # 重命名分组
  python main.py verify                                # 验证认证
        """)
    sub = parser.add_subparsers(dest="command")

    sub.add_parser("login", help="配置 Cookie").set_defaults(func=cmd_login)
    sub.add_parser("list", help="列出所有分组").set_defaults(func=cmd_list)

    p_lg = sub.add_parser("listgroup", help="查看分组股票")
    p_lg.add_argument("-g", "--group", required=True)
    p_lg.set_defaults(func=cmd_list_group)

    p_sa = sub.add_parser("stockadd", help="添加股票到分组")
    p_sa.add_argument("-g", "--group", required=True)
    p_sa.add_argument("codes", nargs="+")
    p_sa.set_defaults(func=cmd_stock_add)

    p_sd = sub.add_parser("stockdel", help="从分组删除股票")
    p_sd.add_argument("-g", "--group", required=True)
    p_sd.add_argument("codes", nargs="+")
    p_sd.set_defaults(func=cmd_stock_del)

    p_st = sub.add_parser("stocktop", help="置顶股票")
    p_st.add_argument("-g", "--group", required=True)
    p_st.add_argument("code")
    p_st.set_defaults(func=cmd_stock_top)

    p_ga = sub.add_parser("groupadd", help="创建分组")
    p_ga.add_argument("name")
    p_ga.set_defaults(func=cmd_group_add)

    p_gd = sub.add_parser("groupdel", help="删除分组")
    p_gd.add_argument("name")
    p_gd.add_argument("-f", "--force", action="store_true")
    p_gd.set_defaults(func=cmd_group_del)

    p_gr = sub.add_parser("grouprename", help="重命名分组")
    p_gr.add_argument("old")
    p_gr.add_argument("new")
    p_gr.set_defaults(func=cmd_group_rename)

    sub.add_parser("verify", help="验证认证").set_defaults(func=cmd_verify)

    args = parser.parse_args()
    if not args.command:
        parser.print_help()
        sys.exit(0)

    # login 不需要先验证 cookie
    if args.command != "login":
        get_cookie()  # 确保配置存在

    args.func(args)


if __name__ == "__main__":
    main()
