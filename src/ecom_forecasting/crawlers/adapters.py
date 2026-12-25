"""Plugin/adapter architecture for crawling multiple public e-commerce sources."""
from __future__ import annotations

import json
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlparse

import pandas as pd
import requests

from .public_site import (
    DEFAULT_USER_AGENT,
    MARKET_COLUMNS,
    FieldSelector,
    PublicSiteConfig,
    crawl_public_site,
    normalize_market_snapshot,
)
from .tiki_case import TikiScrapeConfig, crawl_tiki_snapshot


@dataclass(frozen=True)
class SourceDefinition:
    """Declarative configuration for a registered public data source."""

    source_id: str
    name: str
    adapter: str
    enabled: bool = True
    description: str = ""
    options: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "SourceDefinition":
        required = {"source_id", "name", "adapter"}
        missing = required.difference(raw)
        if missing:
            raise ValueError(f"Missing source definition keys: {sorted(missing)}")
        return cls(
            source_id=str(raw["source_id"]).strip(),
            name=str(raw["name"]).strip(),
            adapter=str(raw["adapter"]).strip().lower(),
            enabled=bool(raw.get("enabled", True)),
            description=str(raw.get("description", "")).strip(),
            options=dict(raw.get("options", {})),
        )


class BaseSourceAdapter(ABC):
    """Base interface for all public-data website/API crawler plugins."""

    adapter_type: str = "base"

    @abstractmethod
    def crawl(self, source: SourceDefinition, session: requests.Session | None = None) -> pd.DataFrame:
        """Fetch raw public product data and return a normalized MARKET_COLUMNS frame."""


class DummyJsonAdapter(BaseSourceAdapter):
    """Adapter for the public DummyJSON products API (https://dummyjson.com/products)."""

    adapter_type = "dummyjson"

    def crawl(self, source: SourceDefinition, session: requests.Session | None = None) -> pd.DataFrame:
        opts = source.options
        base_url = str(opts.get("base_url", "https://dummyjson.com/products")).rstrip("/")
        limit = int(opts.get("limit", 30))
        pages = int(opts.get("pages", 2))
        delay = float(opts.get("delay_seconds", 0.5))
        timeout = int(opts.get("timeout_seconds", 20))
        category = str(opts.get("category", "")).strip()

        client = session or _build_json_session()
        endpoint = f"{base_url}/category/{category}" if category else base_url
        rows: list[dict[str, Any]] = []

        for page_idx in range(pages):
            skip = page_idx * limit
            response = client.get(endpoint, params={"limit": limit, "skip": skip}, timeout=timeout)
            _check_http_status(response, source.name)
            payload = response.json()
            products = payload.get("products", [])
            if not products:
                break
            for item in products:
                price = float(item.get("price") or 0.0)
                discount = float(item.get("discountPercentage") or 0.0)
                original_price = round(price / (1.0 - discount / 100.0), 2) if 0 < discount < 100 else price
                reviews = item.get("reviews")
                review_count = len(reviews) if isinstance(reviews, list) else int(reviews or 0)
                prod_id = item.get("id", "")
                rows.append(
                    {
                        "sku": f"dummyjson-{prod_id}",
                        "title": str(item.get("title", "")).strip(),
                        "category": str(item.get("category", "General")).strip() or "General",
                        "brand": str(item.get("brand", "")).strip(),
                        "seller": source.name,
                        "price": price,
                        "original_price": original_price,
                        "discount_rate": discount,
                        "rating": float(item.get("rating") or 0.0),
                        "review_count": review_count,
                        "sold": 0.0,
                        "is_official_store": True,
                        "product_url": f"https://dummyjson.com/products/{prod_id}",
                        "source": source.name,
                    }
                )
            total = int(payload.get("total", 0))
            if total and skip + len(products) >= total:
                break
            if page_idx < pages - 1 and delay > 0:
                time.sleep(delay)

        if not rows:
            return pd.DataFrame(columns=MARKET_COLUMNS)
        return normalize_market_snapshot(pd.DataFrame(rows), source=source.name).drop_duplicates(subset=["sku"]).reset_index(drop=True)


