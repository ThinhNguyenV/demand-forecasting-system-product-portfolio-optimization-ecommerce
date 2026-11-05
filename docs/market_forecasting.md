# Vietnam Market Intelligence

`ecom_forecasting.market_forecasting` is an independent, snapshot based system for the Vietnam Market Case. It does not feed crawled products into Olist model training, backtesting, or Olist output files. Olist remains the historical transaction based model validation pipeline.

## Six-layer architecture

| Layer | Current modules and behavior | Status |
| --- | --- | --- |
| 1. Data Collection | `crawlers.public_site` supports static HTML and Playwright. `snapshots.save_market_snapshot` validates timestamps and writes captures. | Crawler and validation exist; recurring scheduler is planned. |
| 2. Market Data Warehouse | Immutable raw partitions and `market_snapshot_ledger.csv` preserve source, SKU, timestamp, price, sold, review, rating and discount observations. | Product master and dedicated price/demand history tables are not yet materialized separately. |
| 3. Feature Engineering | `build_market_features` computes sales/review velocity proxies, same-snapshot relative market index when peers have demand evidence, and a no-signal state otherwise. Forecast output includes a basic lifecycle label. | Price movement features and robust lifecycle transitions need more history. |
| 4. Forecasting Engine | `forecast_market_demand` uses a weighted recent-rate baseline and emits P10/P50/P90 proxy bands. `evaluate_market_forecasts` skips intervals shorter than one day by default. | Naive/ETS model comparison and Croston/SBA intermittent models are planned. |
| 5. Portfolio Optimization | `rank_market_portfolio` ranks using demand signal, sales-based revenue proxy, rating and confidence. | Profitability and budget-constrained allocation need verified costs, margins and budget inputs. |
| 6. Market Case Dashboard | `pages/Market_Case.py` has Market Overview, Product Intelligence, Demand Forecast, Model Evaluation and Portfolio Decision sections. | Available for accumulated market snapshots. |

### Data flow

1. `crawl_public_site` returns a normalized product capture with stable identity based on source and canonical product URL (or a title fallback).
2. `save_market_snapshot` removes products without a usable identity, deduplicates by source and SKU, writes an immutable timestamped CSV partition, and updates a market-only ledger.
3. `market_data_quality_report` reports identity gaps, duplicates, missing/zero fields, invalid/future timestamps and snapshot intervals that are too short.
4. `build_market_features` derives sold-counter velocity. When sales are unavailable it may use review-counter proxies; a same-snapshot relative index is emitted only when peer listings provide usable demand evidence. Otherwise the SKU is marked `no_demand_signal` and receives no demand forecast. Signal types remain explicit and are not combined.
5. `forecast_market_demand` emits 7/30/90 day P10/P50/P90 proxy forecasts. Revenue is emitted only for sales-based forecasts.
6. `evaluate_market_forecasts` reports rolling-origin errors by SKU when valid subsequent observations exist.
7. `rank_market_portfolio` ranks market opportunities; it does not claim a budget-optimal buying plan until reliable cost and budget data are available.

## Stored artifacts

- Raw partitions: `data/raw/market_snapshots/market_snapshot_<snapshot-id>.csv`
- Accumulated ledger: `data/processed/market_snapshot_ledger.csv`
- Features: `data/processed/market_features.csv`
- Forecast: `data/outputs/market_forecast.csv`
- Evaluation summary and details: `data/outputs/market_forecast_evaluation.csv`, `data/outputs/market_forecast_evaluation_details.csv`
- Ranking: `data/outputs/market_portfolio_ranking.csv`
- Data quality: `data/outputs/market_data_quality.csv`

## Interpretation

Market forecasts are demand proxies, not confirmed order forecasts. Sold and review counters are often cumulative and their completeness depends on the source website. Relative index forecasts are comparative only and have no unit basis for sales or revenue. A single snapshot can produce a low-confidence proxy forecast but cannot support temporal error evaluation. Re-crawl the same sources and products on a regular cadence to build comparable history. A scheduler, richer baseline comparison, intermittent-demand models, and budget-constrained portfolio optimization remain follow-up work.
