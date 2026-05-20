"""A tiny standalone tool server, used to demo the MCP Gateway end to end.

It exposes two ordinary HTTP endpoints that behave like real tools. The gateway
itself never needs to know these exist until they are registered against it.

Run it with:
    uvicorn examples.demo_tool_server:app --port 9001
"""

from __future__ import annotations

from fastapi import FastAPI
from pydantic import BaseModel

app = FastAPI(title="Demo Tool Server")

_FAKE_FORECASTS = {"Paris": "18C, cloudy", "Tokyo": "24C, sunny", "Oslo": "9C, rain"}


class WeatherInput(BaseModel):
    city: str


@app.post("/tools/weather")
def weather(body: WeatherInput) -> dict[str, str]:
    return {"city": body.city, "forecast": _FAKE_FORECASTS.get(body.city, "20C, clear")}


class CalculatorInput(BaseModel):
    a: float
    b: float
    op: str


@app.post("/tools/calculator")
def calculator(body: CalculatorInput) -> dict[str, float | str]:
    results = {"add": body.a + body.b, "sub": body.a - body.b, "mul": body.a * body.b}
    if body.op not in results:
        return {"error": f"unknown op '{body.op}'"}
    return {"result": results[body.op]}
