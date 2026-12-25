"""Multi-source crawl orchestration, post-crawl auto-analysis and scheduling."""
from __future__ import annotations

import time
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

import pandas as pd

from ..config import PipelinePaths
from ..crawlers.adapters import SourceDefinition, SourceRegistry, load_source_manifest
from .pipeline import rebuild_market_forecasts
from .snapshots import save_market_snapshot


@dataclass(frozen=True)
class CrawlRunRecord:
    run_id: str
    started_at: str
    source_id: str
    source_name: str
    adapter: str
    status: str
    rows_crawled: int
    duration_seconds: float
    snapshot_path: str = ""
    error: str = ""


@dataclass(frozen=True)
class MultiSourceRunResult:
    run_id: str
    started_at: str
    records: list[CrawlRunRecord]
    succeeded_sources: int
    failed_sources: int
    total_rows_crawled: int
    forecast_rows: int
    portfolio_rows: int
    evaluation_status: str
    report_path: Path


def run_multi_source_crawl_and_analyze(
    sources: list[SourceDefinition],
    registry: SourceRegistry | None = None,
    paths: PipelinePaths | None = None,
    top_n: int = 100,
    captured_at: datetime | str | None = None,
) -> MultiSourceRunResult:
    """Crawl multiple public sources with fault isolation, then auto-analyze immediately.

    Each source is crawled independently: if one website fails (network error,
    rate limit, selector mismatch), remaining sources still run and persist
    their snapshots. Once crawling finishes, the full market analysis pipeline
    (features, anomaly detection, forecasting, evaluation, portfolio ranking,
    and Markdown/JSON report generation) runs automatically.
    """
    if top_n <= 0:
        raise ValueError("top_n must be positive")
    if not sources:
        raise ValueError("At least one SourceDefinition is required")

    output_paths = paths or PipelinePaths()
    source_registry = registry or SourceRegistry()
    now_utc = datetime.now(timezone.utc)
    run_id = now_utc.strftime("%Y%m%dT%H%M%SZ")
    started_at = now_utc.isoformat()

    records: list[CrawlRunRecord] = []
    succeeded = 0
    failed = 0
    total_rows = 0

    for source in sources:
        t0 = time.perf_counter()
        try:
            snapshot = source_registry.crawl_source(source)
            duration = round(time.perf_counter() - t0, 3)
            if snapshot.empty:
                records.append(
                    CrawlRunRecord(
                        run_id=run_id,
                        started_at=started_at,
                        source_id=source.source_id,
                        source_name=source.name,
                        adapter=source.adapter,
                        status="empty",
                        rows_crawled=0,
                        duration_seconds=duration,
                        error="Crawler returned 0 rows",
                    )
                )
                failed += 1
                continue

            partition = save_market_snapshot(
                snapshot,
                root=output_paths.market_snapshots_dir,
                ledger_path=output_paths.market_snapshot_ledger,
                captured_at=captured_at,
            )
            succeeded += 1
            total_rows += len(snapshot)
            records.append(
                CrawlRunRecord(
                    run_id=run_id,
                    started_at=started_at,
                    source_id=source.source_id,
                    source_name=source.name,
                    adapter=source.adapter,
                    status="success",
                    rows_crawled=len(snapshot),
                    duration_seconds=duration,
                    snapshot_path=str(partition),
                )
            )
        except Exception as exc:
            duration = round(time.perf_counter() - t0, 3)
            failed += 1
            records.append(
                CrawlRunRecord(
                    run_id=run_id,
                    started_at=started_at,
                    source_id=source.source_id,
                    source_name=source.name,
                    adapter=source.adapter,
                    status="failed",
                    rows_crawled=0,
                    duration_seconds=duration,
                    error=str(exc),
                )
            )

    _append_crawl_run_log(records, output_paths)

    forecast_rows = 0
    portfolio_rows = 0
    eval_status = "no_data"
    report_path = (
        output_paths.market_portfolio.parent / "market_auto_report.md"
        if output_paths.market_portfolio != PipelinePaths().market_portfolio
        else output_paths.market_auto_report
    )

    if succeeded > 0 or output_paths.market_snapshot_ledger.exists():
        portfolio, forecasts, metrics = rebuild_market_forecasts(
            paths=output_paths,
            top_n=top_n,
            crawl_runs=[asdict(r) for r in records],
        )
        forecast_rows = len(forecasts)
        portfolio_rows = len(portfolio)
        eval_status = str(metrics.iloc[0]["status"]) if not metrics.empty else "insufficient_snapshots"

    return MultiSourceRunResult(
        run_id=run_id,
        started_at=started_at,
        records=records,
        succeeded_sources=succeeded,
        failed_sources=failed,
        total_rows_crawled=total_rows,
        forecast_rows=forecast_rows,
        portfolio_rows=portfolio_rows,
        evaluation_status=eval_status,
        report_path=report_path,
    )


