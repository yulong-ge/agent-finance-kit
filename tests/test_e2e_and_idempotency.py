from __future__ import annotations

import json
import socket
from pathlib import Path

from agent_finance_kit.cli import main


def test_offline_demo_e2e_no_network_and_idempotency(tmp_path: Path, monkeypatch) -> None:
    def _block_network(*_args, **_kwargs):
        raise AssertionError("Offline demo must never open network sockets")

    monkeypatch.setattr(socket, "socket", _block_network)

    out_dir = tmp_path / "demo_run"
    assert main(["demo", "--output-dir", str(out_dir)]) == 0
    summary1 = json.loads((out_dir / "demo_summary.json").read_text(encoding="utf-8"))
    assert summary1["mode"] == "offline_synthetic_demo"
    assert summary1["governance_executed"] is False
    assert summary1["report_status"] == "delivered"
    assert summary1["report_reused_existing"] is False
    assert summary1["excluded_st_count"] >= 2
    assert Path(summary1["report_path"]).is_file()
    assert Path(summary1["receipt_path"]).is_file()

    route_map = {item["event_key"]: item["channel"] for item in summary1["routing"]}
    assert route_map["dynamic:demo-intraday-001"] == "realtime"
    assert route_map["dynamic:demo-postclose-002"] == "async_reader"
    assert route_map["video:demo-postclose-003"] == "async_reader"
    assert route_map["teaching:demo-course-004"] == "async_reader"

    video_map = {item["asset_id"]: item for item in summary1["videos"]}
    assert video_map["DEMO-VID-FULL"]["is_complete"] is True
    assert video_map["DEMO-VID-SUB"]["is_complete"] is False
    assert video_map["DEMO-VID-PREVIEW"]["is_complete"] is False

    # Re-run on same output dir: existing report reused & delivery deduplicated.
    report_bytes_before = Path(summary1["report_path"]).read_bytes()
    assert main(["demo", "--output-dir", str(out_dir)]) == 0
    summary2 = json.loads((out_dir / "demo_summary.json").read_text(encoding="utf-8"))
    assert summary2["report_reused_existing"] is True
    assert Path(summary2["report_path"]).read_bytes() == report_bytes_before
    assert all(item["status"] == "unchanged" for item in summary2["delivery"])
