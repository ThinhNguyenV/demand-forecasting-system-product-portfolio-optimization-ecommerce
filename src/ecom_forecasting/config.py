from dataclasses import dataclass
from pathlib import Path


ROOT_DIR = Path(__file__).resolve().parents[2]
DATA_DIR = ROOT_DIR / "data"
RAW_DIR = DATA_DIR / "raw"
OLIST_RAW_DIR = RAW_DIR / "olist"
TIKI_RAW_DIR = RAW_DIR / "tiki"
PROCESSED_DIR = DATA_DIR / "processed"
OUTPUT_DIR = DATA_DIR / "outputs"
CHART_DIR = OUTPUT_DIR / "charts"


@dataclass(frozen=True)
class PipelinePaths:
    raw_products: Path = RAW_DIR / "products_raw.csv"
    clean_products: Path = PROCESSED_DIR / "products_clean.csv"
    demand_history: Path = PROCESSED_DIR / "demand_history.csv"
    category_demand_history: Path = PROCESSED_DIR / "category_demand_history.csv"
    olist_order_items: Path = PROCESSED_DIR / "olist_order_items_enriched.csv"
    tiki_snapshot: Path = RAW_DIR / "tiki_snapshot.csv"
    public_market_snapshot: Path = RAW_DIR / "public_market_snapshot.csv"
    forecast: Path = OUTPUT_DIR / "forecast.csv"
    category_forecast: Path = OUTPUT_DIR / "category_forecast.csv"
    forecast_backtest_details: Path = OUTPUT_DIR / "forecast_backtest_details.csv"
    forecast_backtest_metrics: Path = OUTPUT_DIR / "forecast_backtest_metrics.csv"
    category_forecast_backtest_details: Path = OUTPUT_DIR / "category_forecast_backtest_details.csv"
    category_forecast_backtest_metrics: Path = OUTPUT_DIR / "category_forecast_backtest_metrics.csv"
    model_comparison_details: Path = OUTPUT_DIR / "model_comparison_details.csv"
    model_comparison_metrics: Path = OUTPUT_DIR / "model_comparison_metrics.csv"
    portfolio: Path = OUTPUT_DIR / "portfolio_recommendations.csv"
    tiki_portfolio_case: Path = OUTPUT_DIR / "tiki_portfolio_case.csv"
    public_market_case: Path = OUTPUT_DIR / "public_market_case.csv"
    market_snapshots_dir: Path = RAW_DIR / "market_snapshots"
    market_snapshot_ledger: Path = PROCESSED_DIR / "market_snapshot_ledger.csv"
    market_features: Path = PROCESSED_DIR / "market_features.csv"
    market_forecast: Path = OUTPUT_DIR / "market_forecast.csv"
    market_forecast_evaluation: Path = OUTPUT_DIR / "market_forecast_evaluation.csv"
    market_forecast_evaluation_details: Path = OUTPUT_DIR / "market_forecast_evaluation_details.csv"
    market_portfolio: Path = OUTPUT_DIR / "market_portfolio_ranking.csv"
    market_data_quality: Path = OUTPUT_DIR / "market_data_quality.csv"
    market_source_summary: Path = OUTPUT_DIR / "market_source_summary.csv"
    market_category_summary: Path = OUTPUT_DIR / "market_category_summary.csv"
    market_anomalies: Path = OUTPUT_DIR / "market_anomalies.csv"
    market_crawl_runs: Path = OUTPUT_DIR / "market_crawl_runs.csv"
    market_auto_report: Path = OUTPUT_DIR / "market_auto_report.md"
    market_run_summary: Path = OUTPUT_DIR / "market_run_summary.json"
    market_sources_config: Path = ROOT_DIR / "configs" / "market_sources.json"


def ensure_directories() -> None:
    for directory in [RAW_DIR, OLIST_RAW_DIR, TIKI_RAW_DIR, PROCESSED_DIR, OUTPUT_DIR, CHART_DIR,
                      PipelinePaths.market_snapshots_dir]:
        directory.mkdir(parents=True, exist_ok=True)
