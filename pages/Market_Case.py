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
from ecom_forecasting.crawlers import FieldSelector, PublicSiteConfig, crawl_public_site, load_source_manifest
from ecom_forecasting.market_forecasting import (
    rebuild_market_forecasts,
    run_market_forecasting,
    run_multi_source_crawl_and_analyze,
)


st.set_page_config(page_title="Vietnam Market Case", page_icon="📈", layout="wide")
st.markdown(
    """
    <style>
    .stApp {
        background-color: #F8FAFC;
        color: #0F172A;
        font-family: 'Inter', -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif;
    }
    [data-testid="stSidebar"],
    [data-testid="stSidebar"] > div:first-child {
        background-color: #F8FAFC;
    }
    [data-testid="stSidebar"] {
        border-right: 1px solid #E2E8F0;
    }
    [data-testid="stSidebar"] .stMarkdown p,
    [data-testid="stSidebar"] label,
    [data-testid="stSidebar"] [data-testid="stSidebarNav"] a,
    [data-testid="stSidebar"] [data-testid="stSidebarNav"] span {
        color: #334155 !important;
    }
    [data-testid="stSidebar"] [data-testid="stSidebarNavLink"] {
        border-radius: 8px;
    }
    [data-testid="stSidebar"] [data-testid="stSidebarNavLink"][aria-current="page"] {
        background-color: #D1FAE5;
        color: #065F46 !important;
    }
    [data-testid="stSidebar"] .stButton > button {
        background: #059669;
        color: #FFFFFF;
        border: 0;
        border-radius: 10px;
    }
    button[data-baseweb="tab"] {
        color: #64748B;
        border-bottom: 2px solid transparent;
    }
    button[data-baseweb="tab"][aria-selected="true"] {
        color: #059669 !important;
        border-bottom-color: #059669 !important;
    }
    </style>
    """,
    unsafe_allow_html=True,
)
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


with st.expander("Add market snapshot (Multi-source Auto-Analyze / Single Site / CSV)", expanded=False):
    input_mode = st.radio(
        "Snapshot source",
        ["Multi-source public crawler (Auto-Analyze)", "Crawl custom public website", "Upload CSV snapshot"],
        horizontal=True,
    )
    if input_mode == "Multi-source public crawler (Auto-Analyze)":
        try:
            configured_sources = load_source_manifest(paths.market_sources_config)
        except Exception as exc:
            configured_sources = []
            st.warning(f"Không đọc được cấu hình nguồn ({paths.market_sources_config.name}): {exc}")

        if configured_sources:
            default_ids = [s.source_id for s in configured_sources if s.enabled]
            source_map = {s.source_id: s for s in configured_sources}
            selected_ids = st.multiselect(
                "Chọn các nguồn dữ liệu public cần crawl & tự động phân tích",
                options=[s.source_id for s in configured_sources],
                default=default_ids,
                format_func=lambda sid: f"{source_map[sid].name} [{source_map[sid].adapter}]",
            )
            st.caption(
                "Mỗi nguồn được crawl độc lập (lỗi 1 nguồn không làm dừng nguồn khác), sau đó tự động "
                "làm sạch, phát hiện bất thường giá/nhu cầu, dự báo 7/30/90 ngày và xuất báo cáo."
            )
            if st.button("Crawl selected sources & auto-analyze", type="primary", disabled=not selected_ids):
                with st.spinner("Đang crawl dữ liệu public và chạy phân tích tự động..."):
                    try:
                        run_result = run_multi_source_crawl_and_analyze(
                            sources=[source_map[sid] for sid in selected_ids],
                            paths=paths,
                        )
                        if run_result.succeeded_sources > 0:
                            st.success(
                                f"Hoàn tất! {run_result.succeeded_sources}/{len(selected_ids)} nguồn thành công "
                                f"({run_result.total_rows_crawled:,} sản phẩm). "
                                f"Đã tự động cập nhật {run_result.forecast_rows:,} SKU forecast & báo cáo."
                            )
                        else:
                            st.error("Tất cả các nguồn đã chọn đều crawl thất bại. Xem chi tiết bên dưới.")
                        for rec in run_result.records:
                            if rec.status == "success":
                                st.caption(f"✅ {rec.source_name}: {rec.rows_crawled:,} rows ({rec.duration_seconds:.2f}s)")
                            else:
                                st.warning(f"⚠️ {rec.source_name} ({rec.status}): {rec.error}")
                        if run_result.succeeded_sources > 0:
                            st.rerun()
                    except Exception as exc:
                        st.error(f"Multi-source crawl failed: {exc}")
    elif input_mode == "Upload CSV snapshot":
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
            preset = st.selectbox(
                "Crawler preset",
                ["Custom website", "Web Scraper test site — laptops"],
                help="Preset laptop là trang demo công khai dành cho thực hành crawler; không dùng mẫu bookstore.",
            )
            demo = preset == "Web Scraper test site — laptops"
            url = st.text_input(
                "Listing URL",
                value="https://webscraper.io/test-sites/e-commerce/static/computers/laptops" if demo else "",
                placeholder="https://shop.example.vn/category?page={page}",
                key=f"market_url_{preset}",
            )
            site_name = st.text_input(
                "Source name", value="Web Scraper Test Site" if demo else "",
                placeholder="Vietnam marketplace", key=f"market_source_{preset}",
            )
            product_selector = st.text_input(
                "Product card CSS selector", value="div.thumbnail" if demo else "",
                placeholder="article.product-card", key=f"market_product_{preset}",
            )
            title_selector = st.text_input(
                "Title CSS selector", value="a.title" if demo else "",
                placeholder=".product-title", key=f"market_title_{preset}",
            )
            product_url_selector = st.text_input(
                "Product link CSS selector",
                value="a.title" if demo else "",
                placeholder="a.product-link",
                key=f"market_product_url_{preset}",
                help="Dùng href để định danh ổn định cùng sản phẩm qua các snapshot.",
            )
            price_selector = st.text_input(
                "Price CSS selector", value="h4.price" if demo else "",
                placeholder=".price", key=f"market_price_{preset}",
            )
            sold_selector = st.text_input(
                "Sold counter CSS selector", placeholder=".sold-count",
                key=f"market_sold_{preset}",
            )
            review_selector = st.text_input(
                "Review count CSS selector", value=".ratings .pull-right" if demo else "",
                placeholder=".review-count", key=f"market_reviews_{preset}",
            )
            category = st.text_input(
                "Default category", value="Laptops" if demo else "Unknown",
                key=f"market_category_{preset}",
            )
            crawl_pages = st.number_input("Pages", min_value=1, max_value=20, value=1)
            delay = st.number_input("Delay between pages (seconds)", min_value=1.0, max_value=30.0, value=2.0)
            engine = st.selectbox("Crawler", ["static", "playwright"], index=0)
            submitted = st.form_submit_button("Crawl, save snapshot and forecast", type="primary")
        if submitted:
            if not url.strip() or not title_selector.strip() or not product_selector.strip():
                st.error("Listing URL, product selector and title selector are required.")
            else:
                try:
                    fields = {"title": FieldSelector(title_selector.strip())}
                    if product_url_selector.strip():
                        fields["product_url"] = FieldSelector(product_url_selector.strip(), attribute="href")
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

