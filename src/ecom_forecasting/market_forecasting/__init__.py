"""Snapshot based market forecasting, isolated from the Olist training pipeline."""
from .analytics import detect_market_anomalies, summarize_by_category, summarize_by_source
from .automation import (
    CrawlRunRecord,
    MarketCrawlScheduler,
    MultiSourceRunResult,
    run_multi_source_crawl_and_analyze,
    select_sources_from_manifest,
)
from .pipeline import MarketForecastResult, rebuild_market_forecasts, run_market_forecasting
from .reporting import generate_market_auto_report
from .snapshots import load_market_snapshots, save_market_snapshot

__all__ = [
    "CrawlRunRecord",
    "MarketCrawlScheduler",
    "MarketForecastResult",
    "MultiSourceRunResult",
    "detect_market_anomalies",
    "generate_market_auto_report",
    "load_market_snapshots",
    "rebuild_market_forecasts",
    "run_market_forecasting",
    "run_multi_source_crawl_and_analyze",
    "save_market_snapshot",
    "select_sources_from_manifest",
    "summarize_by_category",
    "summarize_by_source",
]
