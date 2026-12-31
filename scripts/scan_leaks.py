#!/usr/bin/env python3
"""Repeatable generic secret, private-path, cloud-ID, and artifact leak scanner.

Supports optional runtime injection of private vocabularies without storing them in git:
- --extra-pattern <REGEX> (repeatable)
- --extra-patterns-file <PATH> (one regex per line, blank lines and '#' comments ignored)
- AFK_LEAK_EXTRA_PATTERNS environment variable (newline-separated regexes)

Never prints raw matched secrets or injected pattern strings; outputs only location,
rule ID, and redacted length.
"""

from __future__ import annotations

import argparse
import fnmatch
import os
import re
import subprocess
from pathlib import Path
from typing import Iterable, List, Optional, Sequence, Tuple

PatternRule = Tuple[str, re.Pattern[str]]

_PATTERNS: List[PatternRule] = [
    ("secret_openai_key", re.compile(r"\bsk-[A-Za-z0-9]{20,}\b")),
    ("secret_github_token", re.compile(r"\b(?:ghp|gho)_[A-Za-z0-9]{20,}\b")),
    ("secret_google_key", re.compile(r"\bAIza[0-9A-Za-z_-]{20,}\b")),
    ("secret_private_key", re.compile(r"-----BEGIN [A-Z0-9 ]+PRIVATE KEY-----")),
    ("secret_bearer_token", re.compile(r"\bBearer\s+[A-Za-z0-9._~+/=-]{20,}")),
    ("secret_cookie_value", re.compile(r"\b(?:sess_tk|SESSDATA|PHPSESSID)=[A-Za-z0-9%._-]{10,}")),
    ("host_home_path", re.compile(r"(?:/home/|/Users/)[A-Za-z0-9._-]{2,}/")),
    ("host_mount_or_opt_path", re.compile(r"/(?:mnt|opt)/[A-Za-z0-9._-]{2,}(?:/|\b)")),
    ("host_tilde_dotdir", re.compile(r"~/\.(?!config/|cache/|local/)[A-Za-z0-9._-]{2,}/")),
    (
        "private_ip",
        re.compile(
            r"\b(?:10(?:\.\d{1,3}){3}|192\.168(?:\.\d{1,3}){2}|"
            r"172\.(?:1[6-9]|2\d|3[01])(?:\.\d{1,3}){2}|"
            r"100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7])(?:\.\d{1,3}){2})\b"
        ),
    ),
    ("cloud_chat_or_app_id", re.compile(r"\b(?:oc|cli)_[0-9a-f]{16,}\b")),
    ("cloud_doc_url", re.compile(r"feishu\.cn/(?:wiki|docx)/[A-Za-z0-9]{15,}")),
]

_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")

_FORBIDDEN_FILE_GLOBS = (
    ".env",
    ".env.*",
    "ths_credentials.json",
    "config.json",
    "wencai_cookie.json",
    "*_cookie_cache.json",
    "*_cache.json",
    "selfstock_backup_*.json",
    "*_backup_*.json",
    "*_ledger.jsonl",
    "report_delivery.json",
)

_IMAGE_SUFFIXES = frozenset({".png", ".jpg", ".jpeg", ".webp"})
_EXTRA_ENV_VAR = "AFK_LEAK_EXTRA_PATTERNS"


def _redact_email(email: str) -> str:
    local, _, _domain = email.partition("@")
    head = local[:1] if local else "*"
    return f"{head}***@*** (len={len(email)})"


def _is_forbidden_filename(rel_path: str) -> bool:
    name = Path(rel_path).name
    if name.endswith(".example.json"):
        return False
    if rel_path.startswith("examples/offline_demo/"):
        return False
    return any(fnmatch.fnmatch(name, pat) for pat in _FORBIDDEN_FILE_GLOBS)


def _compile_extra(raw: str, source: str, index: int) -> PatternRule:
    try:
        return (f"extra_pattern_{index}", re.compile(raw))
    except re.error as exc:
        raise ValueError(f"invalid regex in {source} (entry #{index}): {exc}") from exc


