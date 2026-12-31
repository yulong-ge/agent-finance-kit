#!/usr/bin/env python3
"""Repeatable secret, private-path, internal-ID, and artifact leak scanner.

Never prints raw matched secrets; outputs only location, rule ID, and redacted length.
"""

from __future__ import annotations

import argparse
import fnmatch
import re
import subprocess
import sys
from pathlib import Path
from typing import Iterable, List, Sequence, Tuple

# Build sensitive marker regexes via concatenation so this script does not match itself.
_PATTERNS: List[Tuple[str, re.Pattern[str]]] = [
    ("secret_openai_key", re.compile(r"\b" + "sk-" + r"[A-Za-z0-9]{20,}\b")),
    ("secret_github_token", re.compile(r"\b(?:" + "ghp_" + "|" + "gho_" + r")[A-Za-z0-9]{20,}\b")),
    ("secret_google_key", re.compile(r"\b" + "AIza" + r"[0-9A-Za-z_-]{20,}\b")),
    ("secret_private_key", re.compile(r"-----BEGIN [A-Z0-9 ]*" + "PRIVATE KEY" + r"-----")),
    ("secret_bearer_token", re.compile(r"\bBearer\s+[A-Za-z0-9._~+/=-]{20,}")),
    ("secret_cookie_value", re.compile(r"\b(?:sess_tk|SESSDATA|PHPSESSID)=[A-Za-z0-9%._-]{10,}")),
    ("host_home_path", re.compile(r"(?:/" + "home" + r"/|/" + "Users" + r"/)[A-Za-z0-9._-]{2,}/")),
    ("host_mnt_path", re.compile(r"/" + "mnt" + r"/(?:" + "nvme-data" + "|" + "hdd" + r")\b")),
    ("host_opt_tracker", re.compile(r"/" + "opt" + r"/" + "aifeedtracker" + r"\b")),
    ("host_hermes_dir", re.compile(r"~/\." + "hermes" + r"/")),
    (
        "private_ip",
        re.compile(
            r"\b(?:10(?:\.\d{1,3}){3}|192\.168(?:\.\d{1,3}){2}|"
            r"172\.(?:1[6-9]|2\d|3[01])(?:\.\d{1,3}){2}|"
            r"100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7])(?:\.\d{1,3}){2})\b"
        ),
    ),
    ("feishu_chat_or_app_id", re.compile(r"\b(?:" + "oc_" + "|" + "cli_" + r")[0-9a-f]{16,}\b")),
    ("feishu_doc_url", re.compile(r"feishu\.cn/(?:wiki|docx)/[A-Za-z0-9]{15,}")),
    (
        "internal_marker",
        re.compile(r"\b(?:" + "bot-2" + "|" + "longNH55" + "|" + "orca-data" + "|" + "wx-cli" + r")\b"),
    ),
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
_SKIP_TEXT_PATHS = frozenset({"scripts/scan_leaks.py"})


def _redact_email(email: str) -> str:
    local, _, domain = email.partition("@")
    head = local[:1] if local else "*"
    return f"{head}***@*** (len={len(email)})"


def _is_forbidden_filename(rel_path: str) -> bool:
    name = Path(rel_path).name
    if name.endswith(".example.json"):
        return False
    if rel_path.startswith("examples/offline_demo/"):
        return False
    return any(fnmatch.fnmatch(name, pat) for pat in _FORBIDDEN_FILE_GLOBS)


def _scan_text(location: str, text: str) -> List[str]:
    findings: List[str] = []
    for lineno, line in enumerate(text.splitlines(), 1):
        for rule_id, regex in _PATTERNS:
            for match in regex.finditer(line):
                findings.append(f"{location}:{lineno} [{rule_id}] <redacted len={len(match.group(0))}>")
    return findings


def _scan_binary_metadata(location: str, data: bytes) -> List[str]:
    findings: List[str] = []
    # Extract printable ASCII runs to detect paths or secrets embedded in EXIF/PNG text chunks.
    runs = re.findall(rb"[ -~]{12,}", data)
    for idx, raw in enumerate(runs):
        decoded = raw.decode("ascii", errors="ignore")
        for rule_id, regex in _PATTERNS:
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


def scan_files(paths: Iterable[Path], root: Path) -> List[str]:
    findings: List[str] = []
    for path in paths:
        if not path.is_file():
            continue
        rel = path.relative_to(root).as_posix() if path.is_relative_to(root) else str(path)
        if _is_forbidden_filename(rel):
            findings.append(f"{rel} [forbidden_filename] <redacted>")
        if rel in _SKIP_TEXT_PATHS:
            continue
        if path.suffix.lower() in _IMAGE_SUFFIXES:
            findings.extend(_scan_binary_metadata(rel, path.read_bytes()))
            continue
        try:
            data = path.read_bytes()
        except OSError as exc:
            findings.append(f"{rel} [read_error] {exc}")
            continue
        if b"\x00" in data[:1024]:
            continue
        text = data.decode("utf-8", errors="ignore")
        findings.extend(_scan_text(rel, text))
    return findings


def scan_tracked(cwd: Path) -> List[str]:
    rel_paths = _git_lines(["ls-files"], cwd)
    return scan_files((cwd / rel for rel in rel_paths), cwd)


def scan_staged(cwd: Path) -> List[str]:
    rel_paths = _git_lines(["diff", "--cached", "--name-only", "--diff-filter=ACMR"], cwd)
    return scan_files((cwd / rel for rel in rel_paths), cwd)


def scan_commits(cwd: Path, rev_spec: Sequence[str]) -> List[str]:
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
        findings.extend(_scan_text(f"commit:{short}:msg", "\n".join(meta_lines[4:])))

        files = _git_lines(["diff-tree", "--no-commit-id", "--name-only", "-r", "--root", sha], cwd)
        for rel in files:
            if _is_forbidden_filename(rel):
                findings.append(f"commit:{short}:{rel} [forbidden_filename] <redacted>")
            if rel in _SKIP_TEXT_PATHS:
                continue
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
                findings.extend(_scan_binary_metadata(f"commit:{short}:{rel}", raw))
            elif b"\x00" not in raw[:1024]:
                findings.extend(_scan_text(f"commit:{short}:{rel}", raw.decode("utf-8", errors="ignore")))
    return findings


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="脱敏与防泄露扫描脚本")
    parser.add_argument("--cwd", type=Path, default=Path.cwd())
    parser.add_argument("--tracked", action="store_true", help="扫描所有 git 已跟踪文件")
    parser.add_argument("--staged", action="store_true", help="扫描暂存区文件")
    parser.add_argument("--commit-range", help="扫描指定 commit 范围（如 origin/main..HEAD）")
    parser.add_argument("--history", action="store_true", help="扫描 HEAD 与 origin/main 可达历史")
    parser.add_argument("--path", type=Path, help="扫描指定目录或文件（用于自测）")
    args = parser.parse_args(argv)

    if not any((args.tracked, args.staged, args.commit_range, args.history, args.path)):
        args.tracked = True

    cwd = args.cwd.resolve()
    findings: List[str] = []
    if args.tracked:
        findings.extend(scan_tracked(cwd))
    if args.staged:
        findings.extend(scan_staged(cwd))
    if args.commit_range:
        findings.extend(scan_commits(cwd, [args.commit_range]))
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
        findings.extend(scan_commits(cwd, revs))
    if args.path:
        target = args.path.resolve()
        if target.is_dir():
            findings.extend(scan_files(sorted(p for p in target.rglob("*") if p.is_file()), target))
        else:
            findings.extend(scan_files([target], target.parent))

    if findings:
        for item in findings:
            print(item)
        print(f"LEAK SCAN FAILED: {len(findings)} finding(s)")
        return 1

    print("LEAK SCAN OK: 0 findings")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
