"""Synthetic fixture transport with no fallback to live endpoints."""

import json
import time
from importlib.resources import files

import httpx

from .client import LabRunner
from .http_debug import Trace
from .models import Position

_DETAIL = json.loads(files("labrunner").joinpath("demo.json").read_text(encoding="utf-8"))
ADVENTURE = _DETAIL["adventureGuid"]
STAGE = _DETAIL["stageSummaries"][1]["id"]


def position() -> Position:
    return Position.model_validate(
        {
            "coords": {**_DETAIL["location"], "accuracy": 4},
            "timestamp": time.time() * 1000,
        }
    )


def _respond(request: httpx.Request) -> httpx.Response:
    path = request.url.path.removeprefix("/adventuresmobile/v1")
    if path == "/public/accounts/me":
        return httpx.Response(200, json={"publicGuid": "C0000000-0000-4000-8000-000000000003"})
    if path == "/public/adventures/" + ADVENTURE:
        return httpx.Response(200, json=_DETAIL)
    if path == "/public/adventures/search":
        return httpx.Response(
            200, json=[{k: _DETAIL[k] for k in ("adventureGuid", "title", "location")}]
        )
    if path == "/stages/search":
        return httpx.Response(200, json=[])
    if path == "/submitAnswer":
        data = json.loads(request.content)
        if data["StageGuid"] != STAGE or data["Answer"] not in ("lantern", "light"):
            return httpx.Response(400)
        return httpx.Response(
            200,
            json={
                "adventureComplete": True,
                "journalMessage": "The lantern guided the last ferry home each night.",
            },
        )
    return httpx.Response(404)


def client(*, trace: Trace | None = None) -> LabRunner:
    return LabRunner("offline", "offline", transport=httpx.MockTransport(_respond), trace=trace)