class FakeStoreAdapter(BaseSourceAdapter):
    """Adapter for the public FakeStoreAPI (https://fakestoreapi.com/products)."""

    adapter_type = "fakestore"

    def crawl(self, source: SourceDefinition, session: requests.Session | None = None) -> pd.DataFrame:
        opts = source.options
        base_url = str(opts.get("base_url", "https://fakestoreapi.com/products")).rstrip("/")
        limit = opts.get("limit")
        timeout = int(opts.get("timeout_seconds", 20))
        category = str(opts.get("category", "")).strip()

        client = session or _build_json_session()
        endpoint = f"{base_url}/category/{category}" if category else base_url
        params = {"limit": int(limit)} if limit else None
        response = client.get(endpoint, params=params, timeout=timeout)
        _check_http_status(response, source.name)
        items = response.json()
        if not isinstance(items, list) or not items:
            return pd.DataFrame(columns=MARKET_COLUMNS)

        rows: list[dict[str, Any]] = []
        for item in items:
            rating_obj = item.get("rating") or {}
            prod_id = item.get("id", "")
            price = float(item.get("price") or 0.0)
            rows.append(
                {
                    "sku": f"fakestore-{prod_id}",
                    "title": str(item.get("title", "")).strip(),
                    "category": str(item.get("category", "General")).strip() or "General",
                    "brand": "",
                    "seller": source.name,
                    "price": price,
                    "original_price": price,
                    "discount_rate": 0.0,
                    "rating": float(rating_obj.get("rate") or 0.0) if isinstance(rating_obj, dict) else 0.0,
                    "review_count": float(rating_obj.get("count") or 0.0) if isinstance(rating_obj, dict) else 0.0,
                    "sold": 0.0,
                    "is_official_store": False,
                    "product_url": f"https://fakestoreapi.com/products/{prod_id}",
                    "source": source.name,
                }
            )
        return normalize_market_snapshot(pd.DataFrame(rows), source=source.name).drop_duplicates(subset=["sku"]).reset_index(drop=True)


class TikiApiAdapter(BaseSourceAdapter):
    """Adapter wrapping Tiki Vietnam's public product search API."""

    adapter_type = "tiki_api"

    def crawl(self, source: SourceDefinition, session: requests.Session | None = None) -> pd.DataFrame:
        opts = source.options
        keywords = tuple(opts.get("keywords", ("tai nghe", "ban phim", "chuot may tinh")))
        config = TikiScrapeConfig(
            keywords=keywords,
            pages_per_keyword=int(opts.get("pages_per_keyword", 1)),
            limit=int(opts.get("limit", 40)),
            delay_seconds=float(opts.get("delay_seconds", 1.0)),
            timeout_seconds=int(opts.get("timeout_seconds", 30)),
        )
        snapshot = crawl_tiki_snapshot(config)
        if snapshot.empty:
            return pd.DataFrame(columns=MARKET_COLUMNS)
        snapshot["source"] = source.name
        return normalize_market_snapshot(snapshot, source=source.name).drop_duplicates(subset=["sku"]).reset_index(drop=True)


class PublicHtmlAdapter(BaseSourceAdapter):
    """Adapter wrapping PublicSiteConfig for static HTML or Playwright SPA sites."""

    adapter_type = "public_html"

    def crawl(self, source: SourceDefinition, session: requests.Session | None = None) -> pd.DataFrame:
        opts = source.options
        if "config_path" in opts and opts["config_path"]:
            config = PublicSiteConfig.from_json(opts["config_path"])
        else:
            raw_fields = opts.get("fields", {})
            selectors: dict[str, FieldSelector] = {}
            for name, spec in raw_fields.items():
                if isinstance(spec, str):
                    selectors[name] = FieldSelector(css=spec)
                elif isinstance(spec, dict) and spec.get("css"):
                    selectors[name] = FieldSelector(
                        css=str(spec["css"]),
                        attribute=spec.get("attribute"),
                        default=spec.get("default", ""),
                    )
                else:
                    raise ValueError(f"Invalid selector specification for field '{name}'")
            config = PublicSiteConfig(
                site_name=source.name,
                page_url_template=str(opts["page_url_template"]),
                product_selector=str(opts["product_selector"]),
                fields=selectors,
                pages=int(opts.get("pages", 1)),
                start_page=int(opts.get("start_page", 1)),
                delay_seconds=float(opts.get("delay_seconds", 1.0)),
                timeout_seconds=int(opts.get("timeout_seconds", 20)),
                user_agent=str(opts.get("user_agent", DEFAULT_USER_AGENT)),
                constants=dict(opts.get("constants", {})),
                engine=str(opts.get("engine", "static")),
                wait_selector=opts.get("wait_selector"),
                wait_after_load_ms=int(opts.get("wait_after_load_ms", 1000)),
                scroll_count=int(opts.get("scroll_count", 0)),
                scroll_delay_ms=int(opts.get("scroll_delay_ms", 750)),
                load_more_selector=opts.get("load_more_selector"),
                load_more_count=int(opts.get("load_more_count", 0)),
                headless=bool(opts.get("headless", True)),
            )
        snapshot = crawl_public_site(config)
        if snapshot.empty:
            return pd.DataFrame(columns=MARKET_COLUMNS)
        snapshot["source"] = source.name
        return normalize_market_snapshot(snapshot, source=source.name).drop_duplicates(subset=["sku"]).reset_index(drop=True)


