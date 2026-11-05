"""Lightweight monitoring helpers; MLflow integration is opt-in."""
from __future__ import annotations

import numpy as np
import pandas as pd


def demand_drift(reference: pd.Series, current: pd.Series, threshold: float = 0.2) -> dict[str, float | bool]:
    """Compare demand means with a scale-normalized shift score."""
    ref = pd.to_numeric(reference, errors="coerce").dropna().to_numpy()
    cur = pd.to_numeric(current, errors="coerce").dropna().to_numpy()
    if not len(ref) or not len(cur):
        raise ValueError("reference and current must contain numeric observations")
    scale = max(float(np.std(ref)), abs(float(np.mean(ref))) * 0.1, 1e-9)
    score = abs(float(np.mean(cur) - np.mean(ref))) / scale
    return {"score": score, "threshold": threshold, "drift": score > threshold}


def log_mlflow_metrics(metrics: dict[str, float], run_name: str = "forecast") -> None:
    """Log metrics to an active MLflow run, importing MLflow only when called."""
    try:
        import mlflow
    except ImportError as exc:
        raise RuntimeError("Install the 'mlops' optional dependencies to use MLflow") from exc
    with mlflow.start_run(run_name=run_name):
        mlflow.log_metrics({k: float(v) for k, v in metrics.items()})
