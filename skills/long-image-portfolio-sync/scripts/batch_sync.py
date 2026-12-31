#!/usr/bin/env python3
"""
批量同步自选股分组（默认只读预览）。

安全护栏：
1. 默认只读预览（不登录、不写入云端）；
2. 云端写入必须同时显式传入 --execute --confirm-write --backup-dir <目录>；
3. 严禁修改手管保护分组（默认：波段,识别度抱团）；
4. 严禁纳入 ST / ＊ST 及全角变体；
5. --mode append 禁止执行 replace_same / rename 等删除性操作；
6. 写入前备份全量快照并读回校验，写入后回读核对目标成员与非目标分组不变性。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

DEFAULT_PROTECTED_GROUPS = ("波段", "识别度抱团")


def is_st_name(name: str) -> bool:
    """识别 ST、*ST 及全角变体（如 ＳＴ、＊ＳＴ）。"""
    normalized = unicodedata.normalize("NFKC", name or "")
    compact = re.sub(r"\s+", "", normalized).upper()
    return bool(re.match(r"^(?:\*?S\*?T|S\*?ST)", compact))


def resolve_ths_dir(explicit: Optional[str]) -> Path:
    if explicit:
        return Path(explicit).expanduser().resolve()
    env_dir = os.environ.get("THS_FAVORITE_DIR")
    if env_dir:
        return Path(env_dir).expanduser().resolve()
    return Path(__file__).resolve().parents[3] / "ths-favorite"


def load_ops(ops_path: Path) -> List[Dict[str, Any]]:
    data = json.loads(ops_path.read_text(encoding="utf-8"))
    if not isinstance(data, list) or not data:
        raise ValueError(f"操作清单必须为非空 JSON 列表: {ops_path}")
    for idx, op in enumerate(data):
        if not isinstance(op, dict) or op.get("type") not in {"add_only", "replace_same", "rename", "create"}:
            raise ValueError(f"操作项 #{idx} 类型无效: {op!r}")
    return data


def _check_st_entries(op: Dict[str, Any]) -> None:
    names = op.get("names") or {}
    if not isinstance(names, dict):
        return
    for code, name in names.items():
        if is_st_name(str(name)):
            raise ValueError(f"禁止写入 ST/＊ST 标的: {code} ({name})")


def validate_ops(ops: List[Dict[str, Any]], *, mode: str, protected_groups: Set[str]) -> None:
    if mode not in {"append", "replace"}:
        raise ValueError(f"无效模式: {mode!r}，仅支持 append 或 replace")
    for idx, op in enumerate(ops):
        op_type = op["type"]
        targets: List[str] = []
        if op_type == "rename":
            old_name = str(op.get("old") or "").strip()
            new_name = str(op.get("new") or "").strip()
            if not old_name or not new_name:
                raise ValueError(f"操作项 #{idx} (rename) 缺少 old/new 组名")
            if old_name != "__deleted__":
                targets.append(old_name)
            targets.append(new_name)
        else:
            gname = str(op.get("group") or "").strip()
            if not gname:
                raise ValueError(f"操作项 #{idx} ({op_type}) 缺少 group")
            targets.append(gname)

        for target in targets:
            if target in protected_groups:
                raise PermissionError(f"分组 '{target}' 属于手管保护分组，禁止自动化修改")

        if mode == "append" and op_type in {"replace_same", "rename"}:
            raise ValueError(
                f"当前为 --mode append（仅补充），拒绝执行删除性操作 '{op_type}'（操作项 #{idx}）"
            )
        _check_st_entries(op)


def _snapshot_groups(pm: Any) -> Dict[str, Set[str]]:
    raw = pm._api.query_groups()
    group_list = raw.get("group_list", [])
    snapshot: Dict[str, Set[str]] = {}
    for g in group_list:
        name = str(g.get("name") or "")
        content = str(g.get("content") or "")
        codes = {c for c in content.split(",", 1)[0].split("|") if c}
        if name:
            snapshot[name] = codes
    return snapshot


def _bare_code(symbol: str) -> str:
    return symbol.split(".", 1)[0].strip()


def _write_backup(backup_dir: Path, snapshot: Dict[str, Set[str]]) -> Path:
    backup_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup_path = backup_dir / f"portfolio_backup_{ts}.json"
    payload = {name: sorted(codes) for name, codes in sorted(snapshot.items())}
    backup_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    # Read back immediately to verify persisted backup integrity before any remote mutation.
    verified = json.loads(backup_path.read_text(encoding="utf-8"))
    if verified != payload:
        raise RuntimeError(f"备份回读校验不一致: {backup_path}")
    return backup_path


def _expected_after(before: Dict[str, Set[str]], ops: List[Dict[str, Any]]) -> Tuple[Dict[str, Set[str]], Set[str]]:
    expected = {k: set(v) for k, v in before.items()}
    touched: Set[str] = set()
    for op in ops:
        op_type = op["type"]
        if op_type == "add_only":
            g = op["group"]
            touched.add(g)
            expected.setdefault(g, set()).update(_bare_code(c) for c in op.get("stocks", []))
        elif op_type == "replace_same":
            g = op["group"]
            touched.add(g)
            expected[g] = {_bare_code(c) for c in op.get("new", [])}
        elif op_type == "create":
            g = op["group"]
            touched.add(g)
            expected[g] = {_bare_code(c) for c in op.get("stocks", [])}
        elif op_type == "rename":
            old_name, new_name = op["old"], op["new"]
            if old_name != "__deleted__":
                touched.add(old_name)
                expected.pop(old_name, None)
            touched.add(new_name)
            expected[new_name] = {_bare_code(c) for c in op.get("new_stocks", [])}
    return expected, touched


def preview_ops(ops: List[Dict[str, Any]], *, mode: str, protected_groups: Set[str]) -> Dict[str, Any]:
    validate_ops(ops, mode=mode, protected_groups=protected_groups)
    summary: List[str] = []
    for idx, op in enumerate(ops, 1):
        op_type = op["type"]
        if op_type == "add_only":
            summary.append(f"[{idx}/{len(ops)}] [PREVIEW] 补充 {op['group']}: +{len(op.get('stocks', []))}")
        elif op_type == "replace_same":
            summary.append(
                f"[{idx}/{len(ops)}] [PREVIEW] 替换 {op['group']}: "
                f"-{len(op.get('old', []))} / +{len(op.get('new', []))}"
            )
        elif op_type == "create":
            summary.append(f"[{idx}/{len(ops)}] [PREVIEW] 新建 {op['group']}: +{len(op.get('stocks', []))}")
        elif op_type == "rename":
            summary.append(
                f"[{idx}/{len(ops)}] [PREVIEW] 改名 {op['old']} -> {op['new']}: "
                f"+{len(op.get('new_stocks', []))}"
            )
    return {"mode": mode, "execute": False, "operations": len(ops), "lines": summary}


def execute_ops(
    pm: Any,
    ops: List[Dict[str, Any]],
    *,
    mode: str,
    protected_groups: Set[str],
    backup_dir: Path,
    sleep_sec: float = 0.05,
) -> Dict[str, Any]:
    validate_ops(ops, mode=mode, protected_groups=protected_groups)
    before = _snapshot_groups(pm)
    backup_path = _write_backup(backup_dir, before)
    expected, touched = _expected_after(before, ops)

    for op in ops:
        op_type = op["type"]
        if op_type == "add_only":
            gname = op["group"]
            existing = before.get(gname)
            if existing is None:
                raise RuntimeError(f"目标分组不存在（补充模式不自动建组）: {gname}")
            for code in op.get("stocks", []):
                if _bare_code(code) not in existing:
                    pm.add_item_to_group(gname, code)
                    existing.add(_bare_code(code))
                    time.sleep(sleep_sec)
        elif op_type == "replace_same":
            gname = op["group"]
            # Add target items first so an interruption never leaves the group empty.
            for code in op.get("new", []):
                pm.add_item_to_group(gname, code)
                time.sleep(sleep_sec)
            new_bare = {_bare_code(c) for c in op.get("new", [])}
            for code in op.get("old", []):
                if _bare_code(code) not in new_bare:
                    pm.delete_item_from_group(gname, code)
                    time.sleep(sleep_sec)
        elif op_type == "create":
            gname = op["group"]
            if gname in before:
                raise RuntimeError(f"分组已存在，拒绝重复创建: {gname}")
            pm.add_group(gname)
            time.sleep(max(sleep_sec, 0.5))
            for code in op.get("stocks", []):
                pm.add_item_to_group(gname, code)
                time.sleep(sleep_sec)
        elif op_type == "rename":
            old_name, new_name = op["old"], op["new"]
            pm.add_group(new_name)
            time.sleep(max(sleep_sec, 0.5))
            for code in op.get("new_stocks", []):
                pm.add_item_to_group(new_name, code)
                time.sleep(sleep_sec)
            if old_name != "__deleted__":
                for code in op.get("old_stocks", []):
                    pm.delete_item_from_group(old_name, code)
                    time.sleep(sleep_sec)
                pm.delete_group(old_name)
                time.sleep(max(sleep_sec, 0.5))

    after = _snapshot_groups(pm)
    mismatches: List[str] = []
    for gname in sorted(touched):
        exp = expected.get(gname)
        got = after.get(gname)
        if exp != got:
            mismatches.append(f"目标分组 '{gname}' 回读不一致: expected={sorted(exp or [])} actual={sorted(got or [])}")
    for gname in sorted(set(before.keys()) - touched):
        if before.get(gname) != after.get(gname):
            mismatches.append(f"未授权分组 '{gname}' 发生意外变动")
    if mismatches:
        raise RuntimeError("写后回读校验失败: " + "; ".join(mismatches))

    return {
        "mode": mode,
        "execute": True,
        "operations": len(ops),
        "backup_path": str(backup_path),
        "verified_groups": sorted(touched),
    }


def _login_ths(ths_dir: Path) -> Any:
    if not ths_dir.is_dir():
        raise FileNotFoundError(f"未找到 ths-favorite 目录: {ths_dir}")
    creds_path = ths_dir / "ths_credentials.json"
    if not creds_path.exists():
        raise FileNotFoundError(f"缺少凭据文件: {creds_path}")
    prev_cwd = os.getcwd()
    if str(ths_dir) not in sys.path:
        sys.path.insert(0, str(ths_dir))
    os.chdir(ths_dir)
    try:
        from auth import create_session
        from service import PortfolioManager
        from storage import write_cookie_cache
        import hashlib

        creds = json.loads(creds_path.read_text(encoding="utf-8"))
        username = str(creds.get("username") or "")
        password = str(creds.get("password") or "")
        if not username or not password:
            raise ValueError("ths_credentials.json 缺少 username 或 password")
        result = create_session(username, password)
        if not result.cookies:
            raise RuntimeError("同花顺登录未返回 Cookie")
        cache_key = f"credentials::{hashlib.sha256(username.encode('utf-8')).hexdigest()}"
        write_cookie_cache("ths_cookie_cache.json", cache_key, result.cookies)
        return PortfolioManager(result.cookies)
    finally:
        os.chdir(prev_cwd)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="批量同步自选股分组（默认只读预览）")
    parser.add_argument("--ops", required=True, help="操作清单 JSON 文件路径")
    parser.add_argument("--ths-dir", help="ths-favorite 目录路径（也可通过 THS_FAVORITE_DIR 指定）")
    parser.add_argument("--mode", choices=("append", "replace"), default="append", help="操作模式：append=仅补充，replace=允许替换/改名")
    parser.add_argument(
        "--protected-groups",
        default=",".join(DEFAULT_PROTECTED_GROUPS),
        help="逗号分隔的手管保护分组名",
    )
    parser.add_argument("--execute", action="store_true", help="显式开启云端写入（默认只读预览）")
    parser.add_argument("--confirm-write", action="store_true", help="二次写入确认开关（与 --execute 同时传入）")
    parser.add_argument("--backup-dir", help="写前全量备份目录（与 --execute 同时传入）")
    return parser


def main(argv: Optional[Iterable[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    protected = {g.strip() for g in args.protected_groups.split(",") if g.strip()}
    try:
        ops = load_ops(Path(args.ops))
        if not args.execute:
            report = preview_ops(ops, mode=args.mode, protected_groups=protected)
            for line in report["lines"]:
                print(line)
            print(f"\n[DRY-RUN] 共 {report['operations']} 个操作，未登录也未写入云端。")
            return 0

        if not args.confirm_write:
            raise PermissionError("云端写入必须同时传入 --execute 与 --confirm-write")
        if not args.backup_dir:
            raise ValueError("云端写入必须通过 --backup-dir 指定备份目录")

        pm = _login_ths(resolve_ths_dir(args.ths_dir))
        result = execute_ops(
            pm,
            ops,
            mode=args.mode,
            protected_groups=protected,
            backup_dir=Path(args.backup_dir),
        )
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except (OSError, json.JSONDecodeError, ValueError, PermissionError, RuntimeError) as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