if st.button("Rebuild forecast and overview from saved snapshots"):
    try:
        refreshed_ranking, refreshed_forecasts, refreshed_metrics = rebuild_market_forecasts(paths)
        status = refreshed_metrics.iloc[0].get("status", "unknown") if not refreshed_metrics.empty else "unknown"
        st.success(
            f"Đã dựng lại {len(refreshed_forecasts):,} SKU từ snapshot đã lưu. "
            f"Backtest status: {status}. Không crawl thêm dữ liệu."
        )
        st.rerun()
    except Exception as exc:
        st.error(f"Không thể dựng lại forecast từ snapshot: {exc}")


forecasts = read_csv(paths.market_forecast)
ranking = read_csv(paths.market_portfolio)
evaluation = read_csv(paths.market_forecast_evaluation)
details = read_csv(paths.market_forecast_evaluation_details)
features = read_csv(paths.market_features)
quality_path = getattr(paths, "market_data_quality", ROOT / "data" / "outputs" / "market_data_quality.csv")
quality = read_csv(quality_path)
source_summary = read_csv(paths.market_source_summary)
category_summary = read_csv(paths.market_category_summary)
anomalies = read_csv(paths.market_anomalies)
crawl_runs = read_csv(paths.market_crawl_runs)
auto_report_text = paths.market_auto_report.read_text(encoding="utf-8") if paths.market_auto_report.exists() else ""

overview_tab, insights_tab, intelligence_tab, forecast_tab, evaluation_tab, portfolio_tab = st.tabs([
    "Market Overview", "Auto Insights & Anomalies", "Product Intelligence", "Demand Forecast", "Model Evaluation", "Portfolio Decision"
])

