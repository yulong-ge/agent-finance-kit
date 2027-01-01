from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
from pathlib import Path
from unittest.mock import Mock

import pytest

from agent_finance_kit import cli, guard, symbols
from agent_finance_kit.errors import AuthorizationError, BackendError, GuardError, ValidationError


def test_symbols_normalization_and_cross_market_mapping() -> None:
    assert symbols.normalize_symbol("600519.sh") == "600519.SH"
    assert symbols.normalize_symbol("000001") == "000001.SZ"
    assert symbols.normalize_symbol("920001") == "920001.BJ"
    assert symbols.normalize_symbol("688001") == "688001.SH"
    assert symbols.normalize_symbol("510300") == "510300.SH"
    assert symbols.normalize_symbol("1$600519") == "600519.SH"
    assert symbols.normalize_symbol("0$920001") == "920001.BJ"
    assert symbols.normalize_symbol("00700.HK") == "00700.HK"
    assert symbols.normalize_symbol("700.hk") == "00700.HK"
    assert symbols.normalize_symbol("aapl.us") == "AAPL.US"
    assert symbols.normalize_symbol("BK1003") == "BK1003"

    assert symbols.to_em_code("600519.SH") == "1$600519"
    assert symbols.to_em_code("300750.CYB") == "0$300750"
    assert symbols.to_em_code("688001.KC") == "1$688001"
    assert symbols.to_em_code("510300.SHETF") == "1$510300"
    assert symbols.to_em_code("159915.SZETF") == "0$159915"
    assert symbols.to_em_code("920001.BJ") == "0$920001"
    assert symbols.to_em_code("00700.HK") == "116$00700"
    assert symbols.to_em_code("AAPL.US") == "105$AAPL"
    assert symbols.to_em_code("BK1003") == "90$BK1003"

    assert symbols.to_ths_symbol("1$600519") == "600519.SH"
    assert symbols.to_ths_symbol("300750.CYB") == "300750.CYB"
    with pytest.raises(ValidationError, match="板块"):
        symbols.to_ths_symbol("BK1003")

    assert symbols.validate_stock_code("600519.sh") == "600519.SH"
    with pytest.raises(ValidationError):
        symbols.validate_stock_code("AAPL.US")

    # NFKC full-width / spaced ST variants.
    assert symbols.is_st_name("ST样例") is True
    assert symbols.is_st_name("*ST样例") is True
    assert symbols.is_st_name("＊ＳＴ 样例") is True
    assert symbols.is_st_name("ＳＳＴ样例") is True
    assert symbols.is_st_name("PT样例") is True
    assert symbols.is_st_name("贵州茅台") is False
    assert symbols.is_st_name("") is False


def test_guard_missing_names_boundary_and_custom_protected_groups() -> None:
    assert guard.DEFAULT_PROTECTED_GROUPS == ()

    ops_no_names = [{"type": "add_only", "group": "观察池", "stocks": ["600519.SH"]}]
    with pytest.raises(ValidationError, match="缺少名称映射"):
        guard.validate_ops(ops_no_names, mode="append")

    warnings = guard.validate_ops(ops_no_names, mode="append", allow_missing_names=True)
    assert len(warnings) == 1 and "600519.SH" in warnings[0]

    ops_with_st = [
        {"type": "add_only", "group": "观察池", "stocks": ["600001.SH"], "names": {"600001.SH": "＊ＳＴ示例"}}
    ]
    with pytest.raises(ValidationError, match="ST"):
        guard.validate_ops(ops_with_st, mode="append", allow_missing_names=True)

    ops_rename_magic = [
        {"type": "rename", "old": "__deleted__", "new": "新组", "new_stocks": ["600519.SH"], "names": {"600519.SH": "贵州茅台"}}
    ]
    with pytest.raises(ValidationError, match="create"):
        guard.validate_ops(ops_rename_magic, mode="replace")


