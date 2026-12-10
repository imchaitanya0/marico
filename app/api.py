"""FastAPI surface over CallService plus the thin demo UI."""
from __future__ import annotations

import hmac
from datetime import date, datetime, timedelta
from pathlib import Path

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

from app.core.eligibility import ContactPolicy, build_call_list
from app.core.inventory import InventoryError
from app.core.tasks import TaskError
from app.eval.events import summarize
from app.voice.service import CallService, UnknownCall
from app.voice.transport import BrowserTransport

UI_FILE = Path(__file__).parent / "ui" / "index.html"


class StartBody(BaseModel):
    retailer_id: str


class StockBody(BaseModel):
    distributor_id: str
    sku: str
    units: int


class TaskAction(BaseModel):
    owner: str | None = None      # for "assign"
    outcome: str | None = None    # for "complete"


class TextBody(BaseModel):
    text: str
    confidence: float = 1.0


def create_app(service: CallService, stack=None, admin_api_key: str | None = None) -> FastAPI:
    """`stack` (app.main.Stack) enables the database-backed read/admin endpoints.
    `admin_api_key`: when set, write endpoints (stock, task lifecycle) require it in the `X-API-Key` header."""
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
        _db_routes(app, stack, service, admin_api_key)
    return app


def _db_routes(app: FastAPI, stack, service: CallService, admin_api_key: str | None) -> None:
    def require_admin(x_api_key: str | None = Header(default=None)) -> None:
        if admin_api_key and not (x_api_key and hmac.compare_digest(x_api_key, admin_api_key)):
            raise HTTPException(401, "missing or wrong X-API-Key")

    @app.get("/api/db/health")
    def db_health() -> dict:
        return {"ok": True, "engine": "postgresql", "version": stack.db.server_version(), "tables": stack.db.table_counts()}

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
    def tasks(queue: str | None = None, status: str | None = None, retailer_id: str | None = None, limit: int = 100,
              owner: str | None = None) -> list[dict]:
        return stack.tasks.list(queue, status, retailer_id, min(limit, 500), owner=owner)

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

    @app.put("/api/inventory", dependencies=[Depends(require_admin)])
    def set_inventory(body: StockBody) -> dict:
        """Stock feed / admin write: the next call's stock check sees it immediately. Needs X-API-Key when ADMIN_API_KEY is set."""
        try:
            stack.inventory.set_stock(body.distributor_id, body.sku, body.units, date.today())
        except InventoryError as exc:
            raise HTTPException(400, str(exc)) from None
        return stack.inventory.list_for(body.distributor_id, body.sku)[0]

    # ---- human hand-off work queue (architecture 13.7): the SAME TaskStore the agent writes to, so changes persist ----
    @app.post("/api/tasks/{task_id}/{action}", dependencies=[Depends(require_admin)])
    def task_action(task_id: str, action: str, body: TaskAction | None = None) -> dict:
        body = body or TaskAction()
        ts = service.tasks
        try:
            if action == "assign":
                if not body.owner:
                    raise HTTPException(422, "owner is required")
                ts.assign(task_id, body.owner)
            elif action == "start":
                ts.start(task_id)
            elif action == "complete":
                if not body.outcome:
                    raise HTTPException(422, "outcome is required")
                ts.complete(task_id, body.outcome)
            elif action == "cancel":
                ts.cancel(task_id)
            else:
                raise HTTPException(404, "unknown action (assign|start|complete|cancel)")
        except TaskError as exc:
            raise HTTPException(404 if "unknown task" in str(exc) else 409, str(exc)) from None
        return stack.tasks.list(limit=1000, task_id=task_id)[0]

    # ---- campaign scheduler (architecture 13.8): who may be called now, best first ----
    @app.get("/api/campaign/call-list")
    def call_list(at: datetime | None = None, limit: int = 20) -> dict:
        now = at or datetime.now()
        attempts = stack.calls.attempts(now - timedelta(days=7))
        cands = build_call_list(service.ds, service.suppression, attempts, now, ContactPolicy(), min(limit, 500))
        pref = service.ds.preferences
        return {"at": now.isoformat(), "count": len(cands), "list": [
            {"retailer_id": c.retailer_id, "name": service.ds.retailers[c.retailer_id].name,
             "language": service.ds.retailers[c.retailer_id].language, "score": round(c.score, 2),
             "window": f"{pref[c.retailer_id].window_start:%H:%M}-{pref[c.retailer_id].window_end:%H:%M}"} for c in cands]}

    # ---- observability (architecture 13.9) ----
    @app.get("/api/metrics")
    def metrics() -> dict:
        return summarize(stack.calls.events(), stack.orders.load_all())
