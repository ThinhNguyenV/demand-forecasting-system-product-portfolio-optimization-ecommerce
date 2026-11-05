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
    data["captured_at"] = pd.to_datetime(data["captured_at"], utc=True, errors="coerce")
    if data.captured_at.isna().any():
        raise ValueError("Market snapshots contain invalid captured_at timestamps")
    if (data.captured_at > pd.Timestamp.now(tz="UTC") + pd.Timedelta(minutes=5)).any():
        raise ValueError("Market snapshots contain future captured_at timestamps")
    if data.duplicated(["source", "sku", "captured_at"]).any():
        data = data.drop_duplicates(["source", "sku", "captured_at"], keep="last")
    invalid_identity = (
        data.get("title", pd.Series("", index=data.index)).fillna("").astype(str).str.strip().eq("")
        & data.get("product_url", pd.Series("", index=data.index)).fillna("").astype(str).str.strip().eq("")
        & data["sku"].astype(str).str.fullmatch(r"[0-9a-f]{20}", na=False)
    )
    data = data.loc[~invalid_identity].copy()
    data["sold"] = pd.to_numeric(data["sold"], errors="coerce").fillna(0).clip(lower=0)
    data["review_count"] = pd.to_numeric(data["review_count"], errors="coerce").fillna(0).clip(lower=0)
    # Derive relative scores within each capture, never from the complete
    # snapshot history where future market composition could alter the past.
    score = pd.Series(index=data.index, dtype=float)
    for _, indices in data.groupby(["source", "captured_at"], sort=False).groups.items():
        score.loc[indices] = _cross_sectional_score(data.loc[indices])
    data["market_demand_score"] = score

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
                elif pd.notna(score_signal.loc[idx]):
                    values.append(float(score_signal.loc[idx])); methods.append("relative_market_index")
                else:
                    values.append(np.nan); methods.append("no_demand_signal")
            elif pd.notna(sold_signal.loc[idx]) and group.sold.diff().loc[idx] > 0:
                values.append(float(sold_signal.loc[idx])); methods.append("sold_increment")
            elif pd.notna(review_signal.loc[idx]) and group.review_count.diff().loc[idx] > 0:
                values.append(float(review_signal.loc[idx])); methods.append("review_increment_proxy")
            elif row.sold > 0 or group.sold.shift(1).loc[idx] > 0:
                values.append(0.0); methods.append("sold_counter_no_increase")
            elif row.review_count > 0 or group.review_count.shift(1).loc[idx] > 0:
                values.append(0.0); methods.append("review_counter_no_increase")
            elif pd.notna(score_signal.loc[idx]):
                values.append(float(score_signal.loc[idx])); methods.append("relative_market_index")
            else:
                values.append(np.nan); methods.append("no_demand_signal")
        group["daily_demand_proxy"] = values
        group["demand_signal_method"] = methods
        signal_types = []
        for method in methods:
            if method.startswith("sold") or method == "initial_sold_30d_proxy":
                signal_types.append("sales_based")
            elif method.startswith("review") or method == "initial_reviews_proxy":
                signal_types.append("review_based_proxy")
            elif method == "no_demand_signal":
                signal_types.append("no_demand_signal")
            else:
                signal_types.append("relative_market_index")
        group["demand_signal_type"] = signal_types
        # Preserve actual elapsed time (including sub-day intervals); only the
        # first observation uses the documented lookback assumption.
        group["interval_days"] = elapsed.where(elapsed.notna(), initial_lookback_days)
        output.append(group)
    if not output:
        for name, dtype in [("market_demand_score", float), ("daily_demand_proxy", float),
                            ("demand_signal_method", object), ("demand_signal_type", object),
                            ("interval_days", float)]:
            data[name] = pd.Series(dtype=dtype)
        return data
    return pd.concat(output, ignore_index=True)


