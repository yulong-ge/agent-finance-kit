from __future__ import annotations

import importlib.util
import json
import sys
import types
from pathlib import Path
from unittest.mock import Mock

import pytest

from agent_finance_kit.errors import AuthorizationError, GuardError, ValidationError
from agent_finance_kit.guard import LocalFilePortfolioBackend

REPO_ROOT = Path(__file__).resolve().parents[1]


def _load_module(name: str, rel_path: str, stub_requests: bool = False):
    added_stub = False
    if stub_requests and "requests" not in sys.modules:
        req_mod = types.ModuleType("requests")

        class _ReqExc(Exception):
            pass

        req_mod.RequestException = _ReqExc
        req_mod.get = Mock(side_effect=AssertionError("Unexpected HTTP call"))
        sys.modules["requests"] = req_mod
        added_stub = True
    try:
        spec = importlib.util.spec_from_file_location(name, REPO_ROOT / rel_path)
        assert spec and spec.loader
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod
    finally:
        if added_stub:
            sys.modules.pop("requests", None)


def test_em_favorite_codes_dry_run_and_strict_errors(tmp_path: Path, monkeypatch) -> None:
    em = _load_module("em_favorite_main", "em-favorite/main.py", stub_requests=True)

    assert em.to_em_code("600519.SH") == "1$600519"
    assert em.to_em_code("000001.sz") == "0$000001"
    assert em.to_em_code("920001.BJ") == "0$920001"
    assert em.to_em_code("sh688001") == "1$688001"
    assert em.to_em_code("900901") == "1$900901"
    assert em.to_em_code("00700.HK") == "116$00700"
    assert em.to_em_code("BK1003") == "90$BK1003"
    with pytest.raises(ValueError):
        em.to_em_code("   ")

    # Dead cookie cache fallback is removed: missing config.json yields empty dict.
    monkeypatch.setattr(em, "CONFIG_PATH", str(tmp_path / "missing.json"))
    assert em.load_config() == {}

    # --dry-run works offline without cookie.
    assert em.main(["stockadd", "-g", "观察池", "600519.SH", "--dry-run"]) == 0
    assert em.main(["stocktop", "-g", "观察池", "600519.SH", "--dry-run"]) == 0

    # Non-JSON JSONP fails fast without undeclared demjson3 fallback.
    bad_jsonp = Mock(status_code=200, text="jQuery({not valid json})")
    monkeypatch.setattr(em.requests, "get", Mock(return_value=bad_jsonp))
    pm = em.PortfolioManager(cookie="dummy=1")
    with pytest.raises(em.EastMoneyError, match="非有效 JSON/JSONP"):
        pm.get_groups()

    # HTTP non-200 raises EastMoneyError.
    bad_http = Mock(status_code=500, text="server error")
    monkeypatch.setattr(em.requests, "get", Mock(return_value=bad_http))
    with pytest.raises(em.EastMoneyError, match="HTTP 500"):
        pm.get_groups()

    # Write methods raise EastMoneyError on business error (state != 0) instead of returning False.
    def _mock_route(url, **_kw):
        if url.endswith("/ggdefstkindexinfos"):
            return Mock(status_code=200, text='jQuery({"state": 0, "data": {"ginfolist": [{"gname": "观察池", "gid": "1"}]}})')
        return Mock(status_code=200, text='jQuery({"state": 1, "message": "denied"})')

    monkeypatch.setattr(em.requests, "get", _mock_route)
    with pytest.raises(em.EastMoneyError, match="denied"):
        pm.add_stock("观察池", "600519.SH")
    with pytest.raises(em.EastMoneyError, match="denied"):
        pm.del_stock("观察池", "600519.SH")
    with pytest.raises(em.EastMoneyError, match="denied"):
        pm.create_group("新组")
    with pytest.raises(em.EastMoneyError, match="denied"):
        pm.del_group("观察池")
    with pytest.raises(em.EastMoneyError, match="denied"):
        pm.rename_group("观察池", "新名")


