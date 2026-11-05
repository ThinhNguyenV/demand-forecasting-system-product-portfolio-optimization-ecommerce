"""Feature engineering, market-demand proxy forecasts and snapshot evaluation."""
from __future__ import annotations

import numpy as np
import pandas as pd


def build_market_features(snapshots: pd.DataFrame, review_to_sale_factor: float = 20.0,
                          initial_lookback_days: float = 30.0) -> pd.DataFrame:
    """Build per-observation daily demand proxies from cumulative counters.

    Priority is incremental sold count, then incremental reviews scaled by an
    explicit factor. If neither counter is usable, a relative catalog signal
    (market score / 100) is emitted and identified as such.
    """
    required = {"sku", "source", "captured_at", "price", "sold", "review_count"}
    missing = required.difference(snapshots.columns)
    if missing:
        raise ValueError(f"Market snapshots missing columns: {sorted(missing)}")
    if review_to_sale_factor < 0 or initial_lookback_days <= 0:
        raise ValueError("review_to_sale_factor must be nonnegative and initial_lookback_days positive")
    data = snapshots.copy().reset_index(drop=True)
    data["captured_at"] = pd.to_datetime(data["captured_at"], utc=True)
    data["sold"] = pd.to_numeric(data["sold"], errors="coerce").fillna(0).clip(lower=0)
    data["review_count"] = pd.to_numeric(data["review_count"], errors="coerce").fillna(0).clip(lower=0)
    # Derive relative scores within each capture, never from the complete
    # snapshot history where future market composition could alter the past.
    score = pd.Series(index=data.index, dtype=float)
    for _, indices in data.groupby(["source", "captured_at"], sort=False).groups.items():
        score.loc[indices] = _cross_sectional_score(data.loc[indices])
    data["market_demand_score"] = score.fillna(0)

    output = []
    for (source, sku), group in data.sort_values("captured_at").groupby(["source", "sku"], sort=False):
        group = group.sort_values("captured_at").reset_index(drop=True).copy()
        sold_delta = group.sold.diff()
        review_delta = group.review_count.diff()
        elapsed = group.captured_at.diff().dt.total_seconds().div(86400)
        first = np.arange(len(group)) == 0
        sold_signal = sold_delta.clip(lower=0).div(elapsed.replace(0, np.nan))
        review_signal = review_delta.clip(lower=0).mul(review_to_sale_factor).div(elapsed.replace(0, np.nan))
        initial_sold = group.sold.div(initial_lookback_days)
        initial_reviews = group.review_count.mul(review_to_sale_factor).div(initial_lookback_days)
        score_signal = group.market_demand_score.div(100.0)

        values = []
        methods = []
        for idx, row in group.iterrows():
            if first[group.index.get_loc(idx)]:
                if row.sold > 0:
                    values.append(float(initial_sold.loc[idx])); methods.append("initial_sold_30d_proxy")
                elif row.review_count > 0:
                    values.append(float(initial_reviews.loc[idx])); methods.append("initial_reviews_proxy")
                else:
                    values.append(float(score_signal.loc[idx])); methods.append("relative_market_index")
            elif pd.notna(sold_signal.loc[idx]) and group.sold.diff().loc[idx] > 0:
                values.append(float(sold_signal.loc[idx])); methods.append("sold_increment")
            elif pd.notna(review_signal.loc[idx]) and group.review_count.diff().loc[idx] > 0:
                values.append(float(review_signal.loc[idx])); methods.append("review_increment_proxy")
            elif row.sold > 0 or group.sold.shift(1).loc[idx] > 0:
                values.append(0.0); methods.append("sold_counter_no_increase")
            elif row.review_count > 0 or group.review_count.shift(1).loc[idx] > 0:
                values.append(0.0); methods.append("review_counter_no_increase")
            else:
                values.append(float(score_signal.loc[idx])); methods.append("relative_market_index")
        group["daily_demand_proxy"] = values
        group["demand_signal_method"] = methods
        group["interval_days"] = elapsed.fillna(initial_lookback_days).clip(lower=1)
        output.append(group)
    if not output:
        return pd.DataFrame()
    return pd.concat(output, ignore_index=True)


