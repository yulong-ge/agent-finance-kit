"""Unified safe portfolio synchronization guard with subprocess CLI isolation."""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Protocol, Sequence, Set, Tuple

from .errors import AuthorizationError, BackendError, GuardError, ValidationError
from .redaction import redact_secrets
from .symbols import bare_code, is_st_name, normalize_symbol, to_ths_symbol

DEFAULT_PROTECTED_GROUPS: Tuple[str, ...] = ()
VALID_OP_TYPES = frozenset({"add_only", "replace_same", "create", "rename"})
VALID_MODES = frozenset({"append", "replace"})


class PortfolioBackend(Protocol):
    def snapshot(self) -> Dict[str, List[str]]: ...
    def add_stock(self, group: str, symbol: str) -> None: ...
    def remove_stock(self, group: str, symbol: str) -> None: ...
    def create_group(self, group: str) -> None: ...
    def delete_group(self, group: str) -> None: ...


class LocalFilePortfolioBackend:
    """Offline JSON portfolio backend with atomic file writes."""

    def __init__(self, state_path: Path | str) -> None:
        self._path = Path(state_path)

    @property
    def path(self) -> Path:
        return self._path

    def _load(self) -> Dict[str, List[str]]:
        if not self._path.is_file():
            raise BackendError(f"本地分组状态文件不存在: {self._path}")
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise BackendError(f"无法读取本地分组状态文件 {self._path}: {exc}") from exc
        if not isinstance(raw, dict):
            raise BackendError(f"分组状态文件必须为 JSON 对象: {self._path}")
        groups_obj = raw.get("groups", raw)
        if not isinstance(groups_obj, dict):
            raise BackendError(f"分组状态缺少 groups 对象: {self._path}")
        result: Dict[str, List[str]] = {}
        for gname, codes in groups_obj.items():
            if not isinstance(codes, list):
                raise BackendError(f"分组 {gname!r} 成员必须为列表")
            result[str(gname)] = [normalize_symbol(str(c)) for c in codes]
        return result

    def _save(self, groups: Mapping[str, Sequence[str]]) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"groups": {k: sorted(dict.fromkeys(v)) for k, v in sorted(groups.items())}}
        fd, tmp_name = tempfile.mkstemp(prefix=".portfolio_", suffix=".tmp", dir=str(self._path.parent))
        tmp_path = Path(tmp_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fp:
                json.dump(payload, fp, ensure_ascii=False, indent=2)
                fp.write("\n")
                fp.flush()
                os.fsync(fp.fileno())
            os.replace(tmp_path, self._path)
        finally:
            tmp_path.unlink(missing_ok=True)

    def snapshot(self) -> Dict[str, List[str]]:
        return {k: list(v) for k, v in self._load().items()}

    def add_stock(self, group: str, symbol: str) -> None:
        normalized = normalize_symbol(symbol)
        groups = self._load()
        if group not in groups:
            raise BackendError(f"目标分组不存在: {group}")
        if bare_code(normalized) not in {bare_code(s) for s in groups[group]}:
            groups[group].append(normalized)
        self._save(groups)

    def remove_stock(self, group: str, symbol: str) -> None:
        target = bare_code(symbol)
        groups = self._load()
        if group not in groups:
            raise BackendError(f"待移除分组不存在: {group}")
        groups[group] = [s for s in groups[group] if bare_code(s) != target]
        self._save(groups)

    def create_group(self, group: str) -> None:
        groups = self._load()
        if group in groups:
            raise BackendError(f"分组已存在: {group}")
        groups[group] = []
        self._save(groups)

    def delete_group(self, group: str) -> None:
        groups = self._load()
        if group not in groups:
            raise BackendError(f"待删除分组不存在: {group}")
        groups.pop(group)
        self._save(groups)


class ThsCliSubprocessBackend:
    """Invoke ``ths-favorite/main.py`` exclusively via an external subprocess.

    This preserves a clean process boundary between MIT-licensed code and the
    GPL-3.0-or-later ``ths-favorite/`` subdirectory.
    """

    def __init__(
        self,
        ths_dir: Path | str,
        *,
        python_executable: Optional[str] = None,
        credentials_file: Optional[Path | str] = None,
        cookie_cache: Optional[Path | str] = None,
        timeout: float = 30.0,
    ) -> None:
        self._ths_dir = Path(ths_dir).expanduser().resolve()
        self._entrypoint = self._ths_dir / "main.py"
        if not self._entrypoint.is_file():
            raise BackendError(f"未找到 ths-favorite 入口脚本: {self._entrypoint}")
        self._python = python_executable or self._detect_python(self._ths_dir)
        self._credentials_file = str(Path(credentials_file).expanduser().resolve()) if credentials_file else None
        self._cookie_cache = str(Path(cookie_cache).expanduser().resolve()) if cookie_cache else None
        self._timeout = timeout

    @staticmethod
    def _detect_python(ths_dir: Path) -> str:
        candidates = (
            ths_dir / ".venv" / "bin" / "python",
            ths_dir / ".venv" / "Scripts" / "python.exe",
        )
        for candidate in candidates:
            if candidate.is_file():
                return str(candidate)
        return sys.executable

    def _run_cli(self, args: Sequence[str]) -> str:
        cmd: List[str] = [self._python, str(self._entrypoint)]
        if self._credentials_file:
            cmd.extend(["--credentials-file", self._credentials_file])
        if self._cookie_cache:
            cmd.extend(["--cookie-cache", self._cookie_cache])
        cmd.extend(args)

        env = dict(os.environ)
        env["PYTHONUTF8"] = "1"
        env["PYTHONPATH"] = (
            f"{self._ths_dir}{os.pathsep}{env['PYTHONPATH']}" if env.get("PYTHONPATH") else str(self._ths_dir)
        )
        try:
            proc = subprocess.run(
                cmd,
                cwd=str(self._ths_dir),
                env=env,
                capture_output=True,
                text=True,
                timeout=self._timeout,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise BackendError(f"调用 ths-favorite CLI 失败: {redact_secrets(str(exc))}") from exc

        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout).strip()
            raise BackendError(
                f"ths-favorite CLI 退出码 {proc.returncode}: {redact_secrets(detail[:400])}"
            )
        return proc.stdout

    def snapshot(self) -> Dict[str, List[str]]:
        raw = self._run_cli(["list", "--json"])
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise BackendError(f"ths-favorite list --json 输出解析失败: {exc}") from exc
        if not isinstance(payload, dict) or not isinstance(payload.get("groups"), dict):
            raise BackendError("ths-favorite list --json 输出缺少 groups 对象")
        out: Dict[str, List[str]] = {}
        for gname, entry in payload["groups"].items():
            items = entry.get("items", []) if isinstance(entry, dict) else entry
            if not isinstance(items, list):
                raise BackendError(f"分组 {gname!r} 的 items 字段格式无效")
            out[str(gname)] = [str(sym) for sym in items]
        return out

    def add_stock(self, group: str, symbol: str) -> None:
        self._run_cli(["stock", "add", group, to_ths_symbol(symbol)])

    def remove_stock(self, group: str, symbol: str) -> None:
        self._run_cli(["stock", "del", group, to_ths_symbol(symbol)])

    def create_group(self, group: str) -> None:
        self._run_cli(["group", "add", group])

    def delete_group(self, group: str) -> None:
        self._run_cli(["group", "del", group])


def load_ops(ops_path: Path | str) -> List[Dict[str, Any]]:
    path = Path(ops_path)
    if not path.is_file():
        raise ValidationError(f"操作清单文件不存在: {path}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValidationError(f"无法解析操作清单 {path}: {exc}") from exc
    if not isinstance(data, list) or not data:
        raise ValidationError(f"操作清单必须为非空 JSON 列表: {path}")
    for idx, op in enumerate(data):
        if not isinstance(op, dict) or op.get("type") not in VALID_OP_TYPES:
            raise ValidationError(f"操作项 #{idx} 类型无效: {op!r}")
    return data


def _target_codes_for_op(op: Mapping[str, Any]) -> List[str]:
    op_type = op["type"]
    if op_type in {"add_only", "create"}:
        items = op.get("stocks")
    elif op_type == "replace_same":
        items = op.get("new")
    else:
        items = op.get("new_stocks")
    if not isinstance(items, list):
        raise ValidationError(f"操作 '{op_type}' 的股票列表必须为 JSON 数组")
    return [normalize_symbol(str(c)) for c in items]


def _lookup_name(names: Mapping[str, Any], symbol: str) -> Optional[str]:
    bare = bare_code(symbol)
    for key in (symbol, symbol.upper(), bare):
        val = names.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return None


def validate_ops(
    ops: Sequence[Mapping[str, Any]],
    *,
    mode: str = "append",
    protected_groups: Sequence[str] = DEFAULT_PROTECTED_GROUPS,
    allow_missing_names: bool = False,
) -> List[str]:
    """Validate operations and return non-fatal warnings.

    Raises explicit exceptions on invalid operation types, protected-group edits,
    destructive ops in append mode, ST/*ST names, or missing names (unless
    ``allow_missing_names=True``).
    """
    if mode not in VALID_MODES:
        raise ValidationError(f"无效模式: {mode!r}，仅支持 append 或 replace")
    protected: Set[str] = {g.strip() for g in protected_groups if str(g).strip()}
    warnings: List[str] = []

    for idx, op in enumerate(ops):
        op_type = op.get("type")
        if op_type not in VALID_OP_TYPES:
            raise ValidationError(f"操作项 #{idx} 类型无效: {op_type!r}")

        targets: List[str] = []
        if op_type == "rename":
            old_name = str(op.get("old") or "").strip()
            new_name = str(op.get("new") or "").strip()
            if not old_name or not new_name:
                raise ValidationError(f"操作项 #{idx} (rename) 缺少 old 或 new 分组名")
            if old_name == new_name:
                raise ValidationError(f"操作项 #{idx} (rename) 的 old 与 new 不能相同: {old_name!r}")
            if old_name == "__deleted__":
                raise ValidationError(
                    f"操作项 #{idx} (rename) 不再使用 '__deleted__'；新建分组请改用 type='create'"
                )
            targets.extend([old_name, new_name])
        else:
            gname = str(op.get("group") or "").strip()
            if not gname:
                raise ValidationError(f"操作项 #{idx} ({op_type}) 缺少 group")
            targets.append(gname)

        for target in targets:
            if target in protected:
                raise AuthorizationError(f"分组 '{target}' 属于保护分组，拒绝自动化修改")

        if mode == "append" and op_type in {"replace_same", "rename"}:
            raise GuardError(
                f"当前为 --mode append（仅补充），拒绝执行删除性操作 '{op_type}'（操作项 #{idx}）"
            )

        target_codes = _target_codes_for_op(op)
        names_raw = op.get("names")
        if names_raw is None:
            names: Dict[str, Any] = {}
        elif isinstance(names_raw, Mapping):
            names = dict(names_raw)
        else:
            raise ValidationError(f"操作项 #{idx} 的 names 字段必须为 JSON 对象")

        for code, name in names.items():
            if is_st_name(str(name)):
                raise ValidationError(f"禁止写入 ST/*ST 标的: {code} ({name})")

        missing = [sym for sym in target_codes if _lookup_name(names, sym) is None]
        if missing:
            msg = f"操作项 #{idx} ({op_type}) 缺少名称映射，无法完成 ST 核验: {', '.join(missing)}"
            if not allow_missing_names:
                raise ValidationError(
                    msg + "（请补充 names 字段，或在确认不含 ST 后显式传入 --allow-missing-names）"
                )
            warnings.append(msg)

    return warnings


def write_backup(backup_dir: Path | str, snapshot: Mapping[str, Sequence[str]]) -> Path:
    """Atomically persist a full portfolio snapshot and verify read-back integrity."""
    target_dir = Path(backup_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S_%fZ")
    backup_path = target_dir / f"portfolio_backup_{ts}.json"
    payload = {name: sorted(codes) for name, codes in sorted(snapshot.items())}

    fd, tmp_name = tempfile.mkstemp(prefix=".backup_", suffix=".tmp", dir=str(target_dir))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fp:
            json.dump(payload, fp, ensure_ascii=False, indent=2)
            fp.write("\n")
            fp.flush()
            os.fsync(fp.fileno())
        if os.name == "posix":
            os.chmod(tmp_path, stat.S_IRUSR | stat.S_IWUSR)
        os.replace(tmp_path, backup_path)
    finally:
        tmp_path.unlink(missing_ok=True)

    verified = json.loads(backup_path.read_text(encoding="utf-8"))
    if verified != payload:
        raise GuardError(f"备份回读校验不一致: {backup_path}")
    return backup_path


def _expected_after(
    before: Mapping[str, Sequence[str]],
    ops: Sequence[Mapping[str, Any]],
) -> Tuple[Dict[str, Set[str]], Set[str]]:
    expected: Dict[str, Set[str]] = {
        g: {bare_code(c) for c in codes} for g, codes in before.items()
    }
    touched: Set[str] = set()
    for op in ops:
        op_type = op["type"]
        codes = {bare_code(c) for c in _target_codes_for_op(op)}
        if op_type == "add_only":
            g = str(op["group"]).strip()
            touched.add(g)
            expected.setdefault(g, set()).update(codes)
        elif op_type == "replace_same":
            g = str(op["group"]).strip()
            touched.add(g)
            expected[g] = codes
        elif op_type == "create":
            g = str(op["group"]).strip()
            touched.add(g)
            expected[g] = codes
        elif op_type == "rename":
            old_name = str(op["old"]).strip()
            new_name = str(op["new"]).strip()
            touched.update([old_name, new_name])
            expected.pop(old_name, None)
            expected[new_name] = codes
    return expected, touched


def preview_ops(
    ops: Sequence[Mapping[str, Any]],
    *,
    mode: str = "append",
    protected_groups: Sequence[str] = DEFAULT_PROTECTED_GROUPS,
    allow_missing_names: bool = False,
    before_snapshot: Optional[Mapping[str, Sequence[str]]] = None,
) -> Dict[str, Any]:
    """Validate and preview operations without mutating any portfolio state."""
    warnings = validate_ops(
        ops,
        mode=mode,
        protected_groups=protected_groups,
        allow_missing_names=allow_missing_names,
    )
    lines: List[str] = []
    for idx, op in enumerate(ops, 1):
        op_type = op["type"]
        targets = _target_codes_for_op(op)
        if op_type == "add_only":
            g = str(op["group"]).strip()
            if before_snapshot is not None and g in before_snapshot:
                existing = {bare_code(c) for c in before_snapshot[g]}
                to_add = [c for c in targets if bare_code(c) not in existing]
                lines.append(f"[{idx}/{len(ops)}] [PREVIEW] 补充 {g}: +{len(to_add)} {to_add}")
            else:
                lines.append(f"[{idx}/{len(ops)}] [PREVIEW] 补充 {g}: +{len(targets)} {targets}")
        elif op_type == "replace_same":
            g = str(op["group"]).strip()
            new_bare = {bare_code(c) for c in targets}
            if before_snapshot is not None and g in before_snapshot:
                current = list(before_snapshot[g])
                existing_bare = {bare_code(c) for c in current}
                to_add = [c for c in targets if bare_code(c) not in existing_bare]
                to_del = [c for c in current if bare_code(c) not in new_bare]
                lines.append(
                    f"[{idx}/{len(ops)}] [PREVIEW] 替换 {g}: +{len(to_add)} {to_add} / -{len(to_del)} {to_del}"
                )
            else:
                lines.append(
                    f"[{idx}/{len(ops)}] [PREVIEW] 替换 {g}: 目标 {len(targets)} {targets}（执行时按实时快照计算删除差集）"
                )
        elif op_type == "create":
            g = str(op["group"]).strip()
            lines.append(f"[{idx}/{len(ops)}] [PREVIEW] 新建 {g}: +{len(targets)} {targets}")
        elif op_type == "rename":
            old_name = str(op["old"]).strip()
            new_name = str(op["new"]).strip()
            lines.append(
                f"[{idx}/{len(ops)}] [PREVIEW] 改名 {old_name} -> {new_name}: +{len(targets)} {targets}"
            )
    return {
        "mode": mode,
        "execute": False,
        "operations": len(ops),
        "warnings": warnings,
        "lines": lines,
    }


def execute_ops(
    backend: PortfolioBackend,
    ops: Sequence[Mapping[str, Any]],
    *,
    mode: str = "append",
    protected_groups: Sequence[str] = DEFAULT_PROTECTED_GROUPS,
    backup_dir: Path | str,
    confirm_write: bool = False,
    allow_missing_names: bool = False,
    sleep_sec: float = 0.05,
) -> Dict[str, Any]:
    """Execute validated ops with pre-write backup, add-before-delete, and read-back verification."""
    if not confirm_write:
        raise AuthorizationError("写入操作必须显式确认（confirm_write=True / --confirm-write）")

    warnings = validate_ops(
        ops,
        mode=mode,
        protected_groups=protected_groups,
        allow_missing_names=allow_missing_names,
    )

    before = backend.snapshot()
    backup_path = write_backup(backup_dir, before)
    expected, touched = _expected_after(before, ops)
    live: Dict[str, List[str]] = {g: list(codes) for g, codes in before.items()}

    for op in ops:
        op_type = op["type"]
        targets = _target_codes_for_op(op)
        if op_type == "add_only":
            gname = str(op["group"]).strip()
            if gname not in live:
                raise GuardError(f"目标分组不存在（补充模式不自动建组）: {gname}")
            existing_bare = {bare_code(c) for c in live[gname]}
            for sym in targets:
                if bare_code(sym) not in existing_bare:
                    backend.add_stock(gname, sym)
                    live[gname].append(sym)
                    existing_bare.add(bare_code(sym))
                    if sleep_sec > 0:
                        time.sleep(sleep_sec)
        elif op_type == "replace_same":
            gname = str(op["group"]).strip()
            if gname not in live:
                raise GuardError(f"目标分组不存在（替换模式请先用 create 建组）: {gname}")
            current_items = list(live[gname])
            existing_bare = {bare_code(c) for c in current_items}
            new_bare = {bare_code(c) for c in targets}
            # Add target items first so an interruption never leaves the group empty.
            for sym in targets:
                if bare_code(sym) not in existing_bare:
                    backend.add_stock(gname, sym)
                    live[gname].append(sym)
                    existing_bare.add(bare_code(sym))
                    if sleep_sec > 0:
                        time.sleep(sleep_sec)
            # Delete strictly against the live snapshot diff, never a stale static list.
            for sym in current_items:
                if bare_code(sym) not in new_bare:
                    backend.remove_stock(gname, sym)
                    live[gname] = [c for c in live[gname] if bare_code(c) != bare_code(sym)]
                    if sleep_sec > 0:
                        time.sleep(sleep_sec)
        elif op_type == "create":
            gname = str(op["group"]).strip()
            if gname in live:
                raise GuardError(f"分组已存在，拒绝重复创建: {gname}")
            backend.create_group(gname)
            live[gname] = []
            if sleep_sec > 0:
                time.sleep(max(sleep_sec, 0.2))
            for sym in targets:
                backend.add_stock(gname, sym)
                live[gname].append(sym)
                if sleep_sec > 0:
                    time.sleep(sleep_sec)
        elif op_type == "rename":
            old_name = str(op["old"]).strip()
            new_name = str(op["new"]).strip()
            if old_name not in live:
                raise GuardError(f"待改名原分组不存在: {old_name}")
            if new_name in live:
                raise GuardError(f"改名目标分组已存在: {new_name}")
            backend.create_group(new_name)
            live[new_name] = []
            if sleep_sec > 0:
                time.sleep(max(sleep_sec, 0.2))
            for sym in targets:
                backend.add_stock(new_name, sym)
                live[new_name].append(sym)
                if sleep_sec > 0:
                    time.sleep(sleep_sec)
            for sym in list(live[old_name]):
                backend.remove_stock(old_name, sym)
                if sleep_sec > 0:
                    time.sleep(sleep_sec)
            backend.delete_group(old_name)
            live.pop(old_name, None)
            if sleep_sec > 0:
                time.sleep(max(sleep_sec, 0.2))

    after = backend.snapshot()
    mismatches: List[str] = []
    for gname in sorted(touched):
        exp = expected.get(gname)
        got = {bare_code(c) for c in after[gname]} if gname in after else None
        if exp != got:
            mismatches.append(
                f"目标分组 '{gname}' 回读不一致: expected={sorted(exp or [])} actual={sorted(got or [])}"
            )
    for gname in sorted(set(before.keys()) - touched):
        before_set = {bare_code(c) for c in before[gname]}
        after_set = {bare_code(c) for c in after[gname]} if gname in after else None
        if before_set != after_set:
            mismatches.append(f"非目标分组 '{gname}' 发生意外变动（备份: {backup_path}）")

    if mismatches:
        raise GuardError("写后回读校验失败: " + "; ".join(mismatches))

    return {
        "mode": mode,
        "execute": True,
        "operations": len(ops),
        "warnings": warnings,
        "backup_path": str(backup_path),
        "verified_groups": sorted(touched),
    }
