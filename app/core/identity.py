"""Identity gate: retailer-specific data is withheld until the person answering is verified
(architecture.md 13.2). Interpreting the spoken answer is the agent's job; this class
only holds the state and enforces it."""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from app.core.data import Dataset, HistoryRow, Preference, Retailer


class IdentityStatus(Enum):
    UNVERIFIED = "UNVERIFIED"
    VERIFIED = "VERIFIED"
    FAILED = "FAILED"


class IdentityNotVerified(Exception):
    pass


class IdentityGate:
    def __init__(self, max_attempts: int = 2):
        self.max_attempts = max_attempts
        self.attempts = 0
        self.status = IdentityStatus.UNVERIFIED

    def record_confirmed(self) -> None:
        if self.status is not IdentityStatus.FAILED:  # failure is terminal for the call
            self.status = IdentityStatus.VERIFIED

    def record_denied(self) -> None:
        self.status = IdentityStatus.FAILED

    def record_unclear(self) -> None:
        if self.status is IdentityStatus.UNVERIFIED:
            self.attempts += 1
            if self.attempts >= self.max_attempts:
                self.status = IdentityStatus.FAILED

    def require_verified(self) -> None:
        if self.status is not IdentityStatus.VERIFIED:
            raise IdentityNotVerified(self.status.value)


@dataclass(frozen=True)
class GreetingContext:
    """Safe to use before verification: only what is needed to ask 'am I speaking with ...?'."""

    retailer_id: str
    shop_name: str
    language: str


@dataclass(frozen=True)
class FullContext:
    retailer: Retailer
    preference: Preference
    history: tuple[HistoryRow, ...]


def greeting_context(ds: Dataset, retailer_id: str) -> GreetingContext:
    r = ds.retailers[retailer_id]
    return GreetingContext(r.retailer_id, r.name, r.language)


def full_context(ds: Dataset, gate: IdentityGate, retailer_id: str) -> FullContext:
    gate.require_verified()
    return FullContext(ds.retailers[retailer_id], ds.preferences[retailer_id], tuple(ds.history_for(retailer_id)))