def load_extra_patterns(
    cli_patterns: Sequence[str] = (),
    patterns_file: Optional[Path] = None,
    env_value: Optional[str] = None,
) -> List[PatternRule]:
    """Load optional runtime regex rules without echoing raw patterns on error."""
    rules: List[PatternRule] = []
    next_idx = 1

    for raw in cli_patterns:
        cleaned = raw.strip()
        if not cleaned:
            continue
        rules.append(_compile_extra(cleaned, "--extra-pattern", next_idx))
        next_idx += 1

    if patterns_file is not None:
        if not patterns_file.is_file():
            raise ValueError(f"extra patterns file not found: {patterns_file}")
        try:
            content = patterns_file.read_text(encoding="utf-8")
        except OSError as exc:
            raise ValueError(f"cannot read extra patterns file {patterns_file}: {exc}") from exc
        for lineno, line in enumerate(content.splitlines(), 1):
            cleaned = line.strip()
            if not cleaned or cleaned.startswith("#"):
                continue
            rules.append(_compile_extra(cleaned, f"--extra-patterns-file:{lineno}", next_idx))
            next_idx += 1

    raw_env = os.environ.get(_EXTRA_ENV_VAR, "") if env_value is None else env_value
    for lineno, line in enumerate(raw_env.splitlines(), 1):
        cleaned = line.strip()
        if not cleaned or cleaned.startswith("#"):
            continue
        rules.append(_compile_extra(cleaned, f"{_EXTRA_ENV_VAR}:{lineno}", next_idx))
        next_idx += 1

    return rules


def _active_patterns(extra_patterns: Sequence[PatternRule] = ()) -> List[PatternRule]:
    return [*_PATTERNS, *extra_patterns]


def _scan_text(location: str, text: str, patterns: Sequence[PatternRule]) -> List[str]:
    findings: List[str] = []
    for lineno, line in enumerate(text.splitlines(), 1):
        for rule_id, regex in patterns:
            for match in regex.finditer(line):
                findings.append(f"{location}:{lineno} [{rule_id}] <redacted len={len(match.group(0))}>")
    return findings


def _scan_binary_metadata(location: str, data: bytes, patterns: Sequence[PatternRule]) -> List[str]:
    findings: List[str] = []
    runs = re.findall(rb"[ -~]{12,}", data)
    for idx, raw in enumerate(runs):
        decoded = raw.decode("ascii", errors="ignore")
        for rule_id, regex in patterns:
            for match in regex.finditer(decoded):
                findings.append(
                    f"{location}:meta[{idx}] [{rule_id}] <redacted len={len(match.group(0))}>"
                )
    return findings


def _git_lines(args: Sequence[str], cwd: Path) -> List[str]:
    proc = subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        check=True,
    )
    return [line for line in proc.stdout.splitlines() if line]


def scan_files(
    paths: Iterable[Path],
    root: Path,
    extra_patterns: Sequence[PatternRule] = (),
) -> List[str]:
    patterns = _active_patterns(extra_patterns)
    findings: List[str] = []
    for path in paths:
        if not path.is_file():
            continue
        rel = path.relative_to(root).as_posix() if path.is_relative_to(root) else str(path)
        if _is_forbidden_filename(rel):
            findings.append(f"{rel} [forbidden_filename] <redacted>")
        if path.suffix.lower() in _IMAGE_SUFFIXES:
            findings.extend(_scan_binary_metadata(rel, path.read_bytes(), patterns))
            continue
        try:
            data = path.read_bytes()
        except OSError as exc:
            findings.append(f"{rel} [read_error] {exc}")
            continue
        if b"\x00" in data[:1024]:
            continue
        text = data.decode("utf-8", errors="ignore")
        findings.extend(_scan_text(rel, text, patterns))
    return findings


def scan_tracked(cwd: Path, extra_patterns: Sequence[PatternRule] = ()) -> List[str]:
    rel_paths = _git_lines(["ls-files"], cwd)
    return scan_files((cwd / rel for rel in rel_paths), cwd, extra_patterns=extra_patterns)


def scan_staged(cwd: Path, extra_patterns: Sequence[PatternRule] = ()) -> List[str]:
    rel_paths = _git_lines(["diff", "--cached", "--name-only", "--diff-filter=ACMR"], cwd)
    return scan_files((cwd / rel for rel in rel_paths), cwd, extra_patterns=extra_patterns)


def scan_diff_range(
    cwd: Path,
    diff_range: str,
    extra_patterns: Sequence[PatternRule] = (),
) -> List[str]:
    patterns = _active_patterns(extra_patterns)
    proc = subprocess.run(
        ["git", "diff", "--unified=0", diff_range],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        check=True,
    )
    findings: List[str] = []
    current_file = "<unknown>"
    new_lineno = 0
    for line in proc.stdout.splitlines():
        if line.startswith("+++ "):
            target = line[4:]
            current_file = target[2:] if target.startswith("b/") else target
            continue
        if line.startswith("@@ "):
            m = re.search(r"\+(\d+)", line)
            new_lineno = int(m.group(1)) if m else 0
            continue
        if line.startswith("+") and not line.startswith("+++"):
            content = line[1:]
            for rule_id, regex in patterns:
                for match in regex.finditer(content):
                    findings.append(
                        f"diff:{current_file}:{new_lineno} [{rule_id}] <redacted len={len(match.group(0))}>"
                    )
            new_lineno += 1
    return findings