with overview_tab:
    st.subheader("Market Overview")
    product_keys = [c for c in ["source", "sku"] if c in features]
    latest_products = (
        features.sort_values("captured_at").groupby(product_keys, sort=False).tail(1)
        if not features.empty and product_keys else pd.DataFrame()
    )
    n_skus = latest_products.shape[0]
    sales_skus = int(evaluation.iloc[0].get("sales_based_sku_count", 0)) if not evaluation.empty else 0
    median_price = float(pd.to_numeric(latest_products.price, errors="coerce").median()) if not latest_products.empty and "price" in latest_products else float("nan")
    growth_count = int((forecasts.get("lifecycle_status", pd.Series(dtype=str)) == "Growing").sum()) if not forecasts.empty else 0
    kpis = st.columns(5)
    kpis[0].metric("Tracked products", f"{n_skus:,}")
    kpis[1].metric("Products with sales data", f"{sales_skus:,}")
    kpis[2].metric("Median price", f"{median_price:,.0f}" if pd.notna(median_price) else "—")
    kpis[3].metric("Growing products", f"{growth_count:,}")
    latest_time = pd.to_datetime(features.captured_at, utc=True, errors="coerce").max() if not features.empty and "captured_at" in features else pd.NaT
    kpis[4].metric("Latest snapshot", latest_time.strftime("%Y-%m-%d") if pd.notna(latest_time) else "No snapshots")
    if pd.notna(latest_time):
        st.caption(f"Snapshot timestamp: {latest_time.strftime('%Y-%m-%d %H:%M:%S UTC')}")
    if not evaluation.empty:
        relative_count = int(evaluation.iloc[0].get("relative_index_sku_count", 0))
        review_count = int(evaluation.iloc[0].get("review_proxy_sku_count", 0))
        no_signal_count = int(evaluation.iloc[0].get("no_demand_signal_sku_count", 0))
        st.caption(
            f"Signal coverage — sales: {float(evaluation.iloc[0].get('sales_based_coverage', 0)):.1%}; "
            f"review proxy: {review_count:,} SKU; relative index: {relative_count:,} SKU; "
            f"no demand signal: {no_signal_count:,} SKU. "
            "Relative index is a current-market comparison, not a time-based unit forecast."
        )
        if no_signal_count:
            st.warning(
                "Snapshot hiện không có sold/review history và không có counter khác để tạo relative index. "
                "Các SKU này được giữ trong overview nhưng không nhận demand forecast hoặc demand ranking."
            )
    if not forecasts.empty and "forecast_basis" in forecasts:
        no_temporal = int(forecasts.forecast_basis.eq("relative_market_index").sum())
        if no_temporal:
            st.info(
                f"{no_temporal:,} SKU chỉ có relative market index. Chưa có sold/review history để dự báo "
                "sản lượng theo thời gian; các SKU này chỉ được xếp hạng theo market index."
            )
    if not quality.empty:
        st.dataframe(quality, use_container_width=True, hide_index=True)

with insights_tab:
    st.subheader("Auto Insights, Cross-Source Comparison & Anomalies")
    if not source_summary.empty:
        c1, c2 = st.columns(2)
        with c1:
            st.plotly_chart(
                px.bar(source_summary, x="source", y="sku_count", color="source", title="Tracked SKUs by public source"),
                use_container_width=True,
            )
        with c2:
            if source_summary["median_price"].notna().any():
                st.plotly_chart(
                    px.bar(source_summary, x="source", y="median_price", color="source", title="Median price by public source"),
                    use_container_width=True,
                )
        st.markdown("**Cross-Source Summary**")
        st.dataframe(source_summary, use_container_width=True, hide_index=True)
    else:
        st.info("Chưa có dữ liệu tổng hợp đa nguồn. Hãy chạy Multi-source crawler hoặc Rebuild từ snapshot đã lưu.")

    st.markdown("**Detected Price & Demand Anomalies**")
    if not anomalies.empty:
        sev_options = sorted(anomalies["severity"].dropna().unique().tolist())
        chosen_sev = st.multiselect("Filter by severity", options=sev_options, default=sev_options)
        filtered_anomalies = anomalies[anomalies["severity"].isin(chosen_sev)] if chosen_sev else anomalies
        st.dataframe(filtered_anomalies, use_container_width=True, hide_index=True)
    else:
        st.info("Không phát hiện bất thường giá hoặc tốc độ nhu cầu trong các snapshot hiện tại.")

    if not category_summary.empty:
        st.markdown("**Category Price Dispersion**")
        st.dataframe(category_summary, use_container_width=True, hide_index=True)

    if not crawl_runs.empty:
        st.markdown("**Recent Automated Crawl Runs**")
        st.dataframe(crawl_runs.tail(25).iloc[::-1], use_container_width=True, hide_index=True)

    if auto_report_text:
        st.markdown("**Auto-Generated Executive Report**")
        st.download_button(
            "Download Markdown report (market_auto_report.md)",
            data=auto_report_text,
            file_name="market_auto_report.md",
            mime="text/markdown",
        )
        with st.expander("Preview auto-generated report", expanded=False):
            st.markdown(auto_report_text)

