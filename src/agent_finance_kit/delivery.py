"""Verified archiving, content read-back, deduplicated delivery, and downstream retry."""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from datetime import date, datetime
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Set

from .errors import DeliveryError
from .evidence import TZ_SHANGHAI, parse_aware_datetime
from .models import DeliveryOutcome
from .redaction import redact_secrets
from .review import verify_review_markdown


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _trace(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as fp:
            fp.write(data)
            fp.flush()
            os.fsync(fp.fileno())
        os.replace(tmp_path, path)
    finally:
        tmp_path.unlink(missing_ok=True)


def _atomic_write_json(path: Path, obj: Mapping[str, Any]) -> None:
    data = (json.dumps(obj, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    _atomic_write_bytes(path, data)


def report_status(trade_date: str, archive_root: Path | str) -> Dict[str, Any]:
    """Inspect existing report archive state without mutating disk."""
    parsed = date.fromisoformat(trade_date)
    if parsed.isoformat() != trade_date:
        raise DeliveryError(f"无效交易日格式: {trade_date!r}")
    day_dir = Path(archive_root) / trade_date
    receipt_path = day_dir / "report_delivery.json"
    if not receipt_path.exists():
        drafts = sorted(day_dir.glob("fupan_report*.md")) if day_dir.is_dir() else []
        return {"date": trade_date, "status": "draft" if drafts else "pending"}

    try:
        data = json.loads(receipt_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise DeliveryError(f"交付回执损坏 {receipt_path}: {exc}") from exc
    if not isinstance(data, dict):
        raise DeliveryError(f"交付回执必须为 JSON 对象: {receipt_path}")

    required = {"date", "report_file", "report_sha256", "source_uri", "delivered_at", "verified"}
    missing = sorted(required - set(data.keys()))
    if missing:
        raise DeliveryError(f"交付回执缺少必需字段 {missing}: {receipt_path}")
    if data["date"] != trade_date or data["verified"] is not True:
        raise DeliveryError(f"交付回执身份或验真状态无效: {receipt_path}")
    if not isinstance(data["report_sha256"], str) or not re.fullmatch(r"[0-9a-f]{64}", data["report_sha256"]):
        raise DeliveryError(f"交付回执 SHA-256 无效: {receipt_path}")
    parse_aware_datetime(data["delivered_at"], "receipt.delivered_at")

    report_name = str(data["report_file"])
    if Path(report_name).name != report_name or not report_name.endswith(".md"):
        raise DeliveryError(f"交付回执 report_file 非法: {report_name!r}")
    report_path = day_dir / report_name
    if not report_path.is_file():
        raise DeliveryError(f"已归档报告文件丢失: {report_path}")
    raw = report_path.read_bytes()
    if not raw.strip():
        raise DeliveryError(f"已归档报告为空: {report_path}")
    actual_sha = _sha256_bytes(raw)
    status = "delivered" if actual_sha == data["report_sha256"] else "changed"
    return {
        "date": trade_date,
        "status": status,
        "report_file": report_name,
        "report_path": str(report_path),
        "receipt_path": str(receipt_path),
        "report_sha256": actual_sha,
        "source_uri": data["source_uri"],
        "delivered_at": data["delivered_at"],
    }


def archive_and_verify_report(
    trade_date: str,
    report_md: str,
    archive_root: Path | str,
    *,
    source_uri: str,
    delivered_at: Optional[datetime] = None,
    revise: bool = False,
) -> Dict[str, Any]:
    """Archive a verified 8-chapter report atomically; prefer existing verified archives."""
    existing = report_status(trade_date, archive_root)
    if existing["status"] == "delivered" and not revise:
        return dict(existing, reused_existing=True)

    verification = verify_review_markdown(report_md)
    parsed = date.fromisoformat(trade_date)
    report_name = f"fupan_report_{parsed.strftime('%m%d')}.md"
    day_dir = Path(archive_root) / trade_date
    report_path = day_dir / report_name
    receipt_path = day_dir / "report_delivery.json"

    encoded = report_md.encode("utf-8")
    expected_sha = _sha256_bytes(encoded)
    _atomic_write_bytes(report_path, encoded)

    # Read back from disk before recording a verified delivery receipt.
    readback_bytes = report_path.read_bytes()
    if _sha256_bytes(readback_bytes) != expected_sha:
        raise DeliveryError(f"报告落盘回读哈希不一致: {report_path}")

    stamp = delivered_at or datetime.now(TZ_SHANGHAI)
    if stamp.tzinfo is None or stamp.utcoffset() is None:
        raise DeliveryError("delivered_at 必须包含时区信息")

    receipt = {
        "date": trade_date,
        "report_file": report_name,
        "report_sha256": expected_sha,
        "source_uri": source_uri,
        "delivered_at": stamp.astimezone(TZ_SHANGHAI).isoformat(timespec="seconds"),
        "verified": True,
    }
    _atomic_write_json(receipt_path, receipt)
    return {
        "date": trade_date,
        "status": "delivered",
        "reused_existing": False,
        "report_file": report_name,
        "report_path": str(report_path),
        "receipt_path": str(receipt_path),
        "report_sha256": expected_sha,
        "source_uri": source_uri,
        "delivered_at": receipt["delivered_at"],
        "verification": verification,
    }


class LocalFileChannel:
    """Offline file-based outbox channel supporting read-back checks and fault injection."""

    def __init__(
        self,
        outbox_dir: Path | str,
        name: str,
        *,
        fail_keys: Optional[Set[str]] = None,
        fail_once_keys: Optional[Set[str]] = None,
    ) -> None:
        self.outbox_dir = Path(outbox_dir)
        self.name = name
        self._fail_keys = set(fail_keys or ())
        self._fail_once_keys = set(fail_once_keys or ())
        self._seen_fail_once: Set[str] = set()

    def _target(self, event_key: str) -> Path:
        return self.outbox_dir / f"{_trace(event_key)}.json"

    def send(self, event_key: str, fingerprint: str, payload: Mapping[str, Any]) -> Path:
        if event_key in self._fail_keys:
            raise DeliveryError(f"channel={self.name} 模拟持续投递失败 ({event_key})")
        if event_key in self._fail_once_keys and event_key not in self._seen_fail_once:
            self._seen_fail_once.add(event_key)
            raise DeliveryError(f"channel={self.name} 模拟首次投递瞬时失败 ({event_key})")
        target = self._target(event_key)
        envelope = {
            "event_key": event_key,
            "trace": _trace(event_key),
            "channel": self.name,
            "fingerprint": fingerprint,
            "payload": dict(payload),
        }
        _atomic_write_json(target, envelope)
        return target

    def verify(self, event_key: str, fingerprint: str) -> bool:
        target = self._target(event_key)
        if not target.is_file():
            return False
        data = json.loads(target.read_text(encoding="utf-8"))
        return data.get("event_key") == event_key and data.get("fingerprint") == fingerprint


class DeliveryCoordinator:
    """Deduplicating local delivery ledger with independent downstream-only retries."""

    def __init__(
        self,
        state_dir: Path | str,
        realtime_channel: LocalFileChannel,
        async_channel: LocalFileChannel,
        *,
        max_retries: int = 3,
    ) -> None:
        if max_retries <= 0:
            raise DeliveryError("max_retries 必须为正整数")
        self.state_dir = Path(state_dir)
        self.ledger_dir = self.state_dir / "ledger"
        self.ledger_dir.mkdir(parents=True, exist_ok=True)
        self._channels = {
            "realtime": realtime_channel,
            "async_reader": async_channel,
        }
        self.max_retries = max_retries

    def _ledger_path(self, event_key: str) -> Path:
        return self.ledger_dir / f"{_trace(event_key)}.json"

    def _fingerprint(self, payload: Mapping[str, Any]) -> str:
        canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return _sha256_bytes(canonical.encode("utf-8"))

    def deliver(
        self,
        event_key: str,
        channel_name: str,
        payload: Mapping[str, Any],
        *,
        archive_ref: Optional[str] = None,
    ) -> DeliveryOutcome:
        if channel_name not in self._channels:
            raise DeliveryError(f"未知投递通道: {channel_name!r}")
        channel = self._channels[channel_name]
        trace = _trace(event_key)
        fp = self._fingerprint(payload)
        lpath = self._ledger_path(event_key)
        attempts = 0

        if lpath.is_file():
            old = json.loads(lpath.read_text(encoding="utf-8"))
            if old.get("state") == "verified" and old.get("fingerprint") == fp and old.get("channel") == channel_name:
                return DeliveryOutcome(
                    event_key=event_key,
                    trace=trace,
                    channel=channel_name,
                    status="unchanged",
                    attempts=int(old.get("attempts", 0)),
                    fingerprint=fp,
                    archive_ref=old.get("archive_ref"),
                )
            attempts = int(old.get("attempts", 0))
            if attempts >= self.max_retries:
                raise DeliveryError(f"下游投递重试次数已耗尽 ({event_key}, attempts={attempts})")

        attempts += 1
        _atomic_write_json(
            lpath,
            {
                "event_key": event_key,
                "trace": trace,
                "channel": channel_name,
                "state": "pending",
                "attempts": attempts,
                "fingerprint": fp,
                "archive_ref": archive_ref,
                "payload": dict(payload),
            },
        )

        try:
            channel.send(event_key, fp, payload)
            if not channel.verify(event_key, fp):
                raise DeliveryError(f"下游回读校验失败 ({event_key})")
        except Exception as exc:
            err_msg = redact_secrets(str(exc))
            _atomic_write_json(
                lpath,
                {
                    "event_key": event_key,
                    "trace": trace,
                    "channel": channel_name,
                    "state": "failed",
                    "attempts": attempts,
                    "fingerprint": fp,
                    "archive_ref": archive_ref,
                    "last_error": err_msg,
                    "payload": dict(payload),
                },
            )
            return DeliveryOutcome(
                event_key=event_key,
                trace=trace,
                channel=channel_name,
                status="failed",
                attempts=attempts,
                fingerprint=fp,
                archive_ref=archive_ref,
                error=err_msg,
            )

        _atomic_write_json(
            lpath,
            {
                "event_key": event_key,
                "trace": trace,
                "channel": channel_name,
                "state": "verified",
                "attempts": attempts,
                "fingerprint": fp,
                "archive_ref": archive_ref,
                "payload": dict(payload),
            },
        )
        return DeliveryOutcome(
            event_key=event_key,
            trace=trace,
            channel=channel_name,
            status="verified",
            attempts=attempts,
            fingerprint=fp,
            archive_ref=archive_ref,
        )

    def retry_downstream(self, event_key: Optional[str] = None) -> List[DeliveryOutcome]:
        """Retry only pending/failed downstream entries without touching upstream archives."""
        outcomes: List[DeliveryOutcome] = []
        for lpath in sorted(self.ledger_dir.glob("*.json")):
            entry = json.loads(lpath.read_text(encoding="utf-8"))
            if event_key is not None and entry.get("event_key") != event_key:
                continue
            if entry.get("state") not in {"failed", "pending"}:
                continue
            outcomes.append(
                self.deliver(
                    entry["event_key"],
                    entry["channel"],
                    entry["payload"],
                    archive_ref=entry.get("archive_ref"),
                )
            )
        return outcomes
