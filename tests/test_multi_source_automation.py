"""Tests for multi-source public adapters, auto-analytics, reporting and scheduler."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from ecom_forecasting.config import PipelinePaths
from ecom_forecasting.crawlers.adapters import (
    BaseSourceAdapter,
    DummyJsonAdapter,
    FakeStoreAdapter,
    GenericJsonApiAdapter,
    SourceDefinition,
    SourceRegistry,
    load_source_manifest,
)
from ecom_forecasting.market_forecasting.analytics import (
    detect_market_anomalies,
    summarize_by_category,
    summarize_by_source,
)
from ecom_forecasting.market_forecasting.automation import (
    MarketCrawlScheduler,
    run_multi_source_crawl_and_analyze,
    select_sources_from_manifest,
)
from ecom_forecasting.market_forecasting.forecasting import build_market_features


class _FakeResponse:
    def __init__(self, payload: Any, status_code: int = 200) -> None:
        self._payload = payload
        self.status_code = status_code

    def json(self) -> Any:
        return self._payload

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class _FakeSession:
    def __init__(self, responses: list[_FakeResponse]) -> None:
        self._responses = list(responses)
        self.calls: list[tuple[str, dict[str, Any] | None]] = []

    def get(self, url: str, params: dict[str, Any] | None = None, timeout: int = 20) -> _FakeResponse:
        self.calls.append((url, params))
        return self._responses.pop(0)


def test_dummyjson_adapter_normalizes_products():
    payload = {
        "products": [
            {
                "id": 1,
                "title": "Wireless Mouse",
                "category": "electronics",
                "brand": "Logi",
                "price": 25.0,
                "discountPercentage": 20.0,
                "rating": 4.6,
                "reviews": [{"rating": 5}, {"rating": 4}],
            }
        ],
        "total": 1,
    }
    session = _FakeSession([_FakeResponse(payload)])
    source = SourceDefinition(
        source_id="dummyjson",
        name="DummyJSON",
        adapter="dummyjson",
        options={"pages": 1, "limit": 10, "delay_seconds": 0},
    )
    frame = DummyJsonAdapter().crawl(source, session=session)
    assert len(frame) == 1
    assert frame.loc[0, "sku"] == "dummyjson-1"
    assert frame.loc[0, "price"] == 25.0
    assert frame.loc[0, "original_price"] == 31.25
    assert frame.loc[0, "review_count"] == 2.0
    assert frame.loc[0, "source"] == "DummyJSON"


def test_fakestore_adapter_normalizes_products():
    payload = [
        {
            "id": 7,
            "title": "USB-C Hub",
            "category": "electronics",
            "price": 49.99,
            "rating": {"rate": 4.2, "count": 88},
        }
    ]
    session = _FakeSession([_FakeResponse(payload)])
    source = SourceDefinition(source_id="fakestore", name="FakeStore", adapter="fakestore")
    frame = FakeStoreAdapter().crawl(source, session=session)
    assert len(frame) == 1
    assert frame.loc[0, "sku"] == "fakestore-7"
    assert frame.loc[0, "rating"] == 4.2
    assert frame.loc[0, "review_count"] == 88.0


def test_generic_json_api_adapter_extracts_dot_paths():
    payload = {
        "result": {
            "items": [
                {
                    "code": "SKU-99",
                    "meta": {"name": "Mechanical Keyboard", "stats": {"reviews": 45, "sold": 120}},
                    "pricing": {"current": 89.5},
                    "slug": "/p/sku-99",
                }
            ]
        }
    }
    session = _FakeSession([_FakeResponse(payload)])
    source = SourceDefinition(
        source_id="custom_api",
        name="Custom Public API",
        adapter="generic_json_api",
        options={
            "url_template": "https://api.example.com/v1/items?page={page}",
            "pages": 1,
            "delay_seconds": 0,
            "data_path": "result.items",
            "base_product_url": "https://shop.example.com",
            "field_map": {
                "sku": "code",
                "title": "meta.name",
                "price": "pricing.current",
                "review_count": "meta.stats.reviews",
                "sold": "meta.stats.sold",
                "product_url": "slug",
            },
            "constants": {"category": "Peripherals"},
        },
    )
    frame = GenericJsonApiAdapter().crawl(source, session=session)
    assert len(frame) == 1
    assert frame.loc[0, "sku"] == "SKU-99"
    assert frame.loc[0, "sold"] == 120.0
    assert frame.loc[0, "product_url"] == "https://shop.example.com/p/sku-99"


def test_default_manifest_loads_and_filters_sources():
    manifest = PipelinePaths().market_sources_config
    all_sources = load_source_manifest(manifest)
    assert len(all_sources) >= 4
    enabled = select_sources_from_manifest(manifest)
    assert all(s.enabled for s in enabled)
    subset = select_sources_from_manifest(manifest, source_ids=["dummyjson", "fakestore"])
    assert [s.source_id for s in subset] == ["dummyjson", "fakestore"]


def test_analytics_summaries_and_anomaly_detection():
    t1 = pd.DataFrame(
        [
            {"source": "ShopA", "sku": "a1", "title": "Item 1", "category": "Audio", "price": 100, "sold": 10, "review_count": 5, "rating": 4.5, "discount_rate": 10, "captured_at": "2026-01-01T00:00:00Z"},
            {"source": "ShopA", "sku": "a2", "title": "Item 2", "category": "Audio", "price": 105, "sold": 15, "review_count": 6, "rating": 4.4, "discount_rate": 5, "captured_at": "2026-01-01T00:00:00Z"},
            {"source": "ShopA", "sku": "a3", "title": "Item 3", "category": "Audio", "price": 98, "sold": 12, "review_count": 4, "rating": 4.3, "discount_rate": 0, "captured_at": "2026-01-01T00:00:00Z"},
            {"source": "ShopA", "sku": "a4", "title": "Item 4", "category": "Audio", "price": 102, "sold": 11, "review_count": 5, "rating": 4.2, "discount_rate": 0, "captured_at": "2026-01-01T00:00:00Z"},
            {"source": "ShopA", "sku": "a5", "title": "Outlier Item", "category": "Audio", "price": 450, "sold": 5, "review_count": 2, "rating": 4.8, "discount_rate": 0, "captured_at": "2026-01-01T00:00:00Z"},
        ]
    )
    t2 = pd.DataFrame(
        [
            {"source": "ShopA", "sku": "a1", "title": "Item 1", "category": "Audio", "price": 60, "sold": 60, "review_count": 10, "rating": 4.5, "discount_rate": 40, "captured_at": "2026-01-08T00:00:00Z"},
        ]
    )
    features = build_market_features(pd.concat([t1, t2], ignore_index=True))
    src_summary = summarize_by_source(features)
    cat_summary = summarize_by_category(features)
    anomalies = detect_market_anomalies(features)

    assert src_summary.loc[0, "sku_count"] == 5
    assert cat_summary.loc[0, "category"] == "Audio"
    anomaly_types = set(anomalies["anomaly_type"])
    assert "price_outlier_high" in anomaly_types
    assert "price_drop" in anomaly_types
    assert "demand_velocity_surge" in anomaly_types


class _StaticAdapter(BaseSourceAdapter):
    adapter_type = "mock_ok"

    def crawl(self, source: SourceDefinition, session=None) -> pd.DataFrame:
        return pd.DataFrame(
            [
                {
                    "sku": f"{source.source_id}-1",
                    "title": "Demo Product",
                    "category": "Gadgets",
                    "price": 120.0,
                    "sold": 50.0,
                    "review_count": 12.0,
                    "rating": 4.7,
                    "product_url": "https://example.test/p/1",
                    "source": source.name,
                }
            ]
        )


class _FailingAdapter(BaseSourceAdapter):
    adapter_type = "mock_fail"

    def crawl(self, source: SourceDefinition, session=None) -> pd.DataFrame:
        raise RuntimeError("Simulated HTTP 429 rate limit")


def test_multi_source_crawl_fault_isolation_and_auto_report(tmp_path):
    registry = SourceRegistry()
    registry.register(_StaticAdapter())
    registry.register(_FailingAdapter())

    paths = PipelinePaths(
        market_snapshots_dir=tmp_path / "snapshots",
        market_snapshot_ledger=tmp_path / "ledger.csv",
        market_features=tmp_path / "features.csv",
        market_forecast=tmp_path / "forecast.csv",
        market_forecast_evaluation=tmp_path / "eval.csv",
        market_forecast_evaluation_details=tmp_path / "eval_details.csv",
        market_portfolio=tmp_path / "portfolio.csv",
        market_data_quality=tmp_path / "quality.csv",
    )
    sources = [
        SourceDefinition(source_id="ok_src", name="Working Site", adapter="mock_ok"),
        SourceDefinition(source_id="bad_src", name="Blocked Site", adapter="mock_fail"),
    ]

    result = run_multi_source_crawl_and_analyze(sources=sources, registry=registry, paths=paths, top_n=10)
    assert result.succeeded_sources == 1
    assert result.failed_sources == 1
    assert result.total_rows_crawled == 1
    assert result.forecast_rows == 1
    assert result.report_path.exists()
    report_text = result.report_path.read_text(encoding="utf-8")
    assert "Working Site" in report_text
    assert "Blocked Site" in report_text
    assert (tmp_path / "market_source_summary.csv").exists()
    assert (tmp_path / "market_crawl_runs.csv").exists()
    assert (tmp_path / "market_run_summary.json").exists()
    summary = json.loads((tmp_path / "market_run_summary.json").read_text(encoding="utf-8"))
    assert summary["total_tracked_skus"] == 1


def test_scheduler_runs_bounded_cycles_and_sleeps(tmp_path):
    registry = SourceRegistry()
    registry.register(_StaticAdapter())
    paths = PipelinePaths(
        market_snapshots_dir=tmp_path / "snapshots",
        market_snapshot_ledger=tmp_path / "ledger.csv",
        market_features=tmp_path / "features.csv",
        market_forecast=tmp_path / "forecast.csv",
        market_forecast_evaluation=tmp_path / "eval.csv",
        market_forecast_evaluation_details=tmp_path / "eval_details.csv",
        market_portfolio=tmp_path / "portfolio.csv",
        market_data_quality=tmp_path / "quality.csv",
    )
    sleeps: list[float] = []
    scheduler = MarketCrawlScheduler(
        sources=[SourceDefinition(source_id="ok_src", name="Working Site", adapter="mock_ok")],
        interval_minutes=15.0,
        registry=registry,
        paths=paths,
        sleep_fn=lambda sec: sleeps.append(sec),
    )
    results = scheduler.run(max_runs=2)
    assert len(results) == 2
    assert sleeps == [900.0]
