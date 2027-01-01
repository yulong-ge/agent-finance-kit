#!/usr/bin/env python3
"""
批量同步自选股分组（默认只读预览）。

复用 `agent_finance_kit.guard`：
1. 默认只读预览（不登录、不写入任何后端）；
2. 云端或本地写入均须同时显式传入 --execute --confirm-write --backup-dir <目录>；
3. 自定义保护分组默认为空元组，由用户通过 --protected-groups 传入；
4. 拦截 ST / *ST / 全角变体；缺失 names 字段时默认阻断（除非显式 --allow-missing-names）；
5. --mode append 禁止 replace_same / rename 等删除性操作；
6. --backend ths 仅通过独立子进程调用 `ths-favorite/main.py` CLI，不在进程内 import ths-favorite；
7. 写前原子备份并回读校验，写后按实时快照差集执行先增后删并全量回读核验。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Iterable, List, Optional

REPO_ROOT = Path(__file__).resolve().parents[3]
if str(REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "src"))

from agent_finance_kit.errors import FinanceKitError
from agent_finance_kit.guard import (
    DEFAULT_PROTECTED_GROUPS,
    LocalFilePortfolioBackend,
    ThsCliSubprocessBackend,
    execute_ops,
    load_ops,
    preview_ops,
    validate_ops,
)
from agent_finance_kit.symbols import is_st_name

__all__ = [
    "DEFAULT_PROTECTED_GROUPS",
    "build_parser",
    "execute_ops",
    "is_st_name",
    "load_ops",
    "main",
    "preview_ops",
    "resolve_ths_dir",
    "validate_ops",
]


def resolve_ths_dir(explicit: Optional[str]) -> Path:
    if explicit:
        return Path(explicit).expanduser().resolve()
    env_dir = os.environ.get("THS_FAVORITE_DIR")
    if env_dir:
        return Path(env_dir).expanduser().resolve()
    return REPO_ROOT / "ths-favorite"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="批量同步自选股分组（默认只读预览，复用 agent_finance_kit.guard）")
    parser.add_argument("--ops", required=True, help="操作清单 JSON 文件路径")
    parser.add_argument(
        "--backend",
        choices=("ths", "local"),
        default="ths",
        help="写入后端：ths=独立子进程调用 ths-favorite CLI，local=本地 JSON 状态文件",
    )
    parser.add_argument("--state", help="local 后端分组状态 JSON 文件路径（预览时也可传入以展示实时差集）")
    parser.add_argument("--ths-dir", help="ths-favorite 目录路径（也可通过 THS_FAVORITE_DIR 指定）")
    parser.add_argument("--ths-python", help="运行 ths-favorite CLI 的 Python 可执行文件路径")
    parser.add_argument("--ths-credentials", help="ths-favorite 可选凭据 JSON 文件路径（--credentials-file）")
    parser.add_argument("--ths-cookie-cache", help="ths-favorite 可选 Cookie 缓存路径")
    parser.add_argument(
        "--mode",
        choices=("append", "replace"),
        default="append",
        help="操作模式：append=仅补充，replace=允许替换/改名",
    )
    parser.add_argument(
        "--protected-groups",
        default=",".join(DEFAULT_PROTECTED_GROUPS),
        help="逗号分隔的保护分组名（默认空）",
    )
    parser.add_argument(
        "--allow-missing-names",
        action="store_true",
        help="允许操作项缺少 names 字段（跳过缺失标的名称的 ST 检查并输出警告）",
    )
    parser.add_argument("--execute", action="store_true", help="显式开启写入（默认只读预览）")
    parser.add_argument("--confirm-write", action="store_true", help="二次写入确认开关（与 --execute 同时传入）")
    parser.add_argument("--backup-dir", help="写前全量备份目录（与 --execute 同时传入）")
    parser.add_argument("--json", action="store_true", help="输出 JSON 格式")
    return parser


def main(argv: Optional[Iterable[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    protected: List[str] = [g.strip() for g in args.protected_groups.split(",") if g.strip()]

    try:
        ops = load_ops(Path(args.ops))
        if not args.execute:
            before = LocalFilePortfolioBackend(args.state).snapshot() if args.state else None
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
                print(f"\n[DRY-RUN] 共 {report['operations']} 个操作，未登录也未写入任何后端。")
            return 0

        if not args.confirm_write:
            raise FinanceKitError("写入操作必须同时传入 --execute 与 --confirm-write")
        if not args.backup_dir:
            raise FinanceKitError("写入操作必须通过 --backup-dir 指定备份目录")

        if args.backend == "local":
            if not args.state:
                raise FinanceKitError("--backend local 必须同时传入 --state <json 文件>")
            backend = LocalFilePortfolioBackend(args.state)
        else:
            backend = ThsCliSubprocessBackend(
                resolve_ths_dir(args.ths_dir),
                python_executable=args.ths_python,
                credentials_file=args.ths_credentials,
                cookie_cache=args.ths_cookie_cache,
            )

        result = execute_ops(
            backend,
            ops,
            mode=args.mode,
            protected_groups=protected,
            backup_dir=Path(args.backup_dir),
            confirm_write=True,
            allow_missing_names=args.allow_missing_names,
        )
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except FinanceKitError as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
