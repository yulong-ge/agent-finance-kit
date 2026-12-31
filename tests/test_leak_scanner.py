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


def test_leak_scanner_detects_sensitive_patterns_without_echoing_secret(tmp_path: Path, capsys) -> None:
    scanner = _load_scanner()
    secret_val = "sk-" + "Z" * 24
    host_path = "/" + "home" + "/alice/private/file.txt"
    priv_ip = "192." + "168.10.20"
    chat_id = "oc_" + "a1b2c3d4e5f60718"

    sample = tmp_path / "bad.txt"
    sample.write_text(
        f"key={secret_val}\npath={host_path}\nip={priv_ip}\nchat={chat_id}\n",
        encoding="utf-8",
    )
    (tmp_path / ".env").write_text("DUMMY=1\n", encoding="utf-8")

    code = scanner.main(["--path", str(tmp_path)])
    captured = capsys.readouterr().out
    assert code == 1
    assert "secret_openai_key" in captured
    assert "host_home_path" in captured
    assert "private_ip" in captured
    assert "feishu_chat_or_app_id" in captured
    assert "forbidden_filename" in captured
    # Must never echo raw secret values.
    assert secret_val not in captured
    assert chat_id not in captured


def test_repo_tracked_files_have_zero_leaks() -> None:
    scanner = _load_scanner()
    assert scanner.scan_tracked(REPO_ROOT) == []
