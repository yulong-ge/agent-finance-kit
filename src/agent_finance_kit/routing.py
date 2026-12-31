"""Intraday vs async delivery routing and video authorization/completeness policy."""

from __future__ import annotations

from datetime import datetime, time, timedelta
from typing import Any, List, Mapping, Optional, Sequence

from .errors import DeliveryError, VideoPolicyError
from .evidence import TZ_SHANGHAI, parse_aware_datetime
from .models import FeedEvent, RouteDecision, VideoAsset, VideoClassification

CLOSE_TIME = time(15, 0, 0)
ASYNC_ONLY_KINDS = frozenset({"daily_review", "post_market_video", "teaching_video"})
VALID_EVENT_KINDS = frozenset({"dynamic"}) | ASYNC_ONLY_KINDS


def _extract_verified_window(receipt: Mapping[str, Any]) -> Optional[tuple[datetime, datetime, str]]:
    if not isinstance(receipt, Mapping):
        return None
    if receipt.get("verified") is not True:
        return None
    raw_date = receipt.get("date")
    raw_delivered = receipt.get("delivered_at")
    raw_sha = receipt.get("report_sha256")
    if not isinstance(raw_date, str) or not isinstance(raw_delivered, str):
        return None
    if not isinstance(raw_sha, str) or len(raw_sha) != 64:
        return None
    try:
        delivered = parse_aware_datetime(raw_delivered, "receipt.delivered_at").astimezone(TZ_SHANGHAI)
    except Exception:
        return None
    close = datetime.combine(delivered.date(), CLOSE_TIME, TZ_SHANGHAI)
    if delivered >= close:
        close += timedelta(days=1)
    return delivered, close, raw_date


def route_event(
    event: FeedEvent,
    verified_receipts: Sequence[Mapping[str, Any]],
    *,
    strict_receipts: bool = False,
) -> RouteDecision:
    """Route events strictly by original post publication time (never fetched_at)."""
    if event.kind not in VALID_EVENT_KINDS:
        raise DeliveryError(f"未知事件类型: {event.kind!r}")
    if event.published_at.tzinfo is None or event.published_at.utcoffset() is None:
        raise DeliveryError(f"事件 {event.event_key} 缺少带时区的原始发布时间 published_at")

    post_cst = event.published_at.astimezone(TZ_SHANGHAI)
    post_label = post_cst.isoformat(timespec="seconds")

    if event.kind in ASYNC_ONLY_KINDS:
        return RouteDecision(
            event_key=event.event_key,
            kind=event.kind,
            channel="async_reader",
            reason="post_market_or_review_async_only",
            published_at_cst=post_label,
        )

    windows: List[tuple[datetime, datetime, str]] = []
    for receipt in verified_receipts:
        win = _extract_verified_window(receipt)
        if win is not None:
            windows.append(win)

    if not windows:
        if strict_receipts:
            raise DeliveryError(f"事件 {event.event_key} 缺少已验真的前次复盘交付回执")
        # Uncertain delivery evidence must protect the realtime intraday channel rather than silence it.
        return RouteDecision(
            event_key=event.event_key,
            kind=event.kind,
            channel="realtime",
            reason="missing_receipt_protect_realtime",
            published_at_cst=post_label,
        )

    for start, close, receipt_date in sorted(windows, key=lambda x: x[0], reverse=True):
        if start <= post_cst < close:
            return RouteDecision(
                event_key=event.event_key,
                kind=event.kind,
                channel="realtime",
                reason="in_intraday_window",
                published_at_cst=post_label,
                matched_receipt_date=receipt_date,
            )

    return RouteDecision(
        event_key=event.event_key,
        kind=event.kind,
        channel="async_reader",
        reason="outside_intraday_window",
        published_at_cst=post_label,
    )


def classify_video_asset(asset: VideoAsset) -> VideoClassification:
    """Validate authorization and classify completeness of video inputs."""
    if not asset.authorized or not asset.authorization_basis.strip():
        raise VideoPolicyError(f"视频资产 {asset.asset_id} 未获授权或缺少授权依据，拒绝处理")

    if asset.declared_duration_sec <= 0:
        raise VideoPolicyError(f"视频资产 {asset.asset_id} 声明时长必须大于 0")
    if asset.media_duration_sec < 0 or asset.media_duration_sec > asset.declared_duration_sec * 1.1:
        raise VideoPolicyError(f"视频资产 {asset.asset_id} 媒体时长异常: {asset.media_duration_sec}")
    if not 0.0 <= asset.subtitle_coverage_ratio <= 1.0:
        raise VideoPolicyError(
            f"视频资产 {asset.asset_id} 字幕覆盖率超出 [0, 1]: {asset.subtitle_coverage_ratio}"
        )

    media_ratio = asset.media_duration_sec / asset.declared_duration_sec

    if asset.declared_mode == "full":
        if media_ratio < 0.95:
            raise VideoPolicyError(
                f"视频资产 {asset.asset_id} 声明为 full，但媒体覆盖仅 {media_ratio * 100:.1f}%；"
                "疑似试看流截断，禁止按完整视频处理"
            )
        return VideoClassification(
            asset_id=asset.asset_id,
            mode="full",
            is_complete=True,
            media_coverage_ratio=round(media_ratio, 4),
            subtitle_coverage_ratio=round(asset.subtitle_coverage_ratio, 4),
            incomplete_notice=None,
        )

    if asset.declared_mode == "full_subtitle":
        if asset.subtitle_coverage_ratio < 0.95:
            raise VideoPolicyError(
                f"视频资产 {asset.asset_id} 声明为 full_subtitle，但字幕覆盖率仅 "
                f"{asset.subtitle_coverage_ratio * 100:.1f}%"
            )
        return VideoClassification(
            asset_id=asset.asset_id,
            mode="full_subtitle",
            is_complete=False,
            media_coverage_ratio=round(media_ratio, 4),
            subtitle_coverage_ratio=round(asset.subtitle_coverage_ratio, 4),
            incomplete_notice=(
                f"不完整提示：当前为全字幕驱动处理（字幕覆盖 {asset.subtitle_coverage_ratio * 100:.1f}%），"
                f"媒体流仅覆盖 {media_ratio * 100:.1f}%，未包含完整原画画面。"
            ),
        )

    if asset.declared_mode == "authorized_preview":
        if not asset.preview_authorized:
            raise VideoPolicyError(f"视频资产 {asset.asset_id} 未明确授权处理试看片段")
        if asset.media_duration_sec <= 0:
            raise VideoPolicyError(f"视频资产 {asset.asset_id} 试看媒体时长必须大于 0")
        return VideoClassification(
            asset_id=asset.asset_id,
            mode="authorized_preview",
            is_complete=False,
            media_coverage_ratio=round(media_ratio, 4),
            subtitle_coverage_ratio=round(asset.subtitle_coverage_ratio, 4),
            incomplete_notice=(
                f"不完整提示：当前仅包含明确获准的试看片段（媒体覆盖 {media_ratio * 100:.1f}%），"
                "不得将局部内容推断为全片结论。"
            ),
        )

    raise VideoPolicyError(f"视频资产 {asset.asset_id} 声明模式无效: {asset.declared_mode!r}")
