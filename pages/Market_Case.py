from __future__ import annotations

import sys
from pathlib import Path
from urllib.parse import urlparse

import pandas as pd
import plotly.express as px
import streamlit as st

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from ecom_forecasting.config import PipelinePaths
from ecom_forecasting.crawlers import FieldSelector, PublicSiteConfig, crawl_public_site
from ecom_forecasting.market_forecasting import run_market_forecasting


st.set_page_config(page_title="Vietnam Market Case", page_icon="📈", layout="wide")
st.title("Vietnam Market Case")
st.caption("Snapshot based market demand proxies. This system stores and evaluates market data separately from Olist.")
paths = PipelinePaths()


def read_csv(path: Path) -> pd.DataFrame:
    if not path.exists() or path.stat().st_size == 0:
        return pd.DataFrame()
    try:
        return pd.read_csv(path)
    except pd.errors.EmptyDataError:
        return pd.DataFrame()


with st.expander("Add market snapshot", expanded=False):
    input_mode = st.radio("Snapshot source", ["Crawl public website", "Upload CSV snapshot"], horizontal=True)
    if input_mode == "Upload CSV snapshot":
        upload = st.file_uploader("CSV with product fields (title, price, source, sold, review_count)", type="csv")
        if upload is not None and st.button("Store snapshot and update forecasts", type="primary"):
            try:
                snapshot = pd.read_csv(upload)
                result, _, _, _ = run_market_forecasting(snapshot)
                st.success(f"Stored {result.snapshot_rows} products. {result.accumulated_rows} observations now available across snapshots.")
                st.rerun()
            except Exception as exc:
                st.error(f"Snapshot processing failed: {exc}")
    else:
        with st.form("market_crawl_form"):
            url = st.text_input("Listing URL", placeholder="https://shop.example.vn/category?page={page}")
            site_name = st.text_input("Source name", placeholder="Vietnam marketplace")
            product_selector = st.text_input("Product card CSS selector", placeholder="article.product-card")
            title_selector = st.text_input("Title CSS selector", placeholder=".product-title")
            price_selector = st.text_input("Price CSS selector", placeholder=".price")
            sold_selector = st.text_input("Sold counter CSS selector", placeholder=".sold-count")
            review_selector = st.text_input("Review count CSS selector", placeholder=".review-count")
            category = st.text_input("Default category", value="Unknown")
            crawl_pages = st.number_input("Pages", min_value=1, max_value=20, value=1)
            delay = st.number_input("Delay between pages (seconds)", min_value=1.0, max_value=30.0, value=2.0)
            engine = st.selectbox("Crawler", ["static", "playwright"])
            submitted = st.form_submit_button("Crawl, save snapshot and forecast", type="primary")
        if submitted:
            if not url.strip() or not title_selector.strip() or not product_selector.strip():
                st.error("Listing URL, product selector and title selector are required.")
            else:
                try:
                    fields = {"title": FieldSelector(title_selector.strip())}
                    for field_name, selector in [("price", price_selector), ("sold", sold_selector),
                                                 ("review_count", review_selector)]:
                        if selector.strip():
                            fields[field_name] = FieldSelector(selector.strip())
                    template = url.strip()
                    if int(crawl_pages) > 1 and "{page}" not in template:
                        raise ValueError("Use {page} in the URL when crawling more than one page.")
                    config = PublicSiteConfig(
                        site_name=site_name.strip() or urlparse(template).netloc,
                        page_url_template=template,
                        product_selector=product_selector.strip(), fields=fields,
                        pages=int(crawl_pages), delay_seconds=float(delay), engine=engine,
                        wait_selector=product_selector.strip() if engine == "playwright" else None,
                        constants={"category": category.strip() or "Unknown"},
                    )
                    snapshot = crawl_public_site(config)
                    result, _, _, _ = run_market_forecasting(snapshot)
                    st.success(f"Stored {result.snapshot_rows} products. Forecast history now has {result.accumulated_rows} observations.")
                    st.rerun()
                except Exception as exc:
                    st.error(f"Crawl or forecast failed: {exc}")


forecasts = read_csv(paths.market_forecast)
ranking = read_csv(paths.market_portfolio)
evaluation = read_csv(paths.market_forecast_evaluation)
details = read_csv(paths.market_forecast_evaluation_details)
features = read_csv(paths.market_features)

if not evaluation.empty:
    status = evaluation.iloc[0].get("status", "unknown")
    if status == "evaluated":
        cols = st.columns(4)
        cols[0].metric("Walk-forward observations", f"{int(evaluation.iloc[0].get('observations', 0)):,}")
        cols[1].metric("Proxy MAE", f"{evaluation.iloc[0].get('mae', float('nan')):,.2f}")
        cols[2].metric("Proxy WAPE", f"{evaluation.iloc[0].get('wape', float('nan')):.1%}")
        cols[3].metric("Bias", f"{evaluation.iloc[0].get('bias', float('nan')):,.2f}")
    else:
        st.info("Một snapshot tạo được forecast proxy nhưng chưa đủ lịch sử để đánh giá theo thời gian. Crawl lại cùng nguồn định kỳ để tích lũy quan sát.")

if not forecasts.empty:
    st.subheader("7 / 30 / 90 day market demand proxy")
    st.caption("P10/P50/P90 are uncertainty bands on the market proxy, not confirmed order forecasts. Proxy source is shown per SKU.")
    st.dataframe(forecasts.sort_values("forecast_30d_p50", ascending=False), use_container_width=True, hide_index=True)
if not ranking.empty:
    st.subheader("Market portfolio ranking")
    st.plotly_chart(px.scatter(ranking, x="price", y="forecast_30d_p50", size="confidence_score",
                               color="category", hover_name="title", hover_data=["source", "market_rank", "demand_proxy_method"],
                               title="30 day demand proxy by current market price"), use_container_width=True)
    st.dataframe(ranking, use_container_width=True, hide_index=True)
if not evaluation.empty and evaluation.iloc[0].get("status") == "evaluated":
    with st.expander("Walk-forward evaluation details"):
        st.dataframe(details, use_container_width=True, hide_index=True)
if not features.empty:
    st.caption(f"Stored observations: {len(features):,} · Snapshot partitions: {paths.market_snapshots_dir}")
