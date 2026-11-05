# Market Forecasting

`ecom_forecasting.market_forecasting` is an independent, snapshot based system for the Vietnam Market Case. It does not feed crawled products into Olist model training, backtesting, or Olist output files. Olist remains the historical transaction based model validation pipeline.

## Data flow

1. `crawl_public_site` returns a normalized product capture.
2. `save_market_snapshot` deduplicates by source and SKU within a capture, writes an immutable timestamped CSV partition, and updates a market-only ledger.
3. `build_market_features` derives a daily demand proxy from sold counter changes. If sold counters are unavailable, it uses review counter changes scaled by a configurable factor; if neither changes, it uses a same-snapshot relative market index.
4. `forecast_market_demand` emits P10/P50/P90 demand proxy forecasts for 7, 30, and 90 days.
5. `evaluate_market_forecasts` performs walk-forward evaluation against subsequent observed snapshot intervals when enough snapshots exist.
6. `rank_market_portfolio` ranks products using forecast demand, revenue proxy, rating, and confidence.

## Stored artifacts

- Raw partitions: `data/raw/market_snapshots/market_snapshot_<snapshot-id>.csv`
- Accumulated ledger: `data/processed/market_snapshot_ledger.csv`
- Features: `data/processed/market_features.csv`
- Forecast: `data/outputs/market_forecast.csv`
- Evaluation summary and details: `data/outputs/market_forecast_evaluation.csv`, `data/outputs/market_forecast_evaluation_details.csv`
- Ranking: `data/outputs/market_portfolio_ranking.csv`

## Interpretation

Market forecasts are demand proxies, not confirmed order forecasts. Sold and review counters are often cumulative and their completeness depends on the source website. When those counters do not move, the relative market index is a cross-sectional fallback. A single snapshot can produce a low-confidence proxy forecast but cannot support temporal error evaluation; the dashboard reports `insufficient_snapshots` until subsequent captures exist. Re-crawl the same sources and products on a regular cadence to build comparable history.
