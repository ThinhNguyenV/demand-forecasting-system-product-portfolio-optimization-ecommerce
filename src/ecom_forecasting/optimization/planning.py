"""Inventory planning, budget constrained selection, scenarios and lifecycle signals."""
from __future__ import annotations

import numpy as np
import pandas as pd


def inventory_policy(forecast: pd.DataFrame, lead_time_months: float = 1.0,
                     ordering_cost: float = 25.0, holding_rate: float = 0.2,
                     service_level_z: float = 1.65) -> pd.DataFrame:
    """Add EOQ, reorder point and replenishment quantities to a SKU forecast."""
    if lead_time_months <= 0 or ordering_cost < 0 or holding_rate <= 0:
        raise ValueError("lead_time_months and holding_rate must be positive; ordering_cost nonnegative")
    required = {"sku", "forecast_quantity", "price"}
    if not required.issubset(forecast.columns):
        raise ValueError(f"forecast must contain {sorted(required)}")
    result = forecast.copy()
    if "forecast_error_std" not in result:
        result["forecast_error_std"] = 0.0
    demand = result["forecast_quantity"].astype(float).clip(lower=0)
    periods = result.get("forecast_months", pd.Series(1, index=result.index)).astype(float).clip(lower=1)
    annual_demand = demand * (12.0 / periods)
    holding_cost = result.price.astype(float).clip(lower=0) * holding_rate
    result["eoq"] = np.sqrt(np.divide(2 * annual_demand * ordering_cost, holding_cost,
                                     out=np.zeros(len(result)), where=holding_cost.to_numpy() > 0)).round().astype(int)
    lead_demand = demand * lead_time_months
    result["reorder_point"] = np.ceil(lead_demand + service_level_z * result.forecast_error_std * np.sqrt(lead_time_months)).astype(int)
    result["replenishment_quantity"] = np.maximum(result.eoq, result.reorder_point).astype(int)
    return result


def optimize_budget_portfolio(products: pd.DataFrame, budget: float,
                              profit_column: str = "expected_profit",
                              cost_column: str = "unit_cost") -> pd.DataFrame:
    """Select a profit maximizing set of products using a binary MILP budget."""
    if budget < 0:
        raise ValueError("budget must be nonnegative")
    if not {"sku", profit_column, cost_column}.issubset(products.columns):
        raise ValueError(f"products must contain sku, {profit_column}, and {cost_column}")
    from scipy.optimize import Bounds, LinearConstraint, milp
    frame = products.reset_index(drop=True).copy()
    costs = frame[cost_column].fillna(0).astype(float).clip(lower=0).to_numpy()
    profits = frame[profit_column].fillna(0).astype(float).to_numpy()
    result = milp(c=-profits, integrality=np.ones(len(frame)), bounds=Bounds(0, 1),
                  constraints=LinearConstraint(costs, 0, budget), options={"time_limit": 30})
    frame["selected"] = np.rint(result.x).astype(int) if result.x is not None else 0
    frame["budget_spend"] = frame.selected * costs
    frame.attrs["budget"] = float(budget)
    frame.attrs["solver_status"] = int(result.status)
    return frame[frame.selected.eq(1)].copy().reset_index(drop=True)


def simulate_scenario(forecast: pd.DataFrame, demand_multiplier: float = 1.0,
                      price_multiplier: float = 1.0, margin_multiplier: float = 1.0) -> pd.DataFrame:
    """Apply transparent demand, price and margin assumptions to a forecast."""
    if min(demand_multiplier, price_multiplier, margin_multiplier) < 0:
        raise ValueError("scenario multipliers must be nonnegative")
    result = forecast.copy()
    result["scenario_quantity"] = (result.forecast_quantity * demand_multiplier).round(2)
    result["scenario_price"] = result.price * price_multiplier
    result["scenario_revenue"] = result.scenario_quantity * result.scenario_price
    if "estimated_margin_rate" in result:
        result["scenario_profit"] = result.scenario_revenue * result.estimated_margin_rate * margin_multiplier
    return result


def product_lifecycle(history: pd.DataFrame, recent_periods: int = 3) -> pd.DataFrame:
    """Classify SKU lifecycle from observed monthly demand level and trajectory."""
    required = {"sku", "date", "quantity"}
    if not required.issubset(history.columns):
        raise ValueError(f"history must contain {sorted(required)}")
    data = history.copy()
    data.date = pd.to_datetime(data.date)
    rows = []
    for sku, group in data.groupby("sku"):
        series = group.groupby(group.date.dt.to_period("M")).quantity.sum().tail(max(2, recent_periods))
        first, last = float(series.iloc[0]), float(series.iloc[-1])
        if len(series) < 2 or series.sum() == 0:
            stage = "inactive"
        elif first == 0 and last > 0:
            stage = "introduction"
        elif last > first * 1.2:
            stage = "growth"
        elif last < first * 0.8:
            stage = "decline"
        else:
            stage = "maturity"
        rows.append({"sku": sku, "lifecycle_stage": stage, "recent_demand": last,
                     "demand_change": last - first})
    return pd.DataFrame(rows)
