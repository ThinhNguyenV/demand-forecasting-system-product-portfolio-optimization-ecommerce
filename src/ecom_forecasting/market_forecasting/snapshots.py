"""Timestamped storage for public market snapshots."""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import pandas as pd

from ..crawlers.public_site import normalize_market_snapshot
from ..config import PipelinePaths


def save_market_snapshot(
    snapshot: pd.DataFrame,
    root: str | Path | None = None,
    ledger_path: str | Path | None = None,
    captured_at: datetime | str | None = None,
) -> Path:
    """Normalize, deduplicate and persist one immutable crawl capture.

    Each call writes a timestamped partition and updates a market-only ledger.
    It never reads or writes Olist data paths.
    """
    paths = PipelinePaths()
    output_dir = Path(root) if root is not None else paths.market_snapshots_dir
    ledger = Path(ledger_path) if ledger_path is not None else paths.market_snapshot_ledger
    if snapshot.empty:
        raise ValueError("Cannot persist an empty market snapshot")
    output_dir.mkdir(parents=True, exist_ok=True)
    ledger.parent.mkdir(parents=True, exist_ok=True)

    normalized = normalize_market_snapshot(snapshot)
    timestamp = pd.Timestamp(captured_at or datetime.now(timezone.utc))
    if timestamp.tzinfo is None:
        timestamp = timestamp.tz_localize("UTC")
    timestamp = timestamp.tz_convert("UTC")
    if timestamp > pd.Timestamp.now(tz="UTC") + pd.Timedelta(minutes=5):
        raise ValueError("captured_at cannot be more than five minutes in the future")
    snapshot_id = f"{timestamp.strftime('%Y%m%dT%H%M%S%fZ')}-{uuid4().hex[:8]}"
    normalized["captured_at"] = timestamp
    normalized["snapshot_id"] = snapshot_id
    normalized = normalized.loc[normalized["sku"].astype(str).str.strip().ne("")].copy()
    if normalized.empty:
        raise ValueError("Snapshot has no products with a stable SKU, product URL or title")
    normalized = normalized.drop_duplicates(["source", "sku"], keep="last")

    partition = output_dir / f"market_snapshot_{snapshot_id}.csv"
    normalized.to_csv(partition, index=False, encoding="utf-8-sig")
    previous = pd.read_csv(ledger) if ledger.exists() else pd.DataFrame()
    combined = pd.concat([previous, normalized], ignore_index=True)
    combined = combined.drop_duplicates(["snapshot_id", "source", "sku"], keep="last")
    combined.to_csv(ledger, index=False, encoding="utf-8-sig")
    return partition


def load_market_snapshots(root: str | Path | None = None,
                          ledger_path: str | Path | None = None) -> pd.DataFrame:
    """Read accumulated market captures, returning an empty typed frame if absent."""
    paths = PipelinePaths()
    ledger = Path(ledger_path) if ledger_path is not None else paths.market_snapshot_ledger
    if ledger.exists():
        data = pd.read_csv(ledger)
        if not data.empty:
            data["captured_at"] = pd.to_datetime(data["captured_at"], utc=True)
        return data
    output_dir = Path(root) if root is not None else paths.market_snapshots_dir
    partitions = sorted(output_dir.glob("market_snapshot_*.csv")) if output_dir.exists() else []
    if not partitions:
        return pd.DataFrame()
    data = pd.concat([pd.read_csv(path) for path in partitions], ignore_index=True)
    data["captured_at"] = pd.to_datetime(data["captured_at"], utc=True)
    return data.drop_duplicates(["snapshot_id", "source", "sku"], keep="last")
