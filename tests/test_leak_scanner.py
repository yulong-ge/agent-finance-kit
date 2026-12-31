from __future__ import annotations

import importlib.util
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]


def _load_scanner():
    spec = importlib.util.spec_from_file_location("scan_leaks", REPO_ROOT / "scripts" / "scan_leaks.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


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
    # Ensure safe ~/.config path is not flagged while ~/.sampletool is flagged once.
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


def test_repo_tracked_files_including_scanner_have_zero_leaks() -> None:
    scanner = _load_scanner()
    assert scanner.scan_tracked(REPO_ROOT) == []
