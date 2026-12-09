"""FastAPI surface over CallService plus the thin demo UI."""
from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

from app.voice.service import CallService, UnknownCall
from app.voice.transport import BrowserTransport

UI_FILE = Path(__file__).parent / "ui" / "index.html"


class StartBody(BaseModel):
    retailer_id: str


class TextBody(BaseModel):
    text: str
    confidence: float = 1.0


def create_app(service: CallService) -> FastAPI:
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

    return app