def market_data_quality_report(snapshots: pd.DataFrame, min_interval_days: float = 1.0) -> pd.DataFrame:
    """Summarize identity, completeness and temporal quality of market history."""
    columns = ["check", "count", "rate", "severity"]
    if snapshots.empty:
        return pd.DataFrame([
            {"check": "empty_history", "count": 1, "rate": 1.0, "severity": "warning"}
        ], columns=columns)
    data = snapshots.copy()
    has_timestamps = "captured_at" in data.columns
    timestamp = pd.to_datetime(data.get("captured_at", pd.Series(pd.NaT, index=data.index)), utc=True, errors="coerce")
    missing_identity = (
        data.get("title", pd.Series("", index=data.index)).fillna("").astype(str).str.strip().eq("")
        & data.get("product_url", pd.Series("", index=data.index)).fillna("").astype(str).str.strip().eq("")
    )
    duplicate_keys = [c for c in ["source", "sku", "captured_at"] if c in data]
    duplicate = data.duplicated(duplicate_keys, keep=False) if duplicate_keys else pd.Series(False, index=data.index)
    product_keys = [c for c in ["source", "sku"] if c in data]
    rows = [
        ("observations", len(data), 1.0, "info"),
        ("unique_products", data[product_keys].drop_duplicates().shape[0] if product_keys else 0, 1.0, "info"),
        ("duplicate_product_in_snapshot", int(duplicate.sum()), float(duplicate.mean()), "warning"),
        ("missing_product_identity", int(missing_identity.sum()), float(missing_identity.mean()), "warning"),
    ]
    if has_timestamps:
        rows.append(("invalid_timestamp", int(timestamp.isna().sum()), float(timestamp.isna().mean()), "error"))
    for field in ["price", "sold", "review_count", "rating", "discount_rate"]:
        if field in data:
            values = pd.to_numeric(data[field], errors="coerce")
            missing = values.isna() | values.eq(0)
            rows.append((f"missing_or_zero_{field}", int(missing.sum()), float(missing.mean()), "warning"))
    valid = data.assign(_captured_at=timestamp).dropna(subset=["_captured_at"])
    future = timestamp.gt(pd.Timestamp.now(tz="UTC") + pd.Timedelta(minutes=5)) if has_timestamps else pd.Series(False, index=data.index)
    if has_timestamps:
        rows.append(("future_timestamp", int(future.sum()), float(future.mean()), "error"))
    close_pairs = 0
    if {"source", "sku"}.issubset(valid.columns):
        for _, group in valid.sort_values("_captured_at").groupby(["source", "sku"], sort=False):
            gaps = group["_captured_at"].diff().dt.total_seconds().div(86400)
            close_pairs += int((gaps.gt(0) & gaps.lt(min_interval_days)).sum())
    rows.append(("snapshot_intervals_below_minimum", close_pairs, close_pairs / max(len(data), 1), "warning"))
    return pd.DataFrame(rows, columns=columns)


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
        latest = group.iloc[-1]
        signal_type = latest.get("demand_signal_type", "relative_market_index")
        basis_group = group[group.get("demand_signal_type", pd.Series("relative_market_index", index=group.index)) == signal_type]
        rates = pd.to_numeric(basis_group.daily_demand_proxy, errors="coerce").dropna().clip(lower=0).to_numpy()
        if not len(rates):
            continue
        recent = rates[-3:]
        weights = np.arange(1, len(recent) + 1, dtype=float)
        daily = float(np.average(recent, weights=weights))
        variability = float(np.std(rates, ddof=1)) if len(rates) > 1 else max(daily * 0.5, 0.5)
        cv = variability / max(daily, 1e-9)
        confidence = float(np.clip((len(rates) / 5.0) * (1.0 / (1.0 + cv)), 0.05, 0.95))
        if signal_type != "sales_based":
            lifecycle, growth_rate = "Insufficient sales signal", np.nan
        elif len(rates) < 3:
            lifecycle, growth_rate = "New", np.nan
        else:
            recent_level = float(np.mean(rates[-3:]))
            baseline = float(np.mean(rates[:-3])) if len(rates) > 3 else float(rates[0])
            growth_rate = (recent_level - baseline) / max(abs(baseline), 1e-9)
            lifecycle = "Dormant" if recent_level <= 0 else (
                "Growing" if growth_rate > 0.10 else "Declining" if growth_rate < -0.10 else "Stable"
            )
        unit = "estimated_units_per_day" if signal_type == "sales_based" else (
            "review_scaled_proxy_per_day" if signal_type == "review_based_proxy" else "relative_index_score"
        )
        is_relative_index = signal_type == "relative_market_index"
        item = {
            "source": source, "sku": sku, "title": latest.get("title", ""),
            "category": latest.get("category", "Unknown"), "captured_at": latest.captured_at,
            "price": float(latest.price), "daily_demand_proxy": np.nan if is_relative_index else daily,
            "current_market_index": float(latest.get("market_demand_score", np.nan)) if is_relative_index else np.nan,
            "demand_proxy_method": latest.get("demand_signal_method", "relative_market_index"),
            "demand_signal_type": signal_type, "forecast_basis": signal_type, "forecast_unit": unit,
            "lifecycle_status": lifecycle, "sales_velocity_growth_rate": growth_rate,
            "snapshot_observations": int(len(rates)), "confidence_score": round(confidence, 4),
        }
        for column in ["brand", "seller", "rating", "review_count", "sold", "discount_rate",
                       "product_url", "is_official_store"]:
            if column in latest.index:
                item[column] = latest[column]
        for days in horizons:
            if is_relative_index:
                item[f"forecast_{days}d_p10"] = np.nan
                item[f"forecast_{days}d_p50"] = np.nan
                item[f"forecast_{days}d_p90"] = np.nan
            else:
                point = daily * days
                sigma = variability * np.sqrt(days)
                item[f"forecast_{days}d_p10"] = max(0.0, point - 1.2816 * sigma)
                item[f"forecast_{days}d_p50"] = point
                item[f"forecast_{days}d_p90"] = point + 1.2816 * sigma
        # A relative index or review-derived proxy has no unit basis for money.
        item["forecast_30d_revenue_proxy"] = (
            item.get("forecast_30d_p50", daily * 30) * item["price"]
            if signal_type == "sales_based" else np.nan
        )
        rows.append(item)
    return pd.DataFrame(rows)


