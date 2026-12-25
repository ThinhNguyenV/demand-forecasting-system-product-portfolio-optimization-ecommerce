"""Automated market analytics: cross-source summaries, trends and anomaly detection."""
from __future__ import annotations

import numpy as np
import pandas as pd


SOURCE_SUMMARY_COLUMNS = [
    "source",
    "sku_count",
    "category_count",
    "observations",
    "mean_price",
    "median_price",
    "min_price",
    "max_price",
    "avg_discount_rate",
    "avg_rating",
    "total_reviews",
    "total_sold",
    "latest_captured_at",
]

CATEGORY_SUMMARY_COLUMNS = [
    "source",
    "category",
    "sku_count",
    "mean_price",
    "median_price",
    "price_iqr",
    "avg_discount_rate",
    "avg_rating",
    "total_reviews",
    "total_sold",
]

ANOMALY_COLUMNS = [
    "source",
    "sku",
    "title",
    "category",
    "captured_at",
    "anomaly_type",
    "severity",
    "metric_name",
    "metric_value",
    "baseline_value",
    "deviation_score",
    "explanation",
]


def _latest_per_sku(features: pd.DataFrame) -> pd.DataFrame:
    if features.empty:
        return features.copy()
    data = features.copy()
    if "captured_at" in data.columns:
        data["captured_at"] = pd.to_datetime(data["captured_at"], utc=True, errors="coerce")
        data = data.sort_values("captured_at")
    keys = [c for c in ["source", "sku"] if c in data.columns]
    if not keys:
        return data
    return data.groupby(keys, sort=False).tail(1).reset_index(drop=True)


def summarize_by_source(features: pd.DataFrame) -> pd.DataFrame:
    """Compute descriptive statistics for each crawled public data source."""
    if features.empty or "source" not in features.columns:
        return pd.DataFrame(columns=SOURCE_SUMMARY_COLUMNS)

    data = features.copy()
    data["captured_at"] = pd.to_datetime(data.get("captured_at"), utc=True, errors="coerce")
    obs_counts = data.groupby("source", sort=False).size().rename("observations")
    latest = _latest_per_sku(data)

    rows: list[dict[str, object]] = []
    for source, group in latest.groupby("source", sort=False):
        prices = pd.to_numeric(group.get("price", 0), errors="coerce").dropna()
        pos_prices = prices[prices > 0]
        discounts = pd.to_numeric(group.get("discount_rate", 0), errors="coerce").dropna()
        ratings = pd.to_numeric(group.get("rating", 0), errors="coerce").dropna()
        pos_ratings = ratings[ratings > 0]
        reviews = pd.to_numeric(group.get("review_count", 0), errors="coerce").fillna(0)
        sold = pd.to_numeric(group.get("sold", 0), errors="coerce").fillna(0)
        categories = group.get("category", pd.Series(dtype=str)).fillna("Unknown").astype(str).nunique()
        latest_ts = group["captured_at"].max() if "captured_at" in group.columns else pd.NaT

        rows.append(
            {
                "source": str(source),
                "sku_count": int(len(group)),
                "category_count": int(categories),
                "observations": int(obs_counts.get(source, len(group))),
                "mean_price": round(float(pos_prices.mean()), 2) if not pos_prices.empty else np.nan,
                "median_price": round(float(pos_prices.median()), 2) if not pos_prices.empty else np.nan,
                "min_price": round(float(pos_prices.min()), 2) if not pos_prices.empty else np.nan,
                "max_price": round(float(pos_prices.max()), 2) if not pos_prices.empty else np.nan,
                "avg_discount_rate": round(float(discounts.mean()), 2) if not discounts.empty else 0.0,
                "avg_rating": round(float(pos_ratings.mean()), 2) if not pos_ratings.empty else np.nan,
                "total_reviews": int(reviews.sum()),
                "total_sold": int(sold.sum()),
                "latest_captured_at": latest_ts.isoformat() if pd.notna(latest_ts) else "",
            }
        )
    return pd.DataFrame(rows, columns=SOURCE_SUMMARY_COLUMNS).sort_values("sku_count", ascending=False).reset_index(drop=True)


