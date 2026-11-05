"""Optional FastAPI inference endpoint."""
from __future__ import annotations

import pandas as pd

try:
    from fastapi import FastAPI, HTTPException
    from pydantic import BaseModel
except ImportError as exc:  # pragma: no cover - depends on optional extra
    raise ImportError("Install the 'api' optional dependencies to run the forecast service") from exc

from ecom_forecasting.models.forecasting import forecast_demand

app = FastAPI(title="E-commerce Demand Forecasting API", version="0.1.0")


class ForecastRequest(BaseModel):
    history: list[dict]
    horizon: int = 3
    model_name: str = "exp_smoothing"


@app.post("/forecast")
def forecast(request: ForecastRequest) -> dict:
    if request.horizon <= 0:
        raise HTTPException(status_code=422, detail="horizon must be positive")
    try:
        result = forecast_demand(pd.DataFrame(request.history), request.horizon, request.model_name)
        return {"forecasts": result.to_dict(orient="records")}
    except (ValueError, KeyError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}