def forecast_market_demand(features: pd.DataFrame,
                           horizons: tuple[int, ...] = (7, 30, 90)) -> pd.DataFrame:
    """Forecast demand proxy for each source/SKU using only its past snapshots."""
    required = {"sku", "source", "captured_at", "daily_demand_proxy", "price"}
    missing = required.difference(features.columns)
    if missing:
        raise ValueError(f"Market features missing columns: {sorted(missing)}")
    if not horizons or any(day <= 0 for day in horizons):
        raise ValueError("horizons must contain positive day counts")
    rows = []
    for (source, sku), group in features.sort_values("captured_at").groupby(["source", "sku"], sort=False):
        group = group.sort_values("captured_at")
        rates = pd.to_numeric(group.daily_demand_proxy, errors="coerce").dropna().clip(lower=0).to_numpy()
        if not len(rates):
            continue
        recent = rates[-3:]
        weights = np.arange(1, len(recent) + 1, dtype=float)
        daily = float(np.average(recent, weights=weights))
        variability = float(np.std(rates, ddof=1)) if len(rates) > 1 else max(daily * 0.5, 0.5)
        cv = variability / max(daily, 1e-9)
        confidence = float(np.clip((len(rates) / 5.0) * (1.0 / (1.0 + cv)), 0.05, 0.95))
        latest = group.iloc[-1]
        item = {
            "source": source, "sku": sku, "title": latest.get("title", ""),
            "category": latest.get("category", "Unknown"), "captured_at": latest.captured_at,
            "price": float(latest.price), "daily_demand_proxy": daily,
            "demand_proxy_method": latest.get("demand_signal_method", "relative_market_index"),
            "snapshot_observations": int(len(rates)), "confidence_score": round(confidence, 4),
        }
        for column in ["brand", "seller", "rating", "review_count", "sold", "discount_rate",
                       "product_url", "is_official_store"]:
            if column in latest.index:
                item[column] = latest[column]
        for days in horizons:
            point = daily * days
            sigma = variability * np.sqrt(days)
            item[f"forecast_{days}d_p10"] = max(0.0, point - 1.2816 * sigma)
            item[f"forecast_{days}d_p50"] = point
            item[f"forecast_{days}d_p90"] = point + 1.2816 * sigma
        item["forecast_30d_revenue_proxy"] = item.get("forecast_30d_p50", daily * 30) * item["price"]
        rows.append(item)
    return pd.DataFrame(rows)


def evaluate_market_forecasts(features: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Walk-forward evaluation against the next observed snapshot interval."""
    details = []
    for (source, sku), group in features.sort_values("captured_at").groupby(["source", "sku"], sort=False):
        group = group.sort_values("captured_at").reset_index(drop=True)
        for idx in range(1, len(group)):
            prior = group.iloc[:idx]
            actual_row = group.iloc[idx]
            days = max(float(actual_row.interval_days), 1.0)
            rates = prior.daily_demand_proxy.to_numpy(dtype=float)
            recent = rates[-3:]
            weights = np.arange(1, len(recent) + 1, dtype=float)
            predicted = float(np.average(recent, weights=weights)) * days
            actual = float(actual_row.daily_demand_proxy) * days
            details.append({"source": source, "sku": sku, "origin": prior.iloc[-1].captured_at,
                            "target": actual_row.captured_at, "horizon_days": days,
                            "actual_demand_proxy": actual, "predicted_demand_proxy": predicted,
                            "absolute_error": abs(predicted - actual),
                            "error": predicted - actual})
    detail_columns = ["source", "sku", "origin", "target", "horizon_days",
                      "actual_demand_proxy", "predicted_demand_proxy", "absolute_error", "error"]
    detail_frame = pd.DataFrame(details, columns=detail_columns)
    if detail_frame.empty:
        return detail_frame, pd.DataFrame([{"status": "insufficient_snapshots", "observations": 0,
                                            "mae": np.nan, "wape": np.nan, "bias": np.nan}])
    actual_sum = float(detail_frame.actual_demand_proxy.sum())
    metrics = pd.DataFrame([{"status": "evaluated", "observations": len(detail_frame),
                             "sku_count": detail_frame.sku.nunique(),
                             "mae": float(detail_frame.absolute_error.mean()),
                             "wape": float(detail_frame.absolute_error.sum() / actual_sum) if actual_sum else 0.0,
                             "bias": float(detail_frame.error.mean())}])
    return detail_frame, metrics


def rank_market_portfolio(forecasts: pd.DataFrame) -> pd.DataFrame:
    """Rank market opportunities using forecast demand, revenue proxy and trust."""
    if forecasts.empty:
        return forecasts.copy()
    data = forecasts.copy()
    demand = data["forecast_30d_p50"]
    revenue = data["forecast_30d_revenue_proxy"]
    rating = pd.to_numeric(data.get("rating", 0), errors="coerce")
    if not isinstance(rating, pd.Series):
        rating = pd.Series(float(rating), index=data.index)
    data["market_portfolio_score"] = (
        0.45 * revenue.rank(pct=True)
        + 0.30 * demand.rank(pct=True)
        + 0.15 * (rating.clip(0, 5) / 5)
        + 0.10 * data.confidence_score
    ).round(4)
    data["market_rank"] = data.market_portfolio_score.rank(method="first", ascending=False).astype(int)
    data["portfolio_score"] = data["market_portfolio_score"]
    data["recommendation"] = np.select(
        [data.confidence_score.lt(0.25), data.forecast_30d_p50.gt(0)],
        ["Collect more snapshots before scaling", "Prioritize market validation"],
        default="Monitor market signal",
    )
    return data.sort_values(["market_rank", "forecast_30d_revenue_proxy"], ascending=[True, False]).reset_index(drop=True)


def _cross_sectional_score(data: pd.DataFrame) -> pd.Series:
    sold = pd.to_numeric(data.get("sold", 0), errors="coerce").fillna(0)
    reviews = pd.to_numeric(data.get("review_count", 0), errors="coerce").fillna(0)
    rating_values = data["rating"] if "rating" in data else pd.Series(0.0, index=data.index)
    ratings = pd.to_numeric(rating_values, errors="coerce").fillna(0).clip(0, 5) / 5
    return (0.50 * sold.rank(pct=True) + 0.30 * reviews.rank(pct=True) + 0.20 * ratings) * 100
