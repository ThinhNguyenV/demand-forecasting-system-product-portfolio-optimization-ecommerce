"""Independent orchestration for the accumulating public Market Case."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pandas as pd

from ..config import PipelinePaths
from .forecasting import (build_market_features, evaluate_market_forecasts,
                          forecast_market_demand, rank_market_portfolio)
from .snapshots import load_market_snapshots, save_market_snapshot


@dataclass(frozen=True)
class MarketForecastResult:
    snapshot_path: Path
    snapshot_rows: int
    accumulated_rows: int
    forecast_rows: int
    portfolio_rows: int
    evaluation_status: str


def run_market_forecasting(
    snapshot: pd.DataFrame,
    top_n: int = 100,
    paths: PipelinePaths | None = None,
) -> tuple[MarketForecastResult, pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Persist one crawl and rebuild market-only features, forecasts and ranking.

    This function deliberately does not import or call Olist builders, training,
    evaluation, or output paths.
    """
    if top_n <= 0:
        raise ValueError("top_n must be positive")
    output_paths = paths or PipelinePaths()
    partition = save_market_snapshot(snapshot, output_paths.market_snapshots_dir,
                                     output_paths.market_snapshot_ledger)
    accumulated = load_market_snapshots(output_paths.market_snapshots_dir,
                                        output_paths.market_snapshot_ledger)
    features = build_market_features(accumulated)
    forecasts = forecast_market_demand(features)
    details, metrics = evaluate_market_forecasts(features)
    portfolio = rank_market_portfolio(forecasts).head(top_n).copy()

    for path in [output_paths.market_features, output_paths.market_forecast,
                 output_paths.market_forecast_evaluation,
                 output_paths.market_forecast_evaluation_details, output_paths.market_portfolio]:
        path.parent.mkdir(parents=True, exist_ok=True)
    features.to_csv(output_paths.market_features, index=False, encoding="utf-8-sig")
    forecasts.to_csv(output_paths.market_forecast, index=False, encoding="utf-8-sig")
    metrics.to_csv(output_paths.market_forecast_evaluation, index=False, encoding="utf-8-sig")
    details.to_csv(output_paths.market_forecast_evaluation_details, index=False, encoding="utf-8-sig")
    portfolio.to_csv(output_paths.market_portfolio, index=False, encoding="utf-8-sig")

    status = str(metrics.iloc[0]["status"]) if not metrics.empty else "insufficient_snapshots"
    result = MarketForecastResult(partition, len(snapshot), len(accumulated), len(forecasts),
                                  len(portfolio), status)
    return result, portfolio, forecasts, metrics