def test_guard_live_snapshot_diff_add_before_delete_and_backup(tmp_path: Path) -> None:
    state_path = tmp_path / "portfolio.json"
    state_path.write_text(
        json.dumps(
            {
                "groups": {
                    "研究组": ["000858.SZ", "600036.SH", "300750.SZ"],
                    "保护组": ["510300.SH"],
                }
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    backend = guard.LocalFilePortfolioBackend(state_path)
    events: list[tuple[str, str, str]] = []

    class _SpyBackend:
        def snapshot(self):
            return backend.snapshot()

        def add_stock(self, group: str, symbol: str) -> None:
            events.append(("add", group, symbol))
            backend.add_stock(group, symbol)

        def remove_stock(self, group: str, symbol: str) -> None:
            events.append(("del", group, symbol))
            backend.remove_stock(group, symbol)

        def create_group(self, group: str) -> None:
            events.append(("create", group, ""))
            backend.create_group(group)

        def delete_group(self, group: str) -> None:
            events.append(("drop", group, ""))
            backend.delete_group(group)

    # Notice: NO static "old" list is needed; guard removes 000858 & 600036 using live snapshot diff.
    ops = [
        {
            "type": "replace_same",
            "group": "研究组",
            "new": ["300750.SZ", "688001.SH"],
            "names": {"300750.SZ": "宁德时代", "688001.SH": "华兴源创"},
        },
        {
            "type": "create",
            "group": "新专题",
            "stocks": ["600519.SH"],
            "names": {"600519.SH": "贵州茅台"},
        },
    ]

    with pytest.raises(AuthorizationError):
        guard.execute_ops(
            _SpyBackend(),
            ops,
            mode="replace",
            protected_groups=("保护组",),
            backup_dir=tmp_path / "backups",
            confirm_write=False,
            sleep_sec=0.0,
        )

    res = guard.execute_ops(
        _SpyBackend(),
        ops,
        mode="replace",
        protected_groups=("保护组",),
        backup_dir=tmp_path / "backups",
        confirm_write=True,
        sleep_sec=0.0,
    )
    assert res["execute"] is True
    backup_path = Path(res["backup_path"])
    assert backup_path.is_file()
    if os.name == "posix":
        assert stat.S_IMODE(backup_path.stat().st_mode) == 0o600
    assert json.loads(backup_path.read_text(encoding="utf-8")) == {
        "保护组": ["510300.SH"],
        "研究组": ["000858.SZ", "300750.SZ", "600036.SH"],
    }

    # Verify add-before-delete order for replace_same.
    replace_events = [e for e in events if e[1] == "研究组"]
    assert replace_events[0] == ("add", "研究组", "688001.SH")
    assert {e for e in replace_events[1:]} == {
        ("del", "研究组", "000858.SZ"),
        ("del", "研究组", "600036.SH"),
    }

    assert backend.snapshot() == {
        "保护组": ["510300.SH"],
        "新专题": ["600519.SH"],
        "研究组": ["300750.SZ", "688001.SH"],
    }


def test_guard_detects_unexpected_mutation_on_untouched_group(tmp_path: Path) -> None:
    class _CorruptingBackend:
        def __init__(self) -> None:
            self.data = {"目标组": ["600519.SH"], "无关组": ["510300.SH"]}

        def snapshot(self):
            return {k: list(v) for k, v in self.data.items()}

        def add_stock(self, group: str, symbol: str) -> None:
            self.data[group].append(symbol)
            self.data["无关组"].append("000001.SZ")

        def remove_stock(self, group: str, symbol: str) -> None:
            pass

        def create_group(self, group: str) -> None:
            pass

        def delete_group(self, group: str) -> None:
            pass

    ops = [{"type": "add_only", "group": "目标组", "stocks": ["000001.SZ"], "names": {"000001.SZ": "平安银行"}}]
    with pytest.raises(GuardError, match="非目标分组"):
        guard.execute_ops(
            _CorruptingBackend(),
            ops,
            mode="append",
            backup_dir=tmp_path / "bk",
            confirm_write=True,
            sleep_sec=0.0,
        )


def test_ths_subprocess_backend_invokes_cli_without_inprocess_import(tmp_path: Path, monkeypatch) -> None:
    ths_dir = tmp_path / "ths-favorite"
    ths_dir.mkdir()
    (ths_dir / "main.py").write_text("# stub\n", encoding="utf-8")

    calls: list[list[str]] = []

    def _fake_run(cmd, cwd, env, capture_output, text, timeout, check):
        calls.append(list(cmd))
        assert Path(cwd) == ths_dir.resolve()
        assert check is False
        if "list" in cmd:
            return subprocess.CompletedProcess(
                cmd,
                0,
                stdout=json.dumps({"groups": {"观察池": {"group_id": "g1", "items": ["600519.SH"]}}}),
                stderr="",
            )
        return subprocess.CompletedProcess(cmd, 0, stdout="ok\n", stderr="")

    monkeypatch.setattr(guard.subprocess, "run", _fake_run)
    backend = guard.ThsCliSubprocessBackend(
        ths_dir,
        python_executable=sys.executable,
        credentials_file=tmp_path / "creds.json",
    )
    snap = backend.snapshot()
    assert snap == {"观察池": ["600519.SH"]}
    backend.add_stock("观察池", "000001.SZ")
    backend.remove_stock("观察池", "600519.SH")
    backend.create_group("新组")
    backend.delete_group("新组")

    assert any("--json" in c for c in calls)
    assert any("--credentials-file" in c for c in calls)
    assert any(["stock", "add", "观察池", "000001.SZ"] == c[-4:] for c in calls)
    assert any(["stock", "del", "观察池", "600519.SH"] == c[-4:] for c in calls)
    assert any(["group", "add", "新组"] == c[-3:] for c in calls)
    assert any(["group", "del", "新组"] == c[-3:] for c in calls)

    # Non-zero exit raises BackendError with redacted details.
    monkeypatch.setattr(
        guard.subprocess,
        "run",
        Mock(return_value=subprocess.CompletedProcess(["x"], 3, stdout="", stderr="token=secret_value_123456")),
    )
    with pytest.raises(BackendError, match="redacted"):
        backend.snapshot()

    assert "service" not in sys.modules
    assert "auth" not in sys.modules


def test_cli_symbol_check_and_sync_preview(tmp_path: Path, capsys) -> None:
    assert cli.main(["symbol-check", "600519.SH", "300750.CYB", "00700.HK", "--json"]) == 0
    rows = json.loads(capsys.readouterr().out)
    assert rows[0]["em"] == "1$600519"
    assert rows[1]["em"] == "0$300750"
    assert rows[2]["em"] == "116$00700"

    repo_root = Path(__file__).resolve().parents[1]
    assert (
        cli.main(
            [
                "sync-preview",
                "--ops",
                str(repo_root / "examples" / "ops_pending.example.json"),
                "--state",
                str(repo_root / "examples" / "portfolio_state.example.json"),
                "--mode",
                "replace",
                "--protected-groups",
                "长期持有",
                "--json",
            ]
        )
        == 0
    )
    report = json.loads(capsys.readouterr().out)
    assert report["execute"] is False
    assert report["operations"] == 3
    assert report["warnings"] == []
