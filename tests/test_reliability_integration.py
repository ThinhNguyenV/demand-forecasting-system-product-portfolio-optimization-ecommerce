"""Cross-module checks for the forecasting and replenishment workflow."""
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from ecom_forecasting.models.evaluation import rolling_origin_backtest
from ecom_forecasting.models.forecasting import forecast_demand, forecast_quantiles
from ecom_forecasting.optimization.planning import inventory_policy, simulate_scenario
from ecom_forecasting.data.olist import _build_monthly_demand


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


def test_future_demand_changes_cannot_rewrite_past_pattern_or_forecast():
    dates = pd.date_range("2023-01-01", periods=14, freq="MS")
    quantities = [0, 2, 0, 0, 3, 0, 1, 0, 0, 0, 0, 60, 80, 100]
    history = pd.DataFrame({
        "date": dates, "sku": "sku-1", "title": "Item", "category": "A",
        "quantity": quantities, "price": 10.0,
        # Simulate a label accidentally computed from the complete series.
        "demand_pattern": "fast_moving",
    })
    origin_history = history.iloc[:11].copy()

    past_forecast = forecast_demand(origin_history, horizon=2, model_name="pattern_routed")
    altered_future = history.copy()
    altered_future.loc[altered_future.date.gt(pd.Timestamp("2023-08-01")), "quantity"] = [
        600, 800, 1000, 1200, 1400, 1600,
    ]
    backtest_a = rolling_origin_backtest(history, horizon=2, model_name="pattern_routed", min_train_months=8)
    backtest_b = rolling_origin_backtest(altered_future, horizon=2, model_name="pattern_routed", min_train_months=8)
    cutoff = "2023-08-01"
    for result in (backtest_a, backtest_b):
        assert cutoff in set(result.origin)
    at_origin_a = backtest_a[backtest_a.origin.eq(cutoff)].sort_values("date")
    at_origin_b = backtest_b[backtest_b.origin.eq(cutoff)].sort_values("date")
    assert at_origin_a.predicted_quantity.tolist() == at_origin_b.predicted_quantity.tolist()
    assert past_forecast.demand_pattern.eq("intermittent").all()


def test_backtest_selects_skus_available_at_each_origin_only():
    dates = pd.date_range("2023-01-01", periods=12, freq="MS")
    rows = []
    for date in dates:
        rows.append({"date": date, "sku": "old", "title": "Old", "category": "A",
                     "quantity": 5, "price": 10.0})
        if date >= pd.Timestamp("2023-09-01"):
            rows.append({"date": date, "sku": "new", "title": "New", "category": "A",
                         "quantity": 7, "price": 12.0})
    details = rolling_origin_backtest(pd.DataFrame(rows), horizon=1, model_name="naive", min_train_months=6)
    before_new_sku = details[details.origin.lt("2023-09-01")]
    assert "new" not in set(before_new_sku.sku)
    assert "new" in set(details[details.origin.ge("2023-09-01")].sku)


def test_top_sku_cohort_is_ranked_using_each_origin_training_window():
    dates = pd.date_range("2023-01-01", periods=8, freq="MS")
    rows = []
    for idx, date in enumerate(dates):
        rows.extend([
            {"date": date, "sku": "A", "title": "A", "category": "x",
             "quantity": 10 if idx < 6 else 1, "price": 10.0},
            {"date": date, "sku": "B", "title": "B", "category": "x",
             "quantity": 1 if idx < 6 else 100, "price": 10.0},
        ])
    details = rolling_origin_backtest(pd.DataFrame(rows), horizon=1, model_name="naive",
                                      min_train_months=6, max_skus=1)
    assert set(details[details.origin.eq("2023-06-01")].sku) == {"A"}
    assert set(details[details.origin.eq("2023-07-01")].sku) == {"B"}


def test_monthly_demand_starts_at_sku_first_observed_month():
    enriched = pd.DataFrame({
        "product_id": ["old", "old", "new"],
        "date": pd.to_datetime(["2023-01-01", "2023-02-01", "2023-03-01"]),
        "order_id": ["o1", "o2", "o3"], "price": [10.0, 10.0, 12.0],
        "revenue": [10.0, 10.0, 12.0],
    })
    products = pd.DataFrame({"sku": ["old", "new"], "estimated_margin_rate": [0.2, 0.2],
                             "title": ["Old", "New"], "category": ["x", "x"],
                             "price": [10.0, 12.0], "demand_pattern": ["fast_moving", "intermittent"]})
    history = _build_monthly_demand(enriched, products)
    assert history.loc[history.sku.eq("new"), "date"].min() == "2023-03-01"
