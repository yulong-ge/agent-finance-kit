from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from agent_finance_kit import (
    DeliveryCoordinator,
    DeliveryError,
    LocalFileChannel,
    VideoPolicyError,
    classify_video_asset,
    route_event,
)
from agent_finance_kit.models import FeedEvent, VideoAsset

TZ = timezone(timedelta(hours=8))
SHA = "a" * 64


def _receipt(delivered_at: str, day: str = "2026-06-11") -> dict:
    return {
        "date": day,
        "delivered_at": delivered_at,
        "report_sha256": SHA,
        "verified": True,
    }


def _event(kind: str, published_at: str, fetched_at: str = "2026-06-12T16:30:00+08:00") -> FeedEvent:
    return FeedEvent(
        event_key=f"{kind}:1",
        kind=kind,
        title="test",
        published_at=datetime.fromisoformat(published_at),
        fetched_at=datetime.fromisoformat(fetched_at),
        source_ref="test",
    )


def test_routing_windows_strictly_follow_original_published_at() -> None:
    # Delivered at 00:52 -> window is [00:52, 15:00) same day.
    r_early = [_receipt("2026-06-12T00:52:00+08:00")]
    assert route_event(_event("dynamic", "2026-06-12T00:55:00+08:00"), r_early).channel == "realtime"
    assert route_event(_event("dynamic", "2026-06-12T14:59:59+08:00"), r_early).channel == "realtime"
    assert route_event(_event("dynamic", "2026-06-12T15:00:00+08:00"), r_early).channel == "async_reader"

    # Delivered at 23:30 day D -> window spans to D+1 15:00.
    r_late = [_receipt("2026-06-11T23:30:00+08:00")]
    assert route_event(_event("dynamic", "2026-06-12T09:25:00+08:00"), r_late).channel == "realtime"
    assert route_event(_event("dynamic", "2026-06-12T15:05:00+08:00"), r_late).channel == "async_reader"

    # Late fetched_at does NOT silence intraday routing.
    late_fetch = _event("dynamic", "2026-06-12T10:30:00+08:00", fetched_at="2026-06-12T20:00:00+08:00")
    assert route_event(late_fetch, r_early).channel == "realtime"

    # Async-only kinds ignore intraday receipts.
    for kind in ("daily_review", "post_market_video", "teaching_video"):
        assert route_event(_event(kind, "2026-06-12T10:30:00+08:00"), r_early).channel == "async_reader"

    # Missing receipt behavior.
    assert route_event(_event("dynamic", "2026-06-12T10:30:00+08:00"), []).channel == "realtime"
    with pytest.raises(DeliveryError):
        route_event(_event("dynamic", "2026-06-12T10:30:00+08:00"), [], strict_receipts=True)


def test_video_authorization_and_completeness_classification() -> None:
    with pytest.raises(VideoPolicyError):
        classify_video_asset(
            VideoAsset("v0", "unauth", False, "", "full", 600, 600, 1.0)
        )

    full = classify_video_asset(
        VideoAsset("v1", "full", True, "public_license", "full", 600, 590, 1.0)
    )
    assert full.is_complete is True and full.incomplete_notice is None

    # Silent preview truncation rejected.
    with pytest.raises(VideoPolicyError, match="截断"):
        classify_video_asset(
            VideoAsset("v2", "trunc", True, "owner", "full", 600, 120, 1.0)
        )

    sub = classify_video_asset(
        VideoAsset("v3", "sub", True, "owner", "full_subtitle", 600, 90, 0.99)
    )
    assert sub.is_complete is False and "全字幕" in (sub.incomplete_notice or "")

    preview = classify_video_asset(
        VideoAsset("v4", "prev", True, "preview_grant", "authorized_preview", 600, 120, 0.2, preview_authorized=True)
    )
    assert preview.is_complete is False and "试看片段" in (preview.incomplete_notice or "")

    with pytest.raises(VideoPolicyError, match="试看"):
        classify_video_asset(
            VideoAsset("v5", "noprev", True, "owner", "authorized_preview", 600, 120, 0.2, preview_authorized=False)
        )


def test_delivery_dedup_and_independent_downstream_retry(tmp_path: Path) -> None:
    archive_file = tmp_path / "archive" / "report.md"
    archive_file.parent.mkdir(parents=True)
    archive_file.write_text("immutable archive content", encoding="utf-8")
    before_archive = archive_file.read_bytes()

    rt = LocalFileChannel(tmp_path / "rt", "realtime")
    asy = LocalFileChannel(tmp_path / "async", "async_reader", fail_once_keys={"finance:2026-06-12"})
    coord = DeliveryCoordinator(tmp_path / "state", rt, asy, max_retries=2)

    # First delivery fails downstream only; archive untouched.
    out1 = coord.deliver("finance:2026-06-12", "async_reader", {"title": "r1"}, archive_ref=str(archive_file))
    assert out1.status == "failed" and out1.attempts == 1
    assert archive_file.read_bytes() == before_archive

    # Independent downstream retry succeeds and archive stays untouched.
    retried = coord.retry_downstream()
    assert len(retried) == 1 and retried[0].status == "verified" and retried[0].attempts == 2
    assert archive_file.read_bytes() == before_archive

    # Duplicate delivery is deduplicated cleanly.
    dup = coord.deliver("finance:2026-06-12", "async_reader", {"title": "r1"}, archive_ref=str(archive_file))
    assert dup.status == "unchanged"

    # Exhausted retry budget raises DeliveryError.
    failing = LocalFileChannel(tmp_path / "fail", "async_reader", fail_keys={"always:fail"})
    coord2 = DeliveryCoordinator(tmp_path / "state2", rt, failing, max_retries=1)
    assert coord2.deliver("always:fail", "async_reader", {"x": 1}).status == "failed"
    with pytest.raises(DeliveryError, match="耗尽"):
        coord2.retry_downstream("always:fail")