class GenericJsonApiAdapter(BaseSourceAdapter):
    """Config-driven REST JSON API adapter supporting dot-path field mapping."""

    adapter_type = "generic_json_api"

    def crawl(self, source: SourceDefinition, session: requests.Session | None = None) -> pd.DataFrame:
        opts = source.options
        url_template = str(opts["url_template"])
        parsed = urlparse(url_template.format(page=int(opts.get("start_page", 1))))
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("GenericJsonApiAdapter requires an absolute HTTP(S) url_template")

        pages = int(opts.get("pages", 1))
        start_page = int(opts.get("start_page", 1))
        delay = float(opts.get("delay_seconds", 1.0))
        timeout = int(opts.get("timeout_seconds", 20))
        data_path = str(opts.get("data_path", "")).strip()
        field_map: dict[str, str] = dict(opts.get("field_map", {}))
        constants: dict[str, Any] = dict(opts.get("constants", {}))
        base_product_url = str(opts.get("base_product_url", "")).strip()

        if "title" not in field_map:
            raise ValueError("GenericJsonApiAdapter requires 'title' in field_map")

        client = session or _build_json_session(opts.get("headers"))
        rows: list[dict[str, Any]] = []

        for idx, page in enumerate(range(start_page, start_page + pages)):
            page_url = url_template.format(page=page)
            response = client.get(page_url, timeout=timeout)
            _check_http_status(response, source.name)
            payload = response.json()
            items = _extract_dot_path(payload, data_path) if data_path else payload
            if not isinstance(items, list) or not items:
                break
            for item in items:
                if not isinstance(item, dict):
                    continue
                row: dict[str, Any] = dict(constants)
                for target_field, source_path in field_map.items():
                    value = _extract_dot_path(item, source_path)
                    if target_field == "review_count" and isinstance(value, list):
                        value = len(value)
                    row[target_field] = value if value is not None else ""
                if row.get("product_url") and base_product_url:
                    row["product_url"] = urljoin(base_product_url, str(row["product_url"]))
                row["source"] = source.name
                rows.append(row)
            if idx < pages - 1 and delay > 0:
                time.sleep(delay)

        if not rows:
            return pd.DataFrame(columns=MARKET_COLUMNS)
        return normalize_market_snapshot(pd.DataFrame(rows), source=source.name).drop_duplicates(subset=["sku"]).reset_index(drop=True)


class SourceRegistry:
    """Registry mapping adapter names to implementations and loading source manifests."""

    def __init__(self) -> None:
        self._adapters: dict[str, BaseSourceAdapter] = {}
        self.register(DummyJsonAdapter())
        self.register(FakeStoreAdapter())
        self.register(TikiApiAdapter())
        self.register(PublicHtmlAdapter())
        self.register(GenericJsonApiAdapter())

    def register(self, adapter: BaseSourceAdapter) -> None:
        self._adapters[adapter.adapter_type.lower()] = adapter

    def get_adapter(self, adapter_type: str) -> BaseSourceAdapter:
        key = adapter_type.strip().lower()
        if key not in self._adapters:
            available = ", ".join(sorted(self._adapters))
            raise KeyError(f"Unknown adapter '{adapter_type}'. Available adapters: {available}")
        return self._adapters[key]

    @property
    def adapter_types(self) -> list[str]:
        return sorted(self._adapters)

    def crawl_source(
        self,
        source: SourceDefinition,
        session: requests.Session | None = None,
    ) -> pd.DataFrame:
        adapter = self.get_adapter(source.adapter)
        return adapter.crawl(source, session=session)


def load_source_manifest(path: str | Path) -> list[SourceDefinition]:
    """Load a list of SourceDefinition objects from a JSON manifest file."""
    manifest_path = Path(path)
    raw = json.loads(manifest_path.read_text(encoding="utf-8"))
    sources_raw = raw.get("sources", raw) if isinstance(raw, dict) else raw
    if not isinstance(sources_raw, list):
        raise ValueError("Source manifest must contain a JSON list or an object with a 'sources' list")
    sources = [SourceDefinition.from_dict(item) for item in sources_raw]
    ids = [s.source_id for s in sources]
    if len(ids) != len(set(ids)):
        raise ValueError("Duplicate source_id found in source manifest")
    return sources


def _build_json_session(extra_headers: dict[str, str] | None = None) -> requests.Session:
    session = requests.Session()
    headers = {
        "User-Agent": DEFAULT_USER_AGENT,
        "Accept": "application/json, text/plain, */*",
    }
    if extra_headers:
        headers.update({str(k): str(v) for k, v in extra_headers.items()})
    session.headers.update(headers)
    return session


def _check_http_status(response: requests.Response, site_name: str) -> None:
    if response.status_code in {401, 403, 429}:
        raise RuntimeError(
            f"{site_name} rejected the public request with HTTP {response.status_code}. "
            "Do not bypass access controls; reduce crawl frequency or use an approved feed."
        )
    response.raise_for_status()


def _extract_dot_path(obj: Any, path: str) -> Any:
    current = obj
    for part in path.split("."):
        if isinstance(current, dict):
            current = current.get(part)
        elif isinstance(current, list) and part.isdigit():
            idx = int(part)
            current = current[idx] if 0 <= idx < len(current) else None
        else:
            return None
        if current is None:
            return None
    return current
