from __future__ import annotations

import importlib.util
import io
import shutil
import subprocess
import tarfile
import zipfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]


def _load_scanner():
    spec = importlib.util.spec_from_file_location("scan_leaks", REPO_ROOT / ".github" / "scripts" / "scan_leaks.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _git(repo: Path, *args: str) -> str:
    return subprocess.check_output(["git", *args], cwd=str(repo), text=True).strip()


def test_leak_scanner_detects_generic_patterns_without_echoing_secret(tmp_path: Path, capsys) -> None:
    scanner = _load_scanner()
    secret_val = "sk-" + "Z" * 24
    host_path = "/" + "home" + "/alice/private/file.txt"
    mnt_path = "/" + "mnt" + "/samplevol/data.txt"
    opt_path = "/" + "opt" + "/sampletool/run.sh"
    dot_dir = "~/." + "sampletool/state.json"
    safe_cfg = "~/." + "config/agent-finance-kit/settings.json"
    priv_ip = "192." + "168.10.20"
    chat_id = "oc_" + "a1b2c3d4e5f60718"

    sample = tmp_path / "bad.txt"
    sample.write_text(
        f"key={secret_val}\n"
        f"path={host_path}\n"
        f"mnt={mnt_path}\n"
        f"opt={opt_path}\n"
        f"dot={dot_dir}\n"
        f"safe={safe_cfg}\n"
        f"ip={priv_ip}\n"
        f"chat={chat_id}\n",
        encoding="utf-8",
    )
    (tmp_path / ".env").write_text("DUMMY=1\n", encoding="utf-8")

    code = scanner.main(["--path", str(tmp_path)])
    captured = capsys.readouterr().out
    assert code == 1
    assert "secret_openai_key" in captured
    assert "host_home_path" in captured
    assert "host_mount_or_opt_path" in captured
    assert "host_tilde_dotdir" in captured
    assert "private_ip" in captured
    assert "cloud_chat_or_app_id" in captured
    assert "forbidden_filename" in captured
    assert captured.count("host_tilde_dotdir") == 1
    assert secret_val not in captured
    assert chat_id not in captured
    assert mnt_path not in captured
    assert opt_path not in captured


def test_leak_scanner_runtime_extra_patterns(tmp_path: Path, monkeypatch, capsys) -> None:
    scanner = _load_scanner()
    cli_marker = "SYNTH_INTERNAL_MARKER_ALPHA"
    env_marker = "SYNTH_ENV_MARKER_BETA"
    file_marker = "SYNTH_FILE_MARKER_GAMMA"

    sample = tmp_path / "sample.txt"
    sample.write_text(f"{cli_marker}\n{env_marker}\n{file_marker}\n", encoding="utf-8")
    patterns_file = tmp_path / "custom.patterns"
    patterns_file.write_text(f"# synthetic comment\n\n{file_marker}\n", encoding="utf-8")
    monkeypatch.setenv("AFK_LEAK_EXTRA_PATTERNS", f"# env comment\n{env_marker}\n")

    code = scanner.main(
        [
            "--path",
            str(sample),
            "--extra-pattern",
            cli_marker,
            "--extra-patterns-file",
            str(patterns_file),
        ]
    )
    captured = capsys.readouterr().out
    assert code == 1
    assert captured.count("extra_pattern_") == 3
    assert cli_marker not in captured
    assert env_marker not in captured
    assert file_marker not in captured

    bad_code = scanner.main(["--path", str(sample), "--extra-pattern", "[unclosed"])
    err_text = capsys.readouterr().err
    assert bad_code == 2
    assert "[unclosed" not in err_text


def test_per_commit_catches_added_then_deleted_while_tracked_is_clean(tmp_path: Path, capsys) -> None:
    scanner = _load_scanner()
    transient_marker = "SYNTH_TRANSIENT_TOKEN_42"
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init")
    _git(repo, "config", "user.name", "Synth Tester")
    _git(repo, "config", "user.email", "synth@users.noreply.github.com")

    (repo / "base.txt").write_text("clean baseline\n", encoding="utf-8")
    _git(repo, "add", "base.txt")
    _git(repo, "commit", "-m", "chore: baseline")
    base_sha = _git(repo, "rev-parse", "HEAD")

    (repo / "notes.txt").write_text(f"temp={transient_marker}\n", encoding="utf-8")
    _git(repo, "add", "notes.txt")
    _git(repo, "commit", "-m", "feat: add temporary note")
    commit_a = _git(repo, "rev-parse", "HEAD")[:7]

    (repo / "notes.txt").write_text("temp=clean\n", encoding="utf-8")
    _git(repo, "add", "notes.txt")
    _git(repo, "commit", "-m", "fix: remove temporary note")
    commit_b = _git(repo, "rev-parse", "HEAD")[:7]

    code = scanner.main(
        [
            "--cwd",
            str(repo),
            "--tracked",
            "--commit-range",
            f"{base_sha}..HEAD",
            "--extra-pattern",
            transient_marker,
        ]
    )
    io_out = capsys.readouterr()
    assert code == 1
    assert "== Latest Tracked Tree ==" in io_out.out
    assert "tracked: 0 finding(s)" in io_out.out
    assert "== Commit History (per-commit) ==" in io_out.out
    assert f"commit:{commit_a}:patch(+):notes.txt:1 [extra_pattern_1]" in io_out.out
    assert f"commit:{commit_b}:patch(-):notes.txt:1 [extra_pattern_1]" in io_out.out
    assert transient_marker not in io_out.out
    assert transient_marker not in io_out.err

    tracked_only = scanner.main(
        ["--cwd", str(repo), "--tracked", "--extra-pattern", transient_marker]
    )
    assert tracked_only == 0


def test_scanner_does_not_skip_itself(tmp_path: Path, capsys) -> None:
    scanner = _load_scanner()
    target = tmp_path / ".github" / "scripts" / "scan_leaks.py"
    target.parent.mkdir(parents=True)
    shutil.copyfile(REPO_ROOT / ".github" / "scripts" / "scan_leaks.py", target)
    synthetic_secret = "sk-" + "Q" * 24
    with target.open("a", encoding="utf-8") as fp:
        fp.write(f"\n# {synthetic_secret}\n")

    code = scanner.main(["--path", str(tmp_path)])
    io_out = capsys.readouterr()
    assert code == 1
    assert ".github/scripts/scan_leaks.py" in io_out.out
    assert "secret_openai_key" in io_out.out
    assert synthetic_secret not in io_out.out
    assert synthetic_secret not in io_out.err


def test_archive_scan_checks_wheel_and_sdist(tmp_path: Path, capsys) -> None:
    scanner = _load_scanner()
    marker = "SYNTH_ARCHIVE_LEAK_77"

    clean_dir = tmp_path / "clean_dist"
    clean_dir.mkdir()
    with zipfile.ZipFile(clean_dir / "demo-0.1.0-py3-none-any.whl", "w") as zf:
        zf.writestr("demo/__init__.py", "VERSION = '0.1.0'\n")
    with tarfile.open(clean_dir / "demo-0.1.0.tar.gz", "w:gz") as tf:
        payload = b"clean sdist content\n"
        info = tarfile.TarInfo("demo-0.1.0/README.md")
        info.size = len(payload)
        tf.addfile(info, io.BytesIO(payload))

    assert scanner.main(["--archive", str(clean_dir), "--extra-pattern", marker]) == 0
    clean_out = capsys.readouterr().out
    assert "== Build Archives ==" in clean_out

    dirty_dir = tmp_path / "dirty_dist"
    dirty_dir.mkdir()
    with zipfile.ZipFile(dirty_dir / "demo-0.1.0-py3-none-any.whl", "w") as zf:
        zf.writestr("demo/leak.py", f"VALUE = '{marker}'\n")
    with tarfile.open(dirty_dir / "demo-0.1.0.tar.gz", "w:gz") as tf:
        env_bytes = b"DUMMY=1\n"
        env_info = tarfile.TarInfo("demo-0.1.0/.env")
        env_info.size = len(env_bytes)
        tf.addfile(env_info, io.BytesIO(env_bytes))
        leak_bytes = f"note={marker}\n".encode("utf-8")
        leak_info = tarfile.TarInfo("demo-0.1.0/notes.txt")
        leak_info.size = len(leak_bytes)
        tf.addfile(leak_info, io.BytesIO(leak_bytes))

    dirty_code = scanner.main(["--archive", str(dirty_dir), "--extra-pattern", marker])
    io_out = capsys.readouterr()
    assert dirty_code == 1
    assert "== Build Archives ==" in io_out.out
    assert "extra_pattern_1" in io_out.out
    assert "forbidden_filename" in io_out.out
    assert marker not in io_out.out
    assert marker not in io_out.err


def test_invalid_archive_dir_fails_fast(tmp_path: Path, capsys) -> None:
    scanner = _load_scanner()
    empty_dir = tmp_path / "empty_dist"
    empty_dir.mkdir()
    code = scanner.main(["--archive", str(empty_dir)])
    err = capsys.readouterr().err
    assert code == 2
    assert "no supported archive files" in err


def test_repo_tracked_files_including_scanner_have_zero_leaks() -> None:
    scanner = _load_scanner()
    assert scanner.scan_tracked(REPO_ROOT) == []
