"""FastAPI surface over CallService plus the thin demo UI."""
from __future__ import annotations

from datetime import date
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

from app.core.inventory import InventoryError
from app.voice.service import CallService, UnknownCall
from app.voice.transport import BrowserTransport

UI_FILE = Path(__file__).parent / "ui" / "index.html"


class StartBody(BaseModel):
    retailer_id: str


class StockBody(BaseModel):
    distributor_id: str
    sku: str
    units: int


class TextBody(BaseModel):
    text: str
    confidence: float = 1.0


def create_app(service: CallService, stack=None) -> FastAPI:
    """`stack` (app.main.Stack) enables the database-backed read/admin endpoints."""
    app = FastAPI(title="Marico AI telecalling prototype")
    transport = BrowserTransport(service)

    def guarded(fn, *args):
        try:
            return fn(*args)
        except UnknownCall:
            raise HTTPException(404, "unknown call or retailer") from None

    @app.get("/", response_class=HTMLResponse)
    def ui() -> str:
        return UI_FILE.read_text(encoding="utf-8")

    @app.get("/api/health")
    def health() -> dict:
        return service.health()

    @app.get("/api/retailers")
    def retailers() -> list[dict]:
        return service.retailers()

    @app.post("/api/calls")
    def start(body: StartBody) -> dict:
        return guarded(transport.dial, body.retailer_id)

    @app.get("/api/calls/{call_id}")
    def state(call_id: str) -> dict:
        return guarded(service.state, call_id)

    @app.post("/api/calls/{call_id}/text")
    def text(call_id: str, body: TextBody) -> dict:
        return guarded(transport.send_text, call_id, body.text, body.confidence)

    @app.post("/api/calls/{call_id}/audio")
    async def audio(call_id: str, request: Request) -> dict:
        data = await request.body()
        ctype = request.headers.get("content-type", "audio/wav")
        try:
            return transport.send_audio(call_id, data, ctype)
        except UnknownCall:
            raise HTTPException(404, "unknown call") from None
        except RuntimeError as exc:
            raise HTTPException(503, str(exc)) from None

    @app.post("/api/calls/{call_id}/end")
    def end(call_id: str) -> dict:
        return guarded(transport.hangup, call_id)

    if stack is not None:
        _db_routes(app, stack)
    return app


def _db_routes(app: FastAPI, stack) -> None:
    @app.get("/api/db/health")
    def db_health() -> dict:
        return {"ok": True, "engine": "sqlite", "tables": stack.db.table_counts()}

    @app.get("/api/orders")
    def orders(retailer_id: str | None = None, status: str | None = None, limit: int = 100) -> list[dict]:
        return stack.orders.list(retailer_id, status, min(limit, 500))

    @app.get("/api/orders/{order_id}")
    def order(order_id: str) -> dict:
        o = stack.orders.get(order_id)
        if o is None:
            raise HTTPException(404, "unknown order")
        return o.to_dict()

    @app.get("/api/tasks")
    def tasks(queue: str | None = None, status: str | None = None, retailer_id: str | None = None, limit: int = 100) -> list[dict]:
        return stack.tasks.list(queue, status, retailer_id, min(limit, 500))

    @app.get("/api/history/calls")
    def call_history(retailer_id: str | None = None, limit: int = 50) -> list[dict]:
        return stack.calls.list_calls(retailer_id, min(limit, 500))

    @app.get("/api/history/calls/{call_id}")
    def call_detail(call_id: str) -> dict:
        calls = [c for c in stack.calls.list_calls(limit=10_000) if c["call_id"] == call_id]
        if not calls:
            raise HTTPException(404, "unknown call")
        return {**calls[0], "transcript": stack.calls.transcript(call_id), "events": stack.calls.events(call_id)}

    @app.get("/api/inventory/{distributor_id}")
    def inventory(distributor_id: str, sku: str | None = None) -> list[dict]:
        rows = stack.inventory.list_for(distributor_id, sku)
        if not rows:
            raise HTTPException(404, "unknown distributor or sku")
        return rows

    @app.put("/api/inventory")
    def set_inventory(body: StockBody) -> dict:
        """Stock feed / admin write: the next call's stock check sees it immediately. Prototype: no auth."""
        try:
            stack.inventory.set_stock(body.distributor_id, body.sku, body.units, date.today())
        except InventoryError as exc:
            raise HTTPException(400, str(exc)) from None
        return stack.inventory.list_for(body.distributor_id, body.sku)[0]