def select_sources_from_manifest(
    manifest_path: str | Path | None = None,
    source_ids: list[str] | None = None,
    include_disabled: bool = False,
) -> list[SourceDefinition]:
    """Load sources from manifest and filter by enabled flag or explicit IDs."""
    path = Path(manifest_path) if manifest_path is not None else PipelinePaths().market_sources_config
    all_sources = load_source_manifest(path)
    if source_ids:
        requested = {s.strip() for s in source_ids if s.strip()}
        found = [s for s in all_sources if s.source_id in requested]
        missing = requested.difference({s.source_id for s in found})
        if missing:
            available = ", ".join(s.source_id for s in all_sources)
            raise ValueError(f"Unknown source_id(s): {sorted(missing)}. Available: {available}")
        return found
    if include_disabled:
        return all_sources
    return [s for s in all_sources if s.enabled]


class MarketCrawlScheduler:
    """Periodic interval scheduler that runs multi-source crawl + auto-analysis."""

    def __init__(
        self,
        sources: list[SourceDefinition],
        interval_minutes: float = 60.0,
        registry: SourceRegistry | None = None,
        paths: PipelinePaths | None = None,
        top_n: int = 100,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        if interval_minutes <= 0:
            raise ValueError("interval_minutes must be positive")
        self.sources = sources
        self.interval_seconds = float(interval_minutes) * 60.0
        self.registry = registry or SourceRegistry()
        self.paths = paths or PipelinePaths()
        self.top_n = top_n
        self._sleep = sleep_fn

    def run(
        self,
        max_runs: int | None = None,
        on_cycle_complete: Callable[[int, MultiSourceRunResult], None] | None = None,
    ) -> list[MultiSourceRunResult]:
        """Run crawl + analysis cycles periodically until max_runs or KeyboardInterrupt."""
        if max_runs is not None and max_runs <= 0:
            raise ValueError("max_runs must be positive when provided")
        results: list[MultiSourceRunResult] = []
        cycle = 0
        try:
            while max_runs is None or cycle < max_runs:
                cycle += 1
                result = run_multi_source_crawl_and_analyze(
                    sources=self.sources,
                    registry=self.registry,
                    paths=self.paths,
                    top_n=self.top_n,
                )
                results.append(result)
                if on_cycle_complete is not None:
                    on_cycle_complete(cycle, result)
                if max_runs is None or cycle < max_runs:
                    self._sleep(self.interval_seconds)
        except KeyboardInterrupt:
            pass
        return results


def _append_crawl_run_log(records: list[CrawlRunRecord], output_paths: PipelinePaths) -> Path:
    defaults = PipelinePaths()
    log_path = (
        output_paths.market_portfolio.parent / "market_crawl_runs.csv"
        if output_paths.market_portfolio != defaults.market_portfolio
        else output_paths.market_crawl_runs
    )
    log_path.parent.mkdir(parents=True, exist_ok=True)
    new_frame = pd.DataFrame([asdict(r) for r in records])
    if log_path.exists() and log_path.stat().st_size > 0:
        existing = pd.read_csv(log_path)
        combined = pd.concat([existing, new_frame], ignore_index=True)
    else:
        combined = new_frame
    combined.to_csv(log_path, index=False, encoding="utf-8-sig")
    return log_path
