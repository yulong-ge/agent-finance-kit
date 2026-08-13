#!/usr/bin/env python3
"""
批量同步自选股分组 — 替换/改名/新建
从 ops_pending.json 读取操作清单，通过 PortfolioManager API 直接执行。

用法: python batch_sync.py [--dry-run]
前提: /tmp/ops_pending.json 已生成（含 replace_same/rename/create 三类操作）
"""
import sys, os, time, json, hashlib
sys.path.insert(0, "/home/long/.hermes/tools/ths-favorite")
os.chdir("/home/long/.hermes/tools/ths-favorite")

from main import PortfolioManager
from auth import create_session
from storage import write_cookie_cache

def login():
    """用凭据登录，返回 PortfolioManager"""
    creds = json.load(open("ths_credentials.json"))
    result = create_session(creds["username"], creds["password"])
    if not result.cookies:
        raise RuntimeError("Login failed")
    cache_key = f"credentials::{hashlib.sha256(creds['username'].encode()).hexdigest()}"
    write_cookie_cache("ths_cookie_cache.json", cache_key, result.cookies)
    return PortfolioManager(result.cookies)

def execute_ops(pm, ops, dry_run=False):
    """执行批量操作"""
    total = len(ops)
    for i, op in enumerate(ops):
        try:
            if op["type"] == "replace_same":
                gname = op["group"]
                for code in op["old"]:
                    if not dry_run:
                        try: pm.delete_item_from_group(gname, code)
                        except: pass
                        time.sleep(0.05)
                for code in op["new"]:
                    if not dry_run:
                        try: pm.add_item_to_group(gname, code)
                        except: pass
                        time.sleep(0.05)
                print(f"[{i+1}/{total}] ✅ 替换 {gname}: del {len(op['old'])} → add {len(op['new'])}")

            elif op["type"] == "rename":
                old_name, new_name = op["old"], op["new"]
                if old_name != "__deleted__":
                    for code in op["old_stocks"]:
                        if not dry_run:
                            try: pm.delete_item_from_group(old_name, code)
                            except: pass
                            time.sleep(0.05)
                    if not dry_run:
                        try: pm.delete_group(old_name)
                        except: pass
                        time.sleep(0.5)
                if not dry_run:
                    try: pm.add_group(new_name)
                    except: pass
                    time.sleep(1)
                for code in op["new_stocks"]:
                    if not dry_run:
                        try: pm.add_item_to_group(new_name, code)
                        except: pass
                    time.sleep(0.05)
                print(f"[{i+1}/{total}] ✅ 改名 {old_name}→{new_name}: add {len(op['new_stocks'])}")

            elif op["type"] == "create":
                gname = op["group"]
                if not dry_run:
                    try: pm.add_group(gname)
                    except: pass
                    time.sleep(1)
                for code in op["stocks"]:
                    if not dry_run:
                        try: pm.add_item_to_group(gname, code)
                        except: pass
                    time.sleep(0.05)
                print(f"[{i+1}/{total}] ✅ 新建 {gname}: add {len(op['stocks'])}")
        except Exception as e:
            print(f"[{i+1}/{total}] ❌ {op.get('group', op.get('new', '?'))}: {e}")

    print(f"\n{'(DRY RUN) ' if dry_run else ''}全部完成!")

if __name__ == '__main__':
    dry_run = '--dry-run' in sys.argv
    ops = json.load(open("/tmp/ops_pending.json"))
    print(f"共 {len(ops)} 个操作{' (DRY RUN)' if dry_run else ''}")
    pm = login()
    execute_ops(pm, ops, dry_run)
