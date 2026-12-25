"""Automated Markdown and JSON report generation after market crawl/analysis."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd


def generate_market_auto_report(
    source_summary: pd.DataFrame,
    category_summary: pd.DataFrame,
    anomalies: pd.DataFrame,
    forecasts: pd.DataFrame,
    portfolio: pd.DataFrame,
    metrics: pd.DataFrame,
    report_path: str | Path,
    summary_json_path: str | Path | None = None,
    crawl_runs: list[dict[str, Any]] | None = None,
) -> tuple[Path, dict[str, Any]]:
    """Write an executive Markdown report and structured JSON summary."""
    generated_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    eval_row = metrics.iloc[0].to_dict() if not metrics.empty else {}
    eval_status = str(eval_row.get("status", "insufficient_snapshots"))

    total_skus = int(source_summary["sku_count"].sum()) if not source_summary.empty else 0
    total_sources = int(len(source_summary)) if not source_summary.empty else 0
    total_anomalies = int(len(anomalies)) if not anomalies.empty else 0
    high_anomalies = int((anomalies["severity"] == "high").sum()) if not anomalies.empty and "severity" in anomalies.columns else 0

    summary_payload: dict[str, Any] = {
        "generated_at_utc": generated_at,
        "total_sources": total_sources,
        "total_tracked_skus": total_skus,
        "forecast_rows": int(len(forecasts)),
        "portfolio_rows": int(len(portfolio)),
        "anomaly_count": total_anomalies,
        "high_severity_anomalies": high_anomalies,
        "evaluation_status": eval_status,
        "evaluation_mae": _safe_float(eval_row.get("mae")),
        "evaluation_wape": _safe_float(eval_row.get("wape")),
        "crawl_runs": crawl_runs or [],
    }

    lines: list[str] = [
        "# Automated Public Market Intelligence Report",
        "",
        f"- **Generated at:** {generated_at}",
        f"- **Tracked sources:** {total_sources}",
        f"- **Tracked unique SKUs:** {total_skus:,}",
        f"- **Forecasted SKUs:** {len(forecasts):,}",
        f"- **Detected anomalies:** {total_anomalies:,} ({high_anomalies:,} high severity)",
        f"- **Walk-forward evaluation status:** `{eval_status}`",
    ]
    if eval_status == "evaluated":
        mae = _safe_float(eval_row.get("mae"))
        wape = _safe_float(eval_row.get("wape"))
        if mae is not None and wape is not None:
            lines.append(f"- **Backtest accuracy:** MAE = `{mae:,.2f}`, WAPE = `{wape:.1%}`")

    if crawl_runs:
        lines.extend(["", "## 1. Latest Crawl Run Status", ""])
        lines.append("| Source | Adapter | Status | Rows | Duration (s) | Note |")
        lines.append("| :--- | :--- | :---: | ---: | ---: | :--- |")
        for run in crawl_runs:
            lines.append(
                f"| {run.get('source_name', run.get('source_id', ''))} "
                f"| `{run.get('adapter', '')}` "
                f"| `{run.get('status', '')}` "
                f"| {int(run.get('rows_crawled', 0)):,} "
                f"| {float(run.get('duration_seconds', 0.0)):.2f} "
                f"| {str(run.get('error', '') or 'OK')[:100]} |"
            )

    lines.extend(["", "## 2. Cross-Source Market Summary", ""])
    if not source_summary.empty:
        lines.append("| Source | SKUs | Categories | Median Price | Avg Discount (%) | Avg Rating | Total Reviews | Total Sold |")
        lines.append("| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |")
        for _, row in source_summary.iterrows():
            lines.append(
                f"| {row['source']} "
                f"| {int(row['sku_count']):,} "
                f"| {int(row['category_count']):,} "
                f"| {_fmt_num(row['median_price'])} "
                f"| {_fmt_num(row['avg_discount_rate'])} "
                f"| {_fmt_num(row['avg_rating'])} "
                f"| {int(row['total_reviews']):,} "
                f"| {int(row['total_sold']):,} |"
            )
    else:
        lines.append("_No source summary available yet._")

    lines.extend(["", "## 3. Top Portfolio Opportunities", ""])
    if not portfolio.empty:
        top_items = portfolio.head(10)
        lines.append("| Rank | Source | Title | Category | Price | 30d Forecast P50 | Score | Recommendation |")
        lines.append("| :---: | :--- | :--- | :--- | ---: | ---: | ---: | :--- |")
        for _, row in top_items.iterrows():
            title = str(row.get("title", ""))[:48].replace("|", "/")
            lines.append(
                f"| {int(row.get('market_rank', 0))} "
                f"| {row.get('source', '')} "
                f"| {title} "
                f"| {row.get('category', '')} "
                f"| {_fmt_num(row.get('price'))} "
                f"| {_fmt_num(row.get('forecast_30d_p50'))} "
                f"| {_fmt_num(row.get('market_portfolio_score'))} "
                f"| {row.get('recommendation', '')} |"
            )
    else:
        lines.append("_No ranked portfolio opportunities yet._")

    lines.extend(["", "## 4. Detected Price & Demand Anomalies", ""])
    if not anomalies.empty:
        top_anomalies = anomalies.head(15)
        lines.append("| Severity | Type | Source | Title | Explanation |")
        lines.append("| :---: | :--- | :--- | :--- | :--- |")
        for _, row in top_anomalies.iterrows():
            title = str(row.get("title", ""))[:42].replace("|", "/")
            explanation = str(row.get("explanation", "")).replace("|", "/")
            lines.append(
                f"| `{row['severity']}` "
                f"| `{row['anomaly_type']}` "
                f"| {row['source']} "
                f"| {title} "
                f"| {explanation} |"
            )
    else:
        lines.append("_No anomalies detected in the current snapshots._")

    lines.extend(["", "## 5. Category Price Dispersion (Top 15)", ""])
    if not category_summary.empty:
        lines.append("| Source | Category | SKUs | Median Price | Price IQR | Avg Rating |")
        lines.append("| :--- | :--- | ---: | ---: | ---: | ---: |")
        for _, row in category_summary.head(15).iterrows():
            lines.append(
                f"| {row['source']} "
                f"| {row['category']} "
                f"| {int(row['sku_count']):,} "
                f"| {_fmt_num(row['median_price'])} "
                f"| {_fmt_num(row['price_iqr'])} "
                f"| {_fmt_num(row['avg_rating'])} |"
            )
    else:
        lines.append("_No category breakdown available._")

    md_path = Path(report_path)
    md_path.parent.mkdir(parents=True, exist_ok=True)
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    if summary_json_path is not None:
        js_path = Path(summary_json_path)
        js_path.parent.mkdir(parents=True, exist_ok=True)
        js_path.write_text(json.dumps(summary_payload, indent=2, ensure_ascii=False), encoding="utf-8")

    return md_path, summary_payload


def _safe_float(value: Any) -> float | None:
    try:
        if value is None or pd.isna(value):
            return None
        return round(float(value), 4)
    except (TypeError, ValueError):
        return None


def _fmt_num(value: Any) -> str:
    try:
        if value is None or pd.isna(value):
            return "—"
        return f"{float(value):,.2f}"
    except (TypeError, ValueError):
        return "—"
