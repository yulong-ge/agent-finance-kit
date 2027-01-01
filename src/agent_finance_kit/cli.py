"""Lightweight CLI for symbol conversion and guarded portfolio synchronization."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import List, Optional, Sequence

from .errors import FinanceKitError
from .guard import (
    DEFAULT_PROTECTED_GROUPS,
    LocalFilePortfolioBackend,
    ThsCliSubprocessBackend,
    execute_ops,
    load_ops,
    preview_ops,
)
from .symbols import is_st_name, normalize_symbol, to_em_code, to_ths_symbol


def _parse_protected_groups(raw: str) -> List[str]:
    return [item.strip() for item in raw.split(",") if item.strip()]


def _cmd_symbol_check(args: argparse.Namespace) -> int:
    rows = []
    for raw in args.codes:
        canonical = normalize_symbol(raw)
        em_code = to_em_code(canonical)
        ths_code = None if canonical.startswith("BK") else to_ths_symbol(canonical)
        rows.append(
            {
                "input": raw,
                "canonical": canonical,
                "ths": ths_code,
                "em": em_code,
                "is_st_like": is_st_name(raw),
            }
        )
    if args.json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        return 0
    for row in rows:
        print(f"{row['input']} -> canonical={row['canonical']} ths={row['ths'] or '-'} em={row['em']}")
    return 0


def _cmd_sync_preview(args: argparse.Namespace) -> int:
    ops = load_ops(Path(args.ops))
    before = LocalFilePortfolioBackend(args.state).snapshot() if args.state else None
    report = preview_ops(
        ops,
        mode=args.mode,
        protected_groups=_parse_protected_groups(args.protected_groups),
        allow_missing_names=args.allow_missing_names,
        before_snapshot=before,
    )
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0
    for line in report["lines"]:
        print(line)
    for warn in report["warnings"]:
        print(f"[WARN] {warn}", file=sys.stderr)
    print(f"\n[DRY-RUN] 共 {report['operations']} 个操作，未写入任何后端。")
    return 0


def _cmd_sync_apply(args: argparse.Namespace) -> int:
    ops = load_ops(Path(args.ops))
    protected = _parse_protected_groups(args.protected_groups)

    if not args.execute:
        before = LocalFilePortfolioBackend(args.state).snapshot() if args.backend == "local" and args.state else None
        report = preview_ops(
            ops,
            mode=args.mode,
            protected_groups=protected,
            allow_missing_names=args.allow_missing_names,
            before_snapshot=before,
        )
        if args.json:
            print(json.dumps(report, ensure_ascii=False, indent=2))
        else:
            for line in report["lines"]:
                print(line)
            for warn in report["warnings"]:
                print(f"[WARN] {warn}", file=sys.stderr)
            print("\n[DRY-RUN] 未传入 --execute，仅执行只读预览。")
        return 0

    if args.backend == "local":
        if not args.state:
            raise FinanceKitError("--backend local 必须同时指定 --state <json 文件>")
        backend = LocalFilePortfolioBackend(args.state)
    else:
        if not args.ths_dir:
            raise FinanceKitError("--backend ths 必须同时指定 --ths-dir <ths-favorite 目录>")
        backend = ThsCliSubprocessBackend(
            args.ths_dir,
            python_executable=args.ths_python,
            credentials_file=args.ths_credentials,
            cookie_cache=args.ths_cookie_cache,
        )

    result = execute_ops(
        backend,
        ops,
        mode=args.mode,
        protected_groups=protected,
        backup_dir=Path(args.backup_dir) if args.backup_dir else Path(),
        confirm_write=args.confirm_write,
        allow_missing_names=args.allow_missing_names,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="agent-finance-kit",
        description="A 股证券代码转换与自选股安全同步护栏 CLI（不含实盘下单）",
    )
    sub = parser.add_subparsers(dest="command")

    p_sym = sub.add_parser("symbol-check", help="校验并转换 THS / 东方财富代码格式")
    p_sym.add_argument("codes", nargs="+", help="待校验代码列表，如 600519.SH 000001.SZ 1$600519")
    p_sym.add_argument("--json", action="store_true", help="输出 JSON 格式")
    p_sym.set_defaults(func=_cmd_symbol_check)

    p_prev = sub.add_parser("sync-preview", help="只读校验并预览批量同步操作清单")
    p_prev.add_argument("--ops", required=True, help="操作清单 JSON 路径")
    p_prev.add_argument("--state", help="可选：本地分组快照 JSON 路径，用于显示实时差集")
    p_prev.add_argument("--mode", choices=("append", "replace"), default="append")
    p_prev.add_argument(
        "--protected-groups",
        default=",".join(DEFAULT_PROTECTED_GROUPS),
        help="逗号分隔的保护分组名（默认空）",
    )
    p_prev.add_argument("--allow-missing-names", action="store_true", help="允许操作项缺少 names（跳过缺失标的名称 ST 核验并输出警告）")
    p_prev.add_argument("--json", action="store_true", help="输出 JSON 格式")
    p_prev.set_defaults(func=_cmd_sync_preview)

    p_apply = sub.add_parser("sync-apply", help="在显式确认与备份下执行安全同步")
    p_apply.add_argument("--ops", required=True, help="操作清单 JSON 路径")
    p_apply.add_argument("--backend", choices=("local", "ths"), default="local", help="目标后端：local=本地 JSON，ths=子进程调用 ths-favorite CLI")
    p_apply.add_argument("--state", help="local 后端状态 JSON 路径")
    p_apply.add_argument("--ths-dir", help="ths 后端对应的 ths-favorite 目录")
    p_apply.add_argument("--ths-python", help="ths 后端使用的 Python 可执行文件路径")
    p_apply.add_argument("--ths-credentials", help="ths 后端可选凭据 JSON 文件路径")
    p_apply.add_argument("--ths-cookie-cache", help="ths 后端可选 Cookie 缓存路径")
    p_apply.add_argument("--mode", choices=("append", "replace"), default="append")
    p_apply.add_argument(
        "--protected-groups",
        default=",".join(DEFAULT_PROTECTED_GROUPS),
        help="逗号分隔的保护分组名（默认空）",
    )
    p_apply.add_argument("--execute", action="store_true", help="显式开启写入（默认只读预览）")
    p_apply.add_argument("--confirm-write", action="store_true", help="二次写入确认开关")
    p_apply.add_argument("--backup-dir", help="写前全量备份目录（开启 --execute 时必填）")
    p_apply.add_argument("--allow-missing-names", action="store_true", help="允许操作项缺少 names")
    p_apply.add_argument("--json", action="store_true", help="输出 JSON 格式")
    p_apply.set_defaults(func=_cmd_sync_apply)

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not args.command:
        parser.print_help()
        return 0
    if args.command == "sync-apply" and args.execute and not args.backup_dir:
        print("错误: 开启 --execute 时必须通过 --backup-dir 指定备份目录", file=sys.stderr)
        return 1
    try:
        return int(args.func(args))
    except FinanceKitError as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