def scan_commits(
    cwd: Path,
    rev_spec: Sequence[str],
    extra_patterns: Sequence[PatternRule] = (),
) -> List[str]:
    patterns = _active_patterns(extra_patterns)
    commits = _git_lines(["rev-list", *rev_spec], cwd)
    findings: List[str] = []
    for sha in commits:
        short = sha[:7]
        meta = subprocess.run(
            ["git", "show", "-s", "--format=%an%n%ae%n%cn%n%ce%n%B", sha],
            cwd=str(cwd),
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        meta_lines = meta.splitlines()
        for idx, val in enumerate(meta_lines[:4]):
            if idx in (1, 3) and _EMAIL_RE.fullmatch(val.strip()) and "noreply" not in val.lower():
                findings.append(f"commit:{short} [author_or_committer_email] {_redact_email(val.strip())}")
        findings.extend(_scan_text(f"commit:{short}:msg", "\n".join(meta_lines[4:]), patterns))

        files = _git_lines(["diff-tree", "--no-commit-id", "--name-only", "-r", "--root", sha], cwd)
        for rel in files:
            if _is_forbidden_filename(rel):
                findings.append(f"commit:{short}:{rel} [forbidden_filename] <redacted>")
            blob = subprocess.run(
                ["git", "show", f"{sha}:{rel}"],
                cwd=str(cwd),
                capture_output=True,
                check=False,
            )
            if blob.returncode != 0:
                continue
            raw = blob.stdout
            if Path(rel).suffix.lower() in _IMAGE_SUFFIXES:
                findings.extend(_scan_binary_metadata(f"commit:{short}:{rel}", raw, patterns))
            elif b"\x00" not in raw[:1024]:
                findings.extend(
                    _scan_text(f"commit:{short}:{rel}", raw.decode("utf-8", errors="ignore"), patterns)
                )
    return findings


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="通用脱敏与防泄露扫描脚本")
    parser.add_argument("--cwd", type=Path, default=Path.cwd())
    parser.add_argument("--tracked", action="store_true", help="扫描所有 git 已跟踪文件")
    parser.add_argument("--staged", action="store_true", help="扫描暂存区文件")
    parser.add_argument("--diff-range", help="扫描指定 git diff 范围的新增行（如 origin/main..HEAD）")
    parser.add_argument("--commit-range", help="扫描指定 commit 范围（如 origin/main..HEAD）")
    parser.add_argument("--history", action="store_true", help="扫描 HEAD 与 origin/main 可达历史")
    parser.add_argument("--path", type=Path, help="扫描指定目录或文件（用于自测）")
    parser.add_argument(
        "--extra-pattern",
        action="append",
        default=[],
        help="运行时额外正则（可重复传入；也可通过环境变量 AFK_LEAK_EXTRA_PATTERNS 按行注入）",
    )
    parser.add_argument(
        "--extra-patterns-file",
        type=Path,
        help="运行时额外正则词表文件（UTF-8，每行一条正则，忽略空行与 # 注释）",
    )
    args = parser.parse_args(argv)

    try:
        extra_patterns = load_extra_patterns(
            cli_patterns=args.extra_pattern,
            patterns_file=args.extra_patterns_file,
        )
    except ValueError as exc:
        print(f"LEAK SCAN CONFIG ERROR: {exc}", file=os.sys.stderr)
        return 2

    if not any((args.tracked, args.staged, args.diff_range, args.commit_range, args.history, args.path)):
        args.tracked = True

    cwd = args.cwd.resolve()
    findings: List[str] = []
    if args.tracked:
        findings.extend(scan_tracked(cwd, extra_patterns=extra_patterns))
    if args.staged:
        findings.extend(scan_staged(cwd, extra_patterns=extra_patterns))
    if args.diff_range:
        findings.extend(scan_diff_range(cwd, args.diff_range, extra_patterns=extra_patterns))
    if args.commit_range:
        findings.extend(scan_commits(cwd, [args.commit_range], extra_patterns=extra_patterns))
    if args.history:
        revs = ["HEAD"]
        check_origin = subprocess.run(
            ["git", "rev-parse", "--verify", "origin/main"],
            cwd=str(cwd),
            capture_output=True,
            check=False,
        )
        if check_origin.returncode == 0:
            revs.append("origin/main")
        findings.extend(scan_commits(cwd, revs, extra_patterns=extra_patterns))
    if args.path:
        target = args.path.resolve()
        if target.is_dir():
            findings.extend(
                scan_files(sorted(p for p in target.rglob("*") if p.is_file()), target, extra_patterns=extra_patterns)
            )
        else:
            findings.extend(scan_files([target], target.parent, extra_patterns=extra_patterns))

    if findings:
        for item in findings:
            print(item)
        print(f"LEAK SCAN FAILED: {len(findings)} finding(s)")
        return 1

    print("LEAK SCAN OK: 0 findings")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
