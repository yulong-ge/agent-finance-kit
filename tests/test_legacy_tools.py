from __future__ import annotations

import importlib.util
import io
import json
import sys
import types
from pathlib import Path
from unittest.mock import Mock

import pytest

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


def test_em_favorite_codes_config_and_fail_fast(tmp_path: Path, monkeypatch) -> None:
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

    # Empty cookie cache must not crash with ValueError: max() arg is empty.
    empty_cache = tmp_path / "empty_cache.json"
    empty_cache.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(em, "CONFIG_PATH", str(tmp_path / "missing.json"))
    monkeypatch.setattr(em, "COOKIE_CACHE_PATH", str(empty_cache))
    assert em.load_config() == {}

    # --dry-run must work offline without cookie.
    assert em.main(["stockadd", "-g", "测试组", "600519.SH", "--dry-run"]) == 0

    # PortfolioManager must fail fast on non-200 or state != 0.
    bad_http = Mock(status_code=500, text="server error")
    monkeypatch.setattr(em.requests, "get", Mock(return_value=bad_http))
    pm = em.PortfolioManager(cookie="dummy=1")
    with pytest.raises(em.EastMoneyError, match="HTTP 500"):
        pm.get_groups()

    bad_state = Mock(status_code=200, text='jQuery({"state": 1, "message": "denied"})')
    monkeypatch.setattr(em.requests, "get", Mock(return_value=bad_state))
    with pytest.raises(em.EastMoneyError, match="denied"):
        pm.get_groups()


def test_iwencai_chat_cookie_validation_and_utf8_stream(tmp_path: Path, monkeypatch) -> None:
    wc = _load_module("iwencai_chat_mod", "iwencai-chat/iwencai_chat.py")

    assert wc.extract_user_id("a=1;userid=12345;b=2") == "12345"
    assert wc.extract_user_id("a=1; userid=67890") == "67890"

    placeholder = tmp_path / "wencai_cookie.json"
    placeholder.write_text(json.dumps({"cookie": "从浏览器复制的问财 Cookie"}), encoding="utf-8")
    with pytest.raises(ValueError, match="占位"):
        wc.load_cookie(str(placeholder))

    # Split a 3-byte Chinese UTF-8 character across chunk reads to verify incremental decoding.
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


def test_long_image_smart_chunk_ranges_and_batch_sync_guards(tmp_path: Path) -> None:
    sc = _load_module("smart_chunk_mod", "skills/long-image-portfolio-sync/scripts/smart_chunk.py")
    ranges = sc.compute_content_ranges([(0, 19), (100, 119)], total_height=200, max_content_h=50)
    # Must stop exactly at next band start (100), not 99, and produce no zero-height slices.
    assert ranges[0]["content_range"][0] == 20
    assert ranges[1]["content_range"][1] == 100
    assert ranges[-1]["content_range"][1] == 200
    with pytest.raises(ValueError, match="黄色标题条"):
        sc.compute_content_ranges([], total_height=200)

    bs = _load_module("batch_sync_mod", "skills/long-image-portfolio-sync/scripts/batch_sync.py")
    ops_file = tmp_path / "ops.json"
    ops_file.write_text(json.dumps([{"type": "add_only", "group": "算力", "stocks": ["609001.SH"]}]), encoding="utf-8")
    assert bs.main(["--ops", str(ops_file), "--mode", "append"]) == 0
    # Execute without confirm-write fails fast.
    assert bs.main(["--ops", str(ops_file), "--execute", "--backup-dir", str(tmp_path / "bk")]) == 1

    with pytest.raises(PermissionError, match="手管保护"):
        bs.validate_ops(
            [{"type": "add_only", "group": "波段", "stocks": ["609001.SH"]}],
            mode="append",
            protected_groups={"波段", "识别度抱团"},
        )
    with pytest.raises(ValueError, match="ST"):
        bs.validate_ops(
            [{"type": "add_only", "group": "算力", "stocks": ["009008.SZ"], "names": {"009008.SZ": "＊ＳＴ样例"}}],
            mode="append",
            protected_groups={"波段"},
        )
    with pytest.raises(ValueError, match="append"):
        bs.validate_ops(
            [{"type": "replace_same", "group": "算力", "old": ["609007.SH"], "new": ["609001.SH"]}],
            mode="append",
            protected_groups={"波段"},
        )

    class _FakePM:
        def __init__(self) -> None:
            self.groups = {"算力": {"609007"}, "波段": {"920901"}}
            self._api = self

        def query_groups(self):
            return {
                "group_list": [
                    {"name": g, "content": "|".join(sorted(c)) + ",17"}
                    for g, c in self.groups.items()
                ]
            }

        def add_item_to_group(self, g: str, code: str) -> None:
            self.groups.setdefault(g, set()).add(code[:6])

        def delete_item_from_group(self, g: str, code: str) -> None:
            self.groups[g].discard(code[:6])

    fake = _FakePM()
    res = bs.execute_ops(
        fake,
        [{"type": "replace_same", "group": "算力", "old": ["609007.SH"], "new": ["609001.SH"]}],
        mode="replace",
        protected_groups={"波段"},
        backup_dir=tmp_path / "bk_exec",
        sleep_sec=0.0,
    )
    assert res["execute"] is True and Path(res["backup_path"]).is_file()
    assert fake.groups["算力"] == {"609001"}
    assert fake.groups["波段"] == {"920901"}
