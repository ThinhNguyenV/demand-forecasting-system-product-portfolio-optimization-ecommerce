"""Market forecasting persists and evaluates its own snapshot history."""
import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from ecom_forecasting.market_forecasting.forecasting import (
    build_market_features,
    evaluate_market_forecasts,
    forecast_market_demand,
    market_data_quality_report,
    rank_market_portfolio,
)
from ecom_forecasting.market_forecasting.snapshots import load_market_snapshots, save_market_snapshot
from ecom_forecasting.market_forecasting import run_market_forecasting
from ecom_forecasting.config import PipelinePaths
from ecom_forecasting.crawlers.public_site import normalize_market_snapshot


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


def test_subday_intervals_are_preserved_and_excluded_from_backtest():
    first = _snapshot(100, 10).assign(captured_at="2026-01-01T00:00:00Z")
    second = _snapshot(110, 10).assign(captured_at="2026-01-01T06:00:00Z")
    features = build_market_features(pd.concat([first, second], ignore_index=True))
    assert features.sort_values("captured_at").iloc[-1].interval_days == 0.25

    details, metrics = evaluate_market_forecasts(features)
    assert details.empty
    assert metrics.loc[0, "status"] == "intervals_too_close"
    assert metrics.loc[0, "skipped_short_intervals"] == 1


def test_forecast_does_not_mix_signal_bases_and_reports_coverage():
    first = _snapshot(10, 0).assign(captured_at="2026-01-01T00:00:00Z")
    second = _snapshot(25, 0).assign(captured_at="2026-01-08T00:00:00Z")
    third = _snapshot(40, 0).assign(captured_at="2026-01-15T00:00:00Z")
    features = build_market_features(pd.concat([first, second, third], ignore_index=True))
    forecast = forecast_market_demand(features).iloc[0]
    assert forecast.demand_signal_type == "sales_based"
    assert forecast.forecast_unit == "estimated_units_per_day"
    assert 10 / 30 < forecast.daily_demand_proxy < 15 / 7

    _, metrics = evaluate_market_forecasts(features)
    assert metrics.iloc[0].sales_based_sku_count == 1
    assert metrics.iloc[0].sales_based_coverage == 1.0
    assert set(metrics.scope) == {"overall", "sku"}
    assert metrics.loc[metrics.scope == "sku", "cycle_count"].iloc[0] == 2


def test_backtest_reports_per_sku_metrics_across_multiple_cycles():
    snapshots = pd.concat([
        _snapshot(100, 5).assign(captured_at="2026-01-01T00:00:00Z"),
        _snapshot(110, 5).assign(captured_at="2026-01-08T00:00:00Z"),
        _snapshot(125, 5).assign(captured_at="2026-01-15T00:00:00Z"),
    ], ignore_index=True)
    details, metrics = evaluate_market_forecasts(build_market_features(snapshots))
    sku_metric = metrics[metrics.scope == "sku"].iloc[0]
    assert len(details) == 2
    assert sku_metric.cycle_count == 2
    assert sku_metric.status == "evaluated"


def test_relative_index_never_produces_revenue_forecast():
    target = _snapshot(0, 0)
    peer = _snapshot(100, 5).assign(sku="peer", title="Peer product")
    first = pd.concat([target, peer], ignore_index=True).assign(captured_at="2026-01-01T00:00:00Z")
    target_next = _snapshot(0, 0)
    peer_next = _snapshot(110, 5).assign(sku="peer", title="Peer product")
    second = pd.concat([target_next, peer_next], ignore_index=True).assign(captured_at="2026-01-08T00:00:00Z")
    forecast = forecast_market_demand(build_market_features(pd.concat([first, second], ignore_index=True)))
    target_forecast = forecast[forecast.sku == "item-1"].iloc[0]
    assert target_forecast.demand_signal_type == "relative_market_index"
    assert pd.isna(target_forecast.forecast_30d_revenue_proxy)
    assert pd.isna(target_forecast.forecast_30d_p50)
    assert pd.notna(target_forecast.current_market_index)


def test_relative_index_backtest_compares_scores_without_scaling_by_elapsed_days():
    features = pd.DataFrame([
        {"source": "Example", "sku": "relative-1", "captured_at": "2026-01-01T00:00:00Z",
         "interval_days": 30.0, "daily_demand_proxy": 0.4, "demand_signal_type": "relative_market_index"},
        {"source": "Example", "sku": "relative-1", "captured_at": "2026-01-31T00:00:00Z",
         "interval_days": 30.0, "daily_demand_proxy": 0.5, "demand_signal_type": "relative_market_index"},
    ])
    details, _ = evaluate_market_forecasts(features)
    assert details.loc[0, "actual_demand_proxy"] == 0.5
    assert details.loc[0, "evaluation_unit"] == "relative_index_score"


def test_market_sku_identity_uses_canonical_product_url_and_rejects_empty_identity():
    sample = pd.DataFrame([
        {"source": "Shop", "title": "Phone", "product_url": "https://shop.test/p/1?utm_source=a"},
        {"source": "Shop", "title": "Phone renamed", "product_url": "https://shop.test/p/1?utm_source=b"},
        {"source": "Shop", "title": "", "product_url": ""},
    ])
    normalized = normalize_market_snapshot(sample)
    assert normalized.loc[0, "sku"] == normalized.loc[1, "sku"]
    assert normalized.loc[2, "sku"] == ""


def test_market_snapshot_rejects_future_timestamps():
    from ecom_forecasting.market_forecasting.snapshots import save_market_snapshot

    with pytest.raises(ValueError, match="future"):
        save_market_snapshot(
            _snapshot(10),
            captured_at=(pd.Timestamp.now(tz="UTC") + pd.Timedelta(days=1)).isoformat(),
        )


def test_existing_chotot_snapshot_csv_is_a_data_quality_regression_case():
    snapshot_paths = sorted((ROOT / "data/raw/market_snapshots").glob("market_snapshot_*.csv"))
    assert snapshot_paths, "Expected the supplied Chotot snapshot CSVs to remain available"
    history = pd.concat([pd.read_csv(path) for path in snapshot_paths], ignore_index=True)
    quality = market_data_quality_report(history)
    assert (quality.loc[quality.check == "missing_product_identity", "count"].iloc[0]) > 0

    features = build_market_features(history)
    forecasts = forecast_market_demand(features)
    assert forecasts.empty
    _, metrics = evaluate_market_forecasts(features)
    assert metrics.iloc[0].status == "no_demand_signal"


def test_market_pipeline_writes_only_to_market_artifact_paths(tmp_path):
    paths = PipelinePaths(
        market_snapshots_dir=tmp_path / "snapshots",
        market_snapshot_ledger=tmp_path / "market_ledger.csv",
        market_features=tmp_path / "features.csv",
        market_forecast=tmp_path / "forecast.csv",
        market_forecast_evaluation=tmp_path / "evaluation.csv",
        market_forecast_evaluation_details=tmp_path / "evaluation_details.csv",
        market_portfolio=tmp_path / "ranking.csv",
        market_data_quality=tmp_path / "quality.csv",
    )
    result, portfolio, forecasts, metrics = run_market_forecasting(
        _snapshot(80), top_n=10, paths=paths
    )
    assert result.evaluation_status == "insufficient_snapshots"
    assert not portfolio.empty and not forecasts.empty
    assert metrics.loc[0, "status"] == "insufficient_snapshots"
    assert paths.market_forecast.exists()
    assert paths.market_portfolio.exists()