def evaluate_market_forecasts(features: pd.DataFrame, min_interval_days: float = 1.0) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Evaluate walk-forward pairs only when their real interval is long enough."""
    if min_interval_days < 0:
        raise ValueError("min_interval_days must be nonnegative")
    details = []
    skipped_short = 0
    for (source, sku), group in features.sort_values("captured_at").groupby(["source", "sku"], sort=False):
        group = group.sort_values("captured_at").reset_index(drop=True)
        for idx in range(1, len(group)):
            prior = group.iloc[:idx]
            actual_row = group.iloc[idx]
            signal_type = actual_row.get("demand_signal_type", "relative_market_index")
            if signal_type == "no_demand_signal":
                continue
            days = float(actual_row.interval_days)
            if not np.isfinite(days) or days <= 0 or days < min_interval_days:
                skipped_short += 1
                continue
            prior = prior[prior.get("demand_signal_type", pd.Series("relative_market_index", index=prior.index)) == signal_type]
            if prior.empty:
                continue
            rates = prior.daily_demand_proxy.to_numpy(dtype=float)
            recent = rates[-3:]
            weights = np.arange(1, len(recent) + 1, dtype=float)
            predicted = float(np.average(recent, weights=weights))
            actual = float(actual_row.daily_demand_proxy)
            if signal_type != "relative_market_index":
                predicted *= days
                actual *= days
            details.append({"source": source, "sku": sku, "origin": group.iloc[idx - 1].captured_at,
                            "target": actual_row.captured_at, "horizon_days": days,
                            "actual_demand_proxy": actual, "predicted_demand_proxy": predicted,
                            "absolute_error": abs(predicted - actual),
                            "error": predicted - actual, "demand_signal_type": signal_type,
                            "evaluation_unit": "relative_index_score" if signal_type == "relative_market_index" else "proxy_units"})
    detail_columns = ["source", "sku", "origin", "target", "horizon_days",
                      "actual_demand_proxy", "predicted_demand_proxy", "absolute_error", "error",
                      "demand_signal_type", "evaluation_unit"]
    detail_frame = pd.DataFrame(details, columns=detail_columns)
    latest = features.sort_values("captured_at").groupby(["source", "sku"], sort=False).tail(1) if not features.empty else features
    coverage = latest.get("demand_signal_type", pd.Series(dtype=str)).value_counts()
    total_skus = len(latest)
    base = {"sku_count": total_skus,
            "sales_based_sku_count": int(coverage.get("sales_based", 0)),
            "sales_based_coverage": float(coverage.get("sales_based", 0) / total_skus) if total_skus else 0.0,
            "review_proxy_sku_count": int(coverage.get("review_based_proxy", 0)),
            "relative_index_sku_count": int(coverage.get("relative_market_index", 0)),
            "no_demand_signal_sku_count": int(coverage.get("no_demand_signal", 0)),
            "skipped_short_intervals": skipped_short}

    def summarize(frame: pd.DataFrame, scope: str, sku: str = "") -> dict:
        n = len(frame)
        actual_sum = float(frame.actual_demand_proxy.sum()) if n else 0.0
        return {**base, "scope": scope, "sku": sku,
                "status": "evaluated" if n else (
                    "no_demand_signal" if base["no_demand_signal_sku_count"] == base["sku_count"] and total_skus
                    else "intervals_too_close" if skipped_short else "insufficient_snapshots"
                ),
                "observations": n, "cycle_count": n,
                "mae": float(frame.absolute_error.mean()) if n else np.nan,
                "wape": float(frame.absolute_error.sum() / actual_sum) if n and actual_sum else (0.0 if n else np.nan),
                "bias": float(frame.error.mean()) if n else np.nan}

    metrics = [summarize(detail_frame, "overall")]
    if not detail_frame.empty:
        metrics.extend(summarize(frame, "sku", str(sku)) for sku, frame in detail_frame.groupby("sku", sort=False))
    metrics = pd.DataFrame(metrics)
    return detail_frame, metrics


def rank_market_portfolio(forecasts: pd.DataFrame) -> pd.DataFrame:
    """Rank market opportunities using forecast demand, revenue proxy and trust."""
    if forecasts.empty:
        return forecasts.copy()
    data = forecasts.copy()
    revenue = data["forecast_30d_revenue_proxy"]
    demand_score = pd.Series(0.0, index=data.index)
    signal_types = data.get("demand_signal_type", pd.Series("sales_based", index=data.index))
    for signal_type, indices in signal_types.groupby(signal_types).groups.items():
        column = "current_market_index" if signal_type == "relative_market_index" else "forecast_30d_p50"
        if column in data:
            demand_score.loc[indices] = pd.to_numeric(data.loc[indices, column], errors="coerce").rank(pct=True).fillna(0)
    rating = pd.to_numeric(data.get("rating", 0), errors="coerce")
    if not isinstance(rating, pd.Series):
        rating = pd.Series(float(rating), index=data.index)
    data["market_portfolio_score"] = (
        0.45 * revenue.rank(pct=True).fillna(0)
        + 0.30 * demand_score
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
    components = []
    if sold.gt(0).any():
        components.append((0.50, sold.rank(pct=True)))
    if reviews.gt(0).any():
        components.append((0.30, reviews.rank(pct=True)))
    if components and ratings.gt(0).any():
        components.append((0.20, ratings))
    if not components:
        return pd.Series(np.nan, index=data.index, dtype=float)
    total_weight = sum(weight for weight, _ in components)
    score = sum(weight * values for weight, values in components) / total_weight
    return score * 100
