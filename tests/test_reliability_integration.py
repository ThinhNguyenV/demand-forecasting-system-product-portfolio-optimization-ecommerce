"""Cross-module checks for the forecasting and replenishment workflow."""
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from ecom_forecasting.models.evaluation import rolling_origin_backtest
from ecom_forecasting.models.forecasting import forecast_quantiles
from ecom_forecasting.optimization.planning import inventory_policy, simulate_scenario


def test_backtest_quantiles_and_replenishment_pipeline():
    dates = pd.date_range("2023-01-01", periods=15, freq="MS")
    history = pd.DataFrame([{"date": d, "sku": "sku-1", "title": "Item", "category": "A",
                             "quantity": 10 + i % 4} for i, d in enumerate(dates)])
    details = rolling_origin_backtest(history, horizon=2, model_name="naive", min_train_months=8)
    assert details.origin.nunique() > 1

    point = pd.DataFrame({"sku": ["sku-1"], "forecast_quantity": [12.0], "price": [5.0],
                          "forecast_months": [1], "forecast_error_std": [2.0]})
    bands = forecast_quantiles(point, details.rename(columns={"error": "error"}))
    assert bands.loc[0, "p10"] <= bands.loc[0, "p50"] <= bands.loc[0, "p90"]
    plan = inventory_policy(bands, lead_time_months=2)
    assert plan.loc[0, "reorder_point"] >= 0
    scenario = simulate_scenario(plan, demand_multiplier=1.2)
    assert scenario.loc[0, "scenario_quantity"] > plan.loc[0, "forecast_quantity"]
