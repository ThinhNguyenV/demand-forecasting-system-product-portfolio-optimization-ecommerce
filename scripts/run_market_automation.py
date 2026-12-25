"""CLI to crawl multiple public e-commerce websites and auto-analyze snapshots."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from ecom_forecasting.config import PipelinePaths, ensure_directories
from ecom_forecasting.crawlers import load_source_manifest
from ecom_forecasting.market_forecasting import (
    MarketCrawlScheduler,
    MultiSourceRunResult,
    run_multi_source_crawl_and_analyze,
    select_sources_from_manifest,
)


def _print_result(result: MultiSourceRunResult, cycle: int | None = None) -> None:
    prefix = f"[Cycle {cycle}] " if cycle is not None else ""
    print(f"{prefix}Run ID: {result.run_id} | Started: {result.started_at}")
    for rec in result.records:
        detail = f"{rec.rows_crawled} rows ({rec.duration_seconds:.2f}s)" if rec.status == "success" else rec.error
        print(f"  - [{rec.status.upper():7}] {rec.source_id} ({rec.adapter}): {detail}")
    print(
        f"{prefix}Summary: {result.succeeded_sources} succeeded, {result.failed_sources} failed, "
        f"{result.total_rows_crawled} rows crawled | Forecast SKUs: {result.forecast_rows} | "
        f"Eval status: {result.evaluation_status}"
    )
    print(f"{prefix}Auto report: {result.report_path.resolve()}")


def main() -> None:
    paths = PipelinePaths()
    parser = argparse.ArgumentParser(
        description=(
            "Crawl multiple public e-commerce websites/APIs and automatically run "
            "cleaning, anomaly detection, demand forecasting, portfolio ranking, and reporting."
        )
    )
    parser.add_argument(
        "--manifest",
        type=Path,
        default=paths.market_sources_config,
        help="Path to multi-source JSON manifest (default: configs/market_sources.json).",
    )
    parser.add_argument(
        "--sources",
        nargs="+",
        help="Specific source_id(s) to crawl (overrides enabled flag in manifest).",
    )
    parser.add_argument(
        "--all-sources",
        action="store_true",
        help="Include disabled sources from the manifest when --sources is not provided.",
    )
    parser.add_argument(
        "--list-sources",
        action="store_true",
        help="List all configured public data sources and exit.",
    )
    parser.add_argument(
        "--top-n",
        type=int,
        default=100,
        help="Number of top portfolio items to retain (default: 100).",
    )
    parser.add_argument(
        "--schedule",
        action="store_true",
        help="Run continuously on a recurring interval instead of a single run.",
    )
    parser.add_argument(
        "--interval-minutes",
        type=float,
        default=60.0,
        help="Minutes between scheduled crawl+analysis cycles (default: 60).",
    )
    parser.add_argument(
        "--max-runs",
        type=int,
        default=None,
        help="Optional maximum number of scheduled cycles before exiting.",
    )
    args = parser.parse_args()

    if args.list_sources:
        sources = load_source_manifest(args.manifest)
        print(f"Configured sources in {args.manifest}:")
        for s in sources:
            flag = "enabled " if s.enabled else "disabled"
            print(f"  - {s.source_id:20} [{flag}] ({s.adapter:16}) {s.name} — {s.description}")
        return

    ensure_directories()
    selected = select_sources_from_manifest(
        manifest_path=args.manifest,
        source_ids=args.sources,
        include_disabled=args.all_sources,
    )
    if not selected:
        parser.error("No sources selected. Enable at least one source in the manifest or pass --sources.")

    if args.schedule:
        print(
            f"Starting scheduled multi-source crawl & auto-analysis every {args.interval_minutes} min "
            f"for {len(selected)} source(s): {', '.join(s.source_id for s in selected)}"
        )
        scheduler = MarketCrawlScheduler(
            sources=selected,
            interval_minutes=args.interval_minutes,
            paths=paths,
            top_n=args.top_n,
        )
        scheduler.run(max_runs=args.max_runs, on_cycle_complete=lambda c, r: _print_result(r, cycle=c))
    else:
        result = run_multi_source_crawl_and_analyze(sources=selected, paths=paths, top_n=args.top_n)
        _print_result(result)


if __name__ == "__main__":
    main()
