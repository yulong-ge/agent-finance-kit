#!/usr/bin/env python3
"""Repeatable generic secret, private-path, cloud-ID, and artifact leak scanner.

Supports optional runtime injection of private vocabularies without storing them in git:
- --extra-pattern <REGEX> (repeatable)
- --extra-patterns-file <PATH> (one regex per line, blank lines and '#' comments ignored)
- AFK_LEAK_EXTRA_PATTERNS environment variable (newline-separated regexes)

Reports tracked-tree, per-commit history (full patch including deletions, messages,
author/committer metadata, and image metadata), and build-archive results in clearly
separated sections. Never prints raw matched secrets or injected pattern strings.
"""

from __future__ import annotations

import argparse
import fnmatch
import os
import re
import subprocess
import sys
import tarfile
import zipfile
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
_ZIP_ARCHIVE_SUFFIXES = frozenset({".whl", ".zip"})
_TAR_ARCHIVE_SUFFIXES = frozenset({".tar", ".tgz"})
_EXTRA_ENV_VAR = "AFK_LEAK_EXTRA_PATTERNS"
_HUNK_HEADER_RE = re.compile(r"^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@")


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


def _is_supported_archive(path: Path) -> bool:
    lower = path.name.lower()
    return (
        path.suffix.lower() in _ZIP_ARCHIVE_SUFFIXES
        or path.suffix.lower() in _TAR_ARCHIVE_SUFFIXES
        or lower.endswith(".tar.gz")
        or lower.endswith(".tar.bz2")
        or lower.endswith(".tar.xz")
    )


def _compile_extra(raw: str, source: str, index: int) -> PatternRule:
    try:
        return (f"extra_pattern_{index}", re.compile(raw))
    except re.error as exc:
        # Omit the raw pattern string so injected private vocabulary never leaks to stderr.
        raise ValueError(f"invalid regex in {source} (entry #{index}): {type(exc).__name__}") from exc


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


def _scan_bytes(location: str, rel_name: str, data: bytes, patterns: Sequence[PatternRule]) -> List[str]:
    findings: List[str] = []
    if _is_forbidden_filename(rel_name):
        findings.append(f"{location} [forbidden_filename] <redacted>")
    if Path(rel_name).suffix.lower() in _IMAGE_SUFFIXES:
        findings.extend(_scan_binary_metadata(location, data, patterns))
        return findings
    if b"\x00" in data[:1024]:
        return findings
    findings.extend(_scan_text(location, data.decode("utf-8", errors="ignore"), patterns))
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
        try:
            data = path.read_bytes()
        except OSError as exc:
            findings.append(f"{rel} [read_error] {exc}")
            continue
        findings.extend(_scan_bytes(rel, rel, data, patterns))
    return findings


def scan_tracked(cwd: Path, extra_patterns: Sequence[PatternRule] = ()) -> List[str]:
    rel_paths = _git_lines(["ls-files"], cwd)
    return scan_files((cwd / rel for rel in rel_paths), cwd, extra_patterns=extra_patterns)


def scan_staged(cwd: Path, extra_patterns: Sequence[PatternRule] = ()) -> List[str]:
    rel_paths = _git_lines(["diff", "--cached", "--name-only", "--diff-filter=ACMR"], cwd)
    return scan_files((cwd / rel for rel in rel_paths), cwd, extra_patterns=extra_patterns)


def _scan_unified_patch(prefix: str, patch_text: str, patterns: Sequence[PatternRule], *, include_deletions: bool) -> List[str]:
    findings: List[str] = []
    old_file = "<unknown>"
    new_file = "<unknown>"
    old_lineno = 0
    new_lineno = 0
    for line in patch_text.splitlines():
        if line.startswith("--- "):
            target = line[4:]
            old_file = target[2:] if target.startswith("a/") else target
            continue
        if line.startswith("+++ "):
            target = line[4:]
            new_file = target[2:] if target.startswith("b/") else target
            continue
        if line.startswith("@@ "):
            match = _HUNK_HEADER_RE.match(line)
            if match:
                old_lineno = int(match.group(1))
                new_lineno = int(match.group(2))
            continue
        if line.startswith("+") and not line.startswith("+++"):
            content = line[1:]
            loc = f"{prefix}(+):{new_file}:{new_lineno}" if include_deletions else f"{prefix}:{new_file}:{new_lineno}"
            for rule_id, regex in patterns:
                for m in regex.finditer(content):
                    findings.append(f"{loc} [{rule_id}] <redacted len={len(m.group(0))}>")
            new_lineno += 1
        elif line.startswith("-") and not line.startswith("---"):
            if include_deletions:
                content = line[1:]
                for rule_id, regex in patterns:
                    for m in regex.finditer(content):
                        findings.append(
                            f"{prefix}(-):{old_file}:{old_lineno} [{rule_id}] <redacted len={len(m.group(0))}>"
                        )
            old_lineno += 1
    return findings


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
    return _scan_unified_patch("diff", proc.stdout, patterns, include_deletions=False)