def test_iwencai_chat_cookie_validation_and_utf8_stream(tmp_path: Path, monkeypatch) -> None:
    wc = _load_module("iwencai_chat_mod", "iwencai-chat/iwencai_chat.py")

    assert wc.extract_user_id("a=1;userid=12345;b=2") == "12345"
    assert wc.extract_user_id("a=1; userid=67890") == "67890"

    placeholder = tmp_path / "wencai_cookie.json"
    placeholder.write_text(json.dumps({"cookie": "从浏览器复制的问财 Cookie"}), encoding="utf-8")
    with pytest.raises(ValueError, match="占位"):
        wc.load_cookie(str(placeholder))

    sse = 'data: {"answer_path":"other/openAnswer","section":{"text_answer":"涨停"}}\n\n'.encode("utf-8")
    cut = sse.index("涨".encode("utf-8")) + 1
    chunks = [sse[:cut], sse[cut:], b""]

    class _FakeResp:
        def __init__(self, data_chunks):
            self._it = iter(data_chunks)

        def read(self, _n=4096):
            return next(self._it, b"")

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

    monkeypatch.setattr(wc.urllib.request, "urlopen", lambda *_a, **_kw: _FakeResp(chunks))
    res = wc.chat("test", "userid=1; session=x", deep_research=False)
    assert res["text"] == "涨停"
    assert "error" not in res

    class _BrokenResp(_FakeResp):
        def read(self, _n=4096):
            raise OSError("connection reset")

    monkeypatch.setattr(wc.urllib.request, "urlopen", lambda *_a, **_kw: _BrokenResp([]))
    err_res = wc.chat("test", "userid=1; session=x", deep_research=False)
    assert "流式读取中断" in err_res["error"]


def test_smart_chunk_and_batch_sync_subprocess_isolation(tmp_path: Path) -> None:
    sc = _load_module("smart_chunk_mod", "skills/long-image-portfolio-sync/scripts/smart_chunk.py")
    ranges = sc.compute_content_ranges([(0, 19), (100, 119)], total_height=200, max_content_h=50)
    assert ranges[0]["content_range"][0] == 20
    assert ranges[1]["content_range"][1] == 100
    assert ranges[-1]["content_range"][1] == 200
    with pytest.raises(ValueError, match="黄色标题条"):
        sc.compute_content_ranges([], total_height=200)

    bs_path = REPO_ROOT / "skills" / "long-image-portfolio-sync" / "scripts" / "batch_sync.py"
    bs_source = bs_path.read_text(encoding="utf-8")
    # Static check: batch_sync.py must never import ths-favorite modules in-process.
    for forbidden in ("from auth import", "from service import", "from storage import", "from api import"):
        assert forbidden not in bs_source

    bs = _load_module("batch_sync_mod", "skills/long-image-portfolio-sync/scripts/batch_sync.py")
    assert bs.DEFAULT_PROTECTED_GROUPS == ()

    ops_file = tmp_path / "ops.json"
    ops_file.write_text(
        json.dumps(
            [
                {
                    "type": "add_only",
                    "group": "观察池",
                    "stocks": ["600519.SH"],
                    "names": {"600519.SH": "贵州茅台"},
                }
            ]
        ),
        encoding="utf-8",
    )
    assert bs.main(["--ops", str(ops_file), "--mode", "append"]) == 0
    assert bs.main(["--ops", str(ops_file), "--execute", "--backup-dir", str(tmp_path / "bk")]) == 1

    with pytest.raises(AuthorizationError, match="保护分组"):
        bs.validate_ops(
            [{"type": "add_only", "group": "长线组", "stocks": ["600519.SH"], "names": {"600519.SH": "贵州茅台"}}],
            mode="append",
            protected_groups=("长线组",),
        )
    with pytest.raises(ValidationError, match="ST"):
        bs.validate_ops(
            [{"type": "add_only", "group": "观察池", "stocks": ["000002.SZ"], "names": {"000002.SZ": "＊ＳＴ样例"}}],
            mode="append",
        )
    with pytest.raises(GuardError, match="append"):
        bs.validate_ops(
            [{"type": "replace_same", "group": "观察池", "new": ["600519.SH"], "names": {"600519.SH": "贵州茅台"}}],
            mode="append",
        )

    state_file = tmp_path / "state.json"
    state_file.write_text(json.dumps({"groups": {"观察池": ["000858.SZ"], "长期持有": ["510300.SH"]}}), encoding="utf-8")
    replace_ops = tmp_path / "replace_ops.json"
    replace_ops.write_text(
        json.dumps(
            [
                {
                    "type": "replace_same",
                    "group": "观察池",
                    "new": ["600519.SH"],
                    "names": {"600519.SH": "贵州茅台"},
                }
            ]
        ),
        encoding="utf-8",
    )
    assert (
        bs.main(
            [
                "--ops",
                str(replace_ops),
                "--backend",
                "local",
                "--state",
                str(state_file),
                "--mode",
                "replace",
                "--protected-groups",
                "长期持有",
                "--execute",
                "--confirm-write",
                "--backup-dir",
                str(tmp_path / "bk_local"),
            ]
        )
        == 0
    )
    after = LocalFilePortfolioBackend(state_file).snapshot()
    assert after == {"观察池": ["600519.SH"], "长期持有": ["510300.SH"]}

    # Runtime check: importing and running batch_sync never loads ths-favorite modules.
    assert "service" not in sys.modules
    assert "auth" not in sys.modules
