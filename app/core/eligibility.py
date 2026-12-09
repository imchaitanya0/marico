"""Who may be called now: DNC, calling window, suppression, retry and frequency limits,
plus priority scoring and the daily call list (architecture.md 7, 13.8)."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from app.core.data import Dataset

RETRYABLE = {"NO_ANSWER", "BUSY"}
CONTACTED = {"COMPLETED", "REFUSED"}


@dataclass(frozen=True)
class ContactPolicy:
    max_attempts_per_day: int = 2
    max_attempts_per_week: int = 4
    retry_delay_minutes: int = 60
    refusal_suppress_days: int = 7


@dataclass(frozen=True)
class Attempt:
    retailer_id: str
    at: datetime
    outcome: str  # NO_ANSWER, BUSY, DROPPED, COMPLETED, REFUSED, ...


@dataclass(frozen=True)
class Decision:
    allowed: bool
    reason: str


@dataclass(frozen=True)
class Candidate:
    retailer_id: str
    score: float
    reason: str = "OK"


class SuppressionList:
    def __init__(self, repo=None):
        """`repo` (optional, e.g. DbSuppressionRepo) loads existing entries and persists new ones."""
        self._repo = repo
        self._dnc: set[str] = set()
        self._until: dict[str, datetime] = {}
        if repo is not None:
            self._dnc, self._until = repo.load()

    def add_dnc(self, retailer_id: str) -> None:
        self._dnc.add(retailer_id)
        if self._repo is not None:
            self._repo.save_dnc(retailer_id)

    def is_dnc(self, retailer_id: str) -> bool:
        return retailer_id in self._dnc

    def suppress_until(self, retailer_id: str, until: datetime) -> None:
        self._until[retailer_id] = until
        if self._repo is not None:
            self._repo.save_until(retailer_id, until)

    def suppressed_until(self, retailer_id: str) -> datetime | None:
        return self._until.get(retailer_id)


def can_call(ds, suppression, attempts, retailer_id, now, policy) -> Decision:
    if retailer_id not in ds.retailers:
        return Decision(False, "UNKNOWN_RETAILER")
    if ds.is_dnc(retailer_id) or suppression.is_dnc(retailer_id):
        return Decision(False, "DNC")
    until = suppression.suppressed_until(retailer_id)
    if until and now < until:
        return Decision(False, "SUPPRESSED")
    if not ds.preferences[retailer_id].in_window(now.time()):
        return Decision(False, "OUTSIDE_WINDOW")
    mine = [a for a in attempts if a.retailer_id == retailer_id and a.at <= now]
    today = [a for a in mine if a.at.date() == now.date()]
    if any(a.outcome in CONTACTED for a in today):
        return Decision(False, "ALREADY_CONTACTED_TODAY")
    if len(today) >= policy.max_attempts_per_day:
        return Decision(False, "DAILY_LIMIT")
    if len([a for a in mine if now - a.at < timedelta(days=7)]) >= policy.max_attempts_per_week:
        return Decision(False, "WEEKLY_LIMIT")
    if mine:
        last = max(mine, key=lambda a: a.at)
        if last.outcome in RETRYABLE and now - last.at < timedelta(minutes=policy.retry_delay_minutes):
            return Decision(False, "RETRY_TOO_SOON")
    return Decision(True, "OK")


def next_retry_time(outcome: str, now: datetime, policy: ContactPolicy) -> datetime | None:
    """NO_ANSWER and BUSY retry later; DROPPED becomes a callback task; others do not retry."""
    if outcome in RETRYABLE:
        return now + timedelta(minutes=policy.retry_delay_minutes)
    return None


def priority_score(ds: Dataset, retailer_id: str, overdue_cap: float = 2.0) -> float:
    """typical order value x min(days since most recent order / purchase cycle, cap)."""
    hist = ds.history_for(retailer_id)
    pref = ds.preferences.get(retailer_id)
    if not hist or pref is None or pref.frequency_days <= 0:
        return 0.0
    days = min(h.days_since_last_order for h in hist)
    return pref.typical_order_value * min(days / pref.frequency_days, overdue_cap)


def build_call_list(ds, suppression, attempts, now, policy, limit: int | None = None) -> list[Candidate]:
    out = [
        Candidate(rid, priority_score(ds, rid))
        for rid in ds.retailers
        if can_call(ds, suppression, attempts, rid, now, policy).allowed
    ]
    out.sort(key=lambda c: (-c.score, c.retailer_id))
    return out[:limit] if limit is not None else out