def summarize_by_category(features: pd.DataFrame) -> pd.DataFrame:
    """Compute descriptive price, discount and rating summaries per source and category."""
    if features.empty or not {"source", "category"}.issubset(features.columns):
        return pd.DataFrame(columns=CATEGORY_SUMMARY_COLUMNS)

    latest = _latest_per_sku(features)
    rows: list[dict[str, object]] = []
    for (source, category), group in latest.groupby(["source", "category"], sort=False):
        prices = pd.to_numeric(group.get("price", 0), errors="coerce").dropna()
        pos_prices = prices[prices > 0]
        discounts = pd.to_numeric(group.get("discount_rate", 0), errors="coerce").dropna()
        ratings = pd.to_numeric(group.get("rating", 0), errors="coerce").dropna()
        pos_ratings = ratings[ratings > 0]
        reviews = pd.to_numeric(group.get("review_count", 0), errors="coerce").fillna(0)
        sold = pd.to_numeric(group.get("sold", 0), errors="coerce").fillna(0)
        iqr = float(pos_prices.quantile(0.75) - pos_prices.quantile(0.25)) if len(pos_prices) >= 2 else 0.0

        rows.append(
            {
                "source": str(source),
                "category": str(category),
                "sku_count": int(len(group)),
                "mean_price": round(float(pos_prices.mean()), 2) if not pos_prices.empty else np.nan,
                "median_price": round(float(pos_prices.median()), 2) if not pos_prices.empty else np.nan,
                "price_iqr": round(iqr, 2),
                "avg_discount_rate": round(float(discounts.mean()), 2) if not discounts.empty else 0.0,
                "avg_rating": round(float(pos_ratings.mean()), 2) if not pos_ratings.empty else np.nan,
                "total_reviews": int(reviews.sum()),
                "total_sold": int(sold.sum()),
            }
        )
    return pd.DataFrame(rows, columns=CATEGORY_SUMMARY_COLUMNS).sort_values(["source", "sku_count"], ascending=[True, False]).reset_index(drop=True)


