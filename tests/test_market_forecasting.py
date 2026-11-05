"""Market forecasting persists and evaluates its own snapshot history."""
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from ecom_forecasting.market_forecasting.forecasting import (
    build_market_features,
    evaluate_market_forecasts,
    forecast_market_demand,
    rank_market_portfolio,
)
from ecom_forecasting.market_forecasting.snapshots import load_market_snapshots, save_market_snapshot
from ecom_forecasting.market_forecasting import run_market_forecasting
from ecom_forecasting.config import PipelinePaths


def _snapshot(sold: int, reviews: int = 4) -> pd.DataFrame:
    return pd.DataFrame([{
        "sku": "item-1", "title": "Vietnam product", "category": "Electronics",
        "source": "Example VN", "price": 100_000, "sold": sold,
        "review_count": reviews, "rating": 4.5, "product_url": "https://example.vn/item-1",
    }])


def test_market_snapshot_history_forecasts_and_evaluation_are_separate(tmp_path):
    partitions = tmp_path / "raw" / "market_snapshots"
    ledger = tmp_path / "processed" / "market_ledger.csv"
    save_market_snapshot(_snapshot(100, 10), partitions, ledger, "2026-01-01T00:00:00Z")
    save_market_snapshot(_snapshot(130, 12), partitions, ledger, "2026-01-08T00:00:00Z")

    snapshots = load_market_snapshots(partitions, ledger)
    features = build_market_features(snapshots)
    forecasts = forecast_market_demand(features)
    details, metrics = evaluate_market_forecasts(features)
    portfolio = rank_market_portfolio(forecasts)

    assert len(list(partitions.glob("market_snapshot_*.csv"))) == 2
    assert len(snapshots) == 2
    assert forecasts.loc[0, "forecast_7d_p50"] >= 0
    assert forecasts.loc[0, "forecast_30d_p50"] > forecasts.loc[0, "forecast_7d_p50"]
    assert forecasts.loc[0, "forecast_90d_p50"] > forecasts.loc[0, "forecast_30d_p50"]
    assert metrics.loc[0, "status"] == "evaluated"
    assert not details.empty
    assert portfolio.loc[0, "market_rank"] == 1


def test_one_snapshot_reports_insufficient_evaluation_history(tmp_path):
    features = build_market_features(_snapshot(50, 5).assign(captured_at="2026-01-01T00:00:00Z"))
    details, metrics = evaluate_market_forecasts(features)
    assert details.empty
    assert "source" in details.columns
    assert metrics.loc[0, "status"] == "insufficient_snapshots"


def test_flat_cumulative_counters_are_not_misread_as_new_demand():
    first = _snapshot(100, 10).assign(captured_at="2026-01-01T00:00:00Z")
    second = _snapshot(100, 10).assign(captured_at="2026-01-08T00:00:00Z")
    features = build_market_features(pd.concat([first, second], ignore_index=True))
    latest = features.sort_values("captured_at").iloc[-1]
    assert latest.daily_demand_proxy == 0
    assert latest.demand_signal_method == "sold_counter_no_increase"


def test_market_pipeline_writes_only_to_market_artifact_paths(tmp_path):
    paths = PipelinePaths(
        market_snapshots_dir=tmp_path / "snapshots",
        market_snapshot_ledger=tmp_path / "market_ledger.csv",
        market_features=tmp_path / "features.csv",
        market_forecast=tmp_path / "forecast.csv",
        market_forecast_evaluation=tmp_path / "evaluation.csv",
        market_forecast_evaluation_details=tmp_path / "evaluation_details.csv",
        market_portfolio=tmp_path / "ranking.csv",
    )
    result, portfolio, forecasts, metrics = run_market_forecasting(
        _snapshot(80), top_n=10, paths=paths
    )
    assert result.evaluation_status == "insufficient_snapshots"
    assert not portfolio.empty and not forecasts.empty
    assert metrics.loc[0, "status"] == "insufficient_snapshots"
    assert paths.market_forecast.exists()
    assert paths.market_portfolio.exists()