with intelligence_tab:
    st.subheader("Product Intelligence")
    if not features.empty and "sku" in features:
        labels = features.assign(_label=features.get("title", features.sku).fillna("").astype(str)).groupby("sku")["_label"].last()
        selected_sku = st.selectbox("Product / SKU", labels.index.tolist(), format_func=lambda sku: f"{labels[sku][:70]} · {sku}")
        history = features[features.sku == selected_sku].sort_values("captured_at").copy()
        history["captured_at"] = pd.to_datetime(history.captured_at, utc=True, errors="coerce")
        plot_columns = [c for c in ["price", "sold", "review_count", "rating", "discount_rate"] if c in history]
        if plot_columns:
            st.plotly_chart(px.line(history, x="captured_at", y=plot_columns, markers=True, title="Price, sold, review and rating history"), use_container_width=True)
        st.dataframe(history, use_container_width=True, hide_index=True)
    else:
        st.info("Cần nhiều snapshot của cùng sản phẩm để hiển thị lịch sử.")

with forecast_tab:
    st.subheader("Demand Forecast · 7 / 30 / 90 days")
    st.caption("P10/P50/P90 là khoảng bất định của sales/review proxy. Relative index không phải forecast theo thời gian.")
    if not forecasts.empty:
        temporal = forecasts[forecasts.forecast_30d_p50.notna()].sort_values("forecast_30d_p50", ascending=False)
        relative = forecasts[forecasts.demand_signal_type == "relative_market_index"]
        if not temporal.empty:
            st.dataframe(temporal, use_container_width=True, hide_index=True)
        else:
            st.info("Chưa có SKU đủ sales/review velocity để forecast theo ngày. Relative index chỉ thể hiện vị thế hiện tại.")
        if not relative.empty:
            st.markdown("**Current relative market position (not 7/30/90-day units)**")
            relative_columns = [c for c in ["source", "sku", "title", "category", "current_market_index", "confidence_score", "captured_at"] if c in relative]
            relative_view = relative[relative_columns]
            if "current_market_index" in relative_view:
                relative_view = relative_view.sort_values("current_market_index", ascending=False)
            else:
                st.warning("Forecast CSV đang theo schema cũ. Bấm nút rebuild ở phía trên để dựng lại relative index.")
            st.dataframe(relative_view, use_container_width=True, hide_index=True)
    else:
        st.info("Chưa có forecast.")

with evaluation_tab:
    st.subheader("Model Evaluation")
    if not evaluation.empty:
        overall = evaluation.iloc[0]
        status = overall.get("status", "unknown")
        if status == "evaluated":
            cols = st.columns(4)
            cols[0].metric("Rolling-origin cycles", f"{int(overall.get('observations', 0)):,}")
            cols[1].metric("MAE", f"{overall.get('mae', float('nan')):,.2f}")
            cols[2].metric("WAPE", f"{overall.get('wape', float('nan')):.1%}")
            cols[3].metric("Bias", f"{overall.get('bias', float('nan')):,.2f}")
            per_sku = evaluation[evaluation.get("scope", pd.Series("overall", index=evaluation.index)) == "sku"]
            st.dataframe(per_sku, use_container_width=True, hide_index=True)
            if not details.empty:
                st.plotly_chart(px.scatter(details, x="actual_demand_proxy", y="predicted_demand_proxy", color="demand_signal_type", hover_data=["sku", "horizon_days"], title="Actual vs forecast by backtest cycle"), use_container_width=True)
                st.dataframe(details, use_container_width=True, hide_index=True)
        elif status == "intervals_too_close":
            st.info("Snapshot quá gần nhau; các chu kỳ ngắn hơn ngưỡng backtest đã được bỏ qua.")
        elif status == "no_demand_signal":
            st.warning("Không có sold/review velocity hoặc relative signal để đánh giá forecast. Cần crawl thêm trường dữ liệu cầu.")
        else:
            st.info("Chưa đủ lịch sử để backtest. Crawl cùng nguồn theo chu kỳ để tích lũy dữ liệu.")
    else:
        st.info("Chưa có kết quả đánh giá.")

with portfolio_tab:
    st.subheader("Portfolio Decision")
    if not ranking.empty:
        if "forecast_30d_revenue_proxy" in ranking:
            st.caption("Revenue proxy chỉ được tính cho SKU có sold counter đáng tin cậy; ô trống nghĩa là chưa có cơ sở doanh thu.")
        plot_y = "forecast_30d_p50" if ranking.get("forecast_30d_p50", pd.Series(dtype=float)).notna().any() else "current_market_index"
        if plot_y in ranking and ranking[plot_y].notna().any():
            plot_title = "30-day proxy forecast by current price" if plot_y == "forecast_30d_p50" else "Current relative market position by price"
            st.plotly_chart(px.scatter(ranking, x="price", y=plot_y, size="confidence_score",
                                       color="category", hover_name="title", hover_data=["source", "market_rank", "demand_proxy_method"],
                                       title=plot_title), use_container_width=True)
        st.dataframe(ranking, use_container_width=True, hide_index=True)
    else:
        st.info("Chưa có dữ liệu để xếp hạng danh mục.")