def detect_market_anomalies(
    features: pd.DataFrame,
    price_z_threshold: float = 2.5,
    price_change_threshold: float = 0.20,
    velocity_ratio_threshold: float = 2.5,
) -> pd.DataFrame:
    """Detect cross-sectional price outliers and temporal price/demand shifts.

    Checks performed:
    1. Cross-sectional price outliers within each (source, category) using robust
       modified z-score (median + MAD, falling back to IQR when MAD == 0).
    2. Temporal price shock (>= price_change_threshold drop or spike between consecutive snapshots).
    3. Temporal demand velocity surge (latest daily_demand_proxy >= velocity_ratio_threshold * prior median).
    """
    if features.empty or not {"source", "sku", "price"}.issubset(features.columns):
        return pd.DataFrame(columns=ANOMALY_COLUMNS)

    data = features.copy()
    data["captured_at"] = pd.to_datetime(data.get("captured_at"), utc=True, errors="coerce")
    data["price"] = pd.to_numeric(data["price"], errors="coerce")
    latest = _latest_per_sku(data)

    anomalies: list[dict[str, object]] = []

    # 1. Cross-sectional price outliers within (source, category)
    if "category" in latest.columns:
        for (source, category), group in latest.groupby(["source", "category"], sort=False):
            valid = group[group["price"].notna() & (group["price"] > 0)]
            if len(valid) < 4:
                continue
            median = float(valid["price"].median())
            mad = float((valid["price"] - median).abs().median())
            scale = 1.4826 * mad
            if scale <= 1e-9:
                iqr = float(valid["price"].quantile(0.75) - valid["price"].quantile(0.25))
                scale = iqr / 1.349 if iqr > 1e-9 else 0.0
            if scale <= 1e-9:
                continue

            for _, row in valid.iterrows():
                z_score = float((row["price"] - median) / scale)
                if abs(z_score) >= price_z_threshold:
                    direction = "high" if z_score > 0 else "low"
                    anomalies.append(
                        {
                            "source": str(source),
                            "sku": str(row["sku"]),
                            "title": str(row.get("title", "")),
                            "category": str(category),
                            "captured_at": row["captured_at"].isoformat() if pd.notna(row["captured_at"]) else "",
                            "anomaly_type": f"price_outlier_{direction}",
                            "severity": "high" if abs(z_score) >= price_z_threshold * 1.5 else "medium",
                            "metric_name": "price",
                            "metric_value": round(float(row["price"]), 2),
                            "baseline_value": round(median, 2),
                            "deviation_score": round(z_score, 2),
                            "explanation": (
                                f"Price {row['price']:,.2f} is {abs(z_score):.1f}σ "
                                f"{'above' if z_score > 0 else 'below'} category median ({median:,.2f})."
                            ),
                        }
                    )

    # 2 & 3. Temporal price shifts and demand velocity spikes across snapshots
    for (source, sku), group in data.sort_values("captured_at").groupby(["source", "sku"], sort=False):
        if len(group) < 2:
            continue
        prev = group.iloc[-2]
        curr = group.iloc[-1]
        prev_price = float(prev["price"]) if pd.notna(prev["price"]) else 0.0
        curr_price = float(curr["price"]) if pd.notna(curr["price"]) else 0.0
        if prev_price > 0 and curr_price > 0:
            pct_change = (curr_price - prev_price) / prev_price
            if abs(pct_change) >= price_change_threshold:
                direction = "spike" if pct_change > 0 else "drop"
                anomalies.append(
                    {
                        "source": str(source),
                        "sku": str(sku),
                        "title": str(curr.get("title", "")),
                        "category": str(curr.get("category", "Unknown")),
                        "captured_at": curr["captured_at"].isoformat() if pd.notna(curr["captured_at"]) else "",
                        "anomaly_type": f"price_{direction}",
                        "severity": "high" if abs(pct_change) >= price_change_threshold * 2 else "medium",
                        "metric_name": "price_change_pct",
                        "metric_value": round(pct_change * 100.0, 2),
                        "baseline_value": round(prev_price, 2),
                        "deviation_score": round(pct_change * 100.0, 2),
                        "explanation": (
                            f"Price moved {pct_change:+.1%} from {prev_price:,.2f} to {curr_price:,.2f}."
                        ),
                    }
                )

        if "daily_demand_proxy" in group.columns and curr.get("demand_signal_type") in {"sales_based", "review_based_proxy"}:
            prior_rates = pd.to_numeric(group.iloc[:-1]["daily_demand_proxy"], errors="coerce").dropna()
            curr_rate = pd.to_numeric(curr.get("daily_demand_proxy"), errors="coerce")
            if not prior_rates.empty and pd.notna(curr_rate) and curr_rate > 0:
                baseline_rate = float(prior_rates.median())
                if baseline_rate > 0:
                    ratio = float(curr_rate / baseline_rate)
                    if ratio >= velocity_ratio_threshold:
                        anomalies.append(
                            {
                                "source": str(source),
                                "sku": str(sku),
                                "title": str(curr.get("title", "")),
                                "category": str(curr.get("category", "Unknown")),
                                "captured_at": curr["captured_at"].isoformat() if pd.notna(curr["captured_at"]) else "",
                                "anomaly_type": "demand_velocity_surge",
                                "severity": "high" if ratio >= velocity_ratio_threshold * 1.5 else "medium",
                                "metric_name": "daily_demand_proxy",
                                "metric_value": round(float(curr_rate), 3),
                                "baseline_value": round(baseline_rate, 3),
                                "deviation_score": round(ratio, 2),
                                "explanation": (
                                    f"Demand velocity surged {ratio:.1f}x ({curr_rate:.2f}/day vs baseline {baseline_rate:.2f}/day)."
                                ),
                            }
                        )

    if not anomalies:
        return pd.DataFrame(columns=ANOMALY_COLUMNS)
    frame = pd.DataFrame(anomalies, columns=ANOMALY_COLUMNS)
    severity_rank = {"high": 0, "medium": 1, "low": 2}
    frame["_sev"] = frame["severity"].map(severity_rank).fillna(3)
    return frame.sort_values(["_sev", "deviation_score"], ascending=[True, False]).drop(columns=["_sev"]).reset_index(drop=True)
