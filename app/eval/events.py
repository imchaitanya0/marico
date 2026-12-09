"""JSONL event sink and metrics summary (architecture.md 13.9). Production maps these to OpenTelemetry."""
from __future__ import annotations

import json
from collections import Counter
from pathlib import Path


class JsonlSink:
    """Append-only structured event log. One JSON object per line; call it like a function."""

    def __init__(self, path: str | Path, truncate: bool = False):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if truncate:
            self.path.write_text("")

    def __call__(self, event: dict) -> None:
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(event, ensure_ascii=False, default=str) + "\n")


def read_events(path: str | Path) -> list[dict]:
    p = Path(path)
    if not p.is_file():
        return []
    return [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines() if line.strip()]


def _pct(values: list[float], q: float) -> float | None:
    if not values:
        return None
    s = sorted(values)
    return round(s[min(len(s) - 1, int(round(q * (len(s) - 1))))], 2)


def _latency(events: list[dict], event_type: str) -> dict:
    v = [e["latency_ms"] for e in events if e["event_type"] == event_type and "latency_ms" in e]
    return {"n": len(v), "p50_ms": _pct(v, 0.5), "p95_ms": _pct(v, 0.95)}


def summarize(events: list[dict], orders: list | None = None) -> dict:
    """Metrics from architecture 13.9. `orders` are Order objects from the outbox (for backlog/conversion)."""
    by_type = Counter(e["event_type"] for e in events)
    calls = {e["call_id"] for e in events}
    turns = by_type["turn"]
    tool_calls = [e for e in events if e["event_type"] == "tool_call"]
    llm = [e for e in events if e["event_type"] == "llm_call"]
    ordered_calls = {e["call_id"] for e in events if e["event_type"] == "order_submitted"}
    escalated = {e["call_id"] for e in events if e["event_type"] == "task_created" and e.get("task_type") == "ESCALATION"}
    orders = orders or []
    status = Counter(o.status.value for o in orders)
    return {
        "calls": len(calls),
        "turns": turns,
        "latency": {k: _latency(events, k) for k in ("turn", "llm_call", "tool_call", "stt_call", "tts_call")},
        "tool_errors": dict(Counter(e["error"] for e in tool_calls if e.get("error"))),
        "tool_error_rate": round(sum(1 for e in tool_calls if not e.get("ok")) / len(tool_calls), 3) if tool_calls else 0.0,
        "asr_low_confidence_rate": round(by_type["asr_low_confidence"] / turns, 3) if turns else 0.0,
        "order_conversion": round(len(ordered_calls) / len(calls), 3) if calls else 0.0,
        "escalation_rate": round(len(escalated) / len(calls), 3) if calls else 0.0,
        "guard_blocked": by_type["guard_blocked"],
        "provider_errors": {
            "llm": sum(1 for e in llm if e.get("outcome") == "error"),
            "llm_calls": len(llm),
            "stt": by_type["stt_error"],
            "tts": by_type["tts_error"],
        },
        "outbox": {"depth_pending_sync": status["PENDING_SYNC"], "by_status": dict(status)},
    }


def render_metrics(m: dict) -> str:
    lat = m["latency"]
    rows = ["| Stage | n | p50 ms | p95 ms |", "|---|---|---|---|"]
    for k, v in lat.items():
        rows.append(f"| {k} | {v['n']} | {v['p50_ms']} | {v['p95_ms']} |")
    pe = m["provider_errors"]
    return "\n".join([
        f"- Calls: {m['calls']}  Turns: {m['turns']}",
        f"- Order conversion: {m['order_conversion']:.1%}  Escalation rate: {m['escalation_rate']:.1%}",
        f"- ASR low-confidence rate: {m['asr_low_confidence_rate']:.1%}  Guard blocks: {m['guard_blocked']}",
        f"- Tool error rate: {m['tool_error_rate']:.1%}  Errors by code: {m['tool_errors']}",
        f"- Provider errors: LLM {pe['llm']}/{pe['llm_calls']}, STT {pe['stt']}, TTS {pe['tts']}",
        f"- OMS outbox: pending_sync={m['outbox']['depth_pending_sync']}  by status {m['outbox']['by_status']}",
        "", *rows,
    ])
