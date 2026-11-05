"""Prefect wrapper for scheduled forecasting pipelines (optional dependency)."""
from __future__ import annotations


def create_forecast_flow(pipeline_callable):
    try:
        from prefect import flow
    except ImportError as exc:
        raise RuntimeError("Install the 'mlops' optional dependencies to use Prefect") from exc

    @flow(name="ecommerce-demand-forecast")
    def forecast_flow(*args, **kwargs):
        return pipeline_callable(*args, **kwargs)

    return forecast_flow