def scan_commits_detailed(
    cwd: Path,
    rev_spec: Sequence[str],
    extra_patterns: Sequence[PatternRule] = (),
) -> List[Tuple[str, List[str]]]:
    """Scan every commit in rev_spec: metadata, message, full +/- patch, and image metadata."""
    patterns = _active_patterns(extra_patterns)
    commits = _git_lines(["rev-list", *rev_spec], cwd)
    report: List[Tuple[str, List[str]]] = []
    for sha in commits:
        short = sha[:7]
        findings: List[str] = []
        meta = subprocess.run(
            ["git", "show", "-s", "--format=%an%n%ae%n%cn%n%ce%n%B", sha],
            cwd=str(cwd),
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        meta_lines = meta.splitlines()
        for idx, val in enumerate(meta_lines[:4]):
            stripped = val.strip()
            if idx in (1, 3) and _EMAIL_RE.fullmatch(stripped) and "noreply" not in stripped.lower():
                findings.append(f"commit:{short} [author_or_committer_email] {_redact_email(stripped)}")
            elif idx in (0, 2) and stripped:
                for rule_id, regex in patterns:
                    for m in regex.finditer(stripped):
                        findings.append(
                            f"commit:{short}:author_or_committer [{rule_id}] <redacted len={len(m.group(0))}>"
                        )
        findings.extend(_scan_text(f"commit:{short}:msg", "\n".join(meta_lines[4:]), patterns))

        files = _git_lines(["diff-tree", "--no-commit-id", "--name-only", "-r", "--root", "-m", sha], cwd)
        for rel in sorted(dict.fromkeys(files)):
            if _is_forbidden_filename(rel):
                findings.append(f"commit:{short}:{rel} [forbidden_filename] <redacted>")
            if Path(rel).suffix.lower() in _IMAGE_SUFFIXES:
                blob = subprocess.run(
                    ["git", "show", f"{sha}:{rel}"],
                    cwd=str(cwd),
                    capture_output=True,
                    check=False,
                )
                if blob.returncode == 0:
                    findings.extend(_scan_binary_metadata(f"commit:{short}:{rel}", blob.stdout, patterns))

        patch_proc = subprocess.run(
            ["git", "show", "--format=", "--unified=0", "--root", "-m", sha],
            cwd=str(cwd),
            capture_output=True,
            text=True,
            errors="ignore",
            check=True,
        )
        findings.extend(
            _scan_unified_patch(f"commit:{short}:patch", patch_proc.stdout, patterns, include_deletions=True)
        )
        report.append((short, findings))
    return report


def scan_commits(
    cwd: Path,
    rev_spec: Sequence[str],
    extra_patterns: Sequence[PatternRule] = (),
) -> List[str]:
    flat: List[str] = []
    for _short, findings in scan_commits_detailed(cwd, rev_spec, extra_patterns=extra_patterns):
        flat.extend(findings)
    return flat


def _expand_archive_targets(targets: Sequence[Path]) -> List[Path]:
    archives: List[Path] = []
    for target in targets:
        resolved = target.resolve()
        if not resolved.exists():
            raise ValueError(f"archive target not found: {target}")
        if resolved.is_dir():
            found = sorted(p for p in resolved.iterdir() if p.is_file() and _is_supported_archive(p))
            if not found:
                raise ValueError(f"no supported archive files (.whl/.zip/.tar.gz/.tgz/.tar) found in: {target}")
            archives.extend(found)
        elif _is_supported_archive(resolved):
            archives.append(resolved)
        else:
            raise ValueError(f"unsupported archive format: {target}")
    return archives


def scan_archives(
    targets: Sequence[Path],
    extra_patterns: Sequence[PatternRule] = (),
) -> List[Tuple[str, List[str]]]:
    """Scan all members inside wheel/zip/sdist tar archives."""
    patterns = _active_patterns(extra_patterns)
    archives = _expand_archive_targets(targets)
    results: List[Tuple[str, List[str]]] = []
    for archive_path in archives:
        findings: List[str] = []
        label = archive_path.name
        if archive_path.suffix.lower() in _ZIP_ARCHIVE_SUFFIXES:
            try:
                with zipfile.ZipFile(archive_path, "r") as zf:
                    for info in zf.infolist():
                        if info.is_dir():
                            continue
                        data = zf.read(info.filename)
                        findings.extend(
                            _scan_bytes(f"archive:{label}:{info.filename}", info.filename, data, patterns)
                        )
            except zipfile.BadZipFile as exc:
                raise ValueError(f"corrupt zip/wheel archive: {archive_path}") from exc
        else:
            try:
                with tarfile.open(archive_path, "r:*") as tf:
                    for member in tf.getmembers():
                        if not member.isfile():
                            continue
                        extracted = tf.extractfile(member)
                        if extracted is None:
                            continue
                        data = extracted.read()
                        findings.extend(
                            _scan_bytes(f"archive:{label}:{member.name}", member.name, data, patterns)
                        )
            except tarfile.TarError as exc:
                raise ValueError(f"corrupt tar archive: {archive_path}") from exc
        results.append((label, findings))
    return results


def _print_section(title: str, findings: Sequence[str], label: str) -> int:
    print(f"== {title} ==")
    for item in findings:
        print(item)
    print(f"{label}: {len(findings)} finding(s)")
    return len(findings)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="通用脱敏与防泄露扫描脚本")
    parser.add_argument("--cwd", type=Path, default=Path.cwd())
    parser.add_argument("--tracked", action="store_true", help="扫描最新 git 已跟踪文件树")
    parser.add_argument("--staged", action="store_true", help="扫描暂存区文件")
    parser.add_argument("--diff-range", help="扫描指定 git diff 范围的净新增行（如 origin/main..HEAD）")
    parser.add_argument("--commit-range", help="逐提交扫描指定 commit 范围（含完整 +/- diff、提交信息与元数据）")
    parser.add_argument("--history", action="store_true", help="逐提交扫描 HEAD 与 origin/main 可达历史")
    parser.add_argument(
        "--archive",
        "--dist",
        dest="archives",
        action="append",
        type=Path,
        default=[],
        help="扫描构建产物目录或压缩包（支持 .whl/.zip/.tar.gz/.tgz/.tar，可重复传入）",
    )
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
        print(f"LEAK SCAN CONFIG ERROR: {exc}", file=sys.stderr)
        return 2

    if not any((args.tracked, args.staged, args.diff_range, args.commit_range, args.history, args.archives, args.path)):
        args.tracked = True

    cwd = args.cwd.resolve()
    total_findings = 0

    if args.tracked:
        total_findings += _print_section("Latest Tracked Tree", scan_tracked(cwd, extra_patterns=extra_patterns), "tracked")
    if args.staged:
        total_findings += _print_section("Staged Files", scan_staged(cwd, extra_patterns=extra_patterns), "staged")
    if args.diff_range:
        total_findings += _print_section(
            f"Net Diff Range ({args.diff_range})",
            scan_diff_range(cwd, args.diff_range, extra_patterns=extra_patterns),
            "diff",
        )
    if args.commit_range or args.history:
        rev_specs: List[str] = []
        if args.commit_range:
            rev_specs.append(args.commit_range)
        if args.history:
            rev_specs.append("HEAD")
            check_origin = subprocess.run(
                ["git", "rev-parse", "--verify", "origin/main"],
                cwd=str(cwd),
                capture_output=True,
                check=False,
            )
            if check_origin.returncode == 0:
                rev_specs.append("origin/main")
        commit_reports = scan_commits_detailed(cwd, rev_specs, extra_patterns=extra_patterns)
        print("== Commit History (per-commit) ==")
        if not commit_reports:
            print("commits: 0 scanned")
        for short, c_findings in commit_reports:
            for item in c_findings:
                print(item)
            print(f"commit {short}: {len(c_findings)} finding(s)")
            total_findings += len(c_findings)
    if args.archives:
        try:
            archive_reports = scan_archives(args.archives, extra_patterns=extra_patterns)
        except ValueError as exc:
            print(f"LEAK SCAN CONFIG ERROR: {exc}", file=sys.stderr)
            return 2
        print("== Build Archives ==")
        for archive_name, a_findings in archive_reports:
            for item in a_findings:
                print(item)
            print(f"archive {archive_name}: {len(a_findings)} finding(s)")
            total_findings += len(a_findings)
    if args.path:
        target = args.path.resolve()
        if target.is_dir():
            p_findings = scan_files(
                sorted(p for p in target.rglob("*") if p.is_file()), target, extra_patterns=extra_patterns
            )
        else:
            p_findings = scan_files([target], target.parent, extra_patterns=extra_patterns)
        total_findings += _print_section("Path Scan", p_findings, "path")

    if total_findings:
        print(f"LEAK SCAN FAILED: {total_findings} finding(s)")
        return 1

    print("LEAK SCAN OK: 0 findings")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
