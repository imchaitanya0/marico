"""Language capability table and fallback policy (architecture.md 13.6).

PROVISIONAL: tiers are assumptions until verified in Phase 4 against the real STT/TTS
providers (Assamese and Odia especially). Nothing here claims verified coverage.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class Tier(str, Enum):
    FULL = "full"
    DEGRADED = "degraded"
    NONE = "none"


@dataclass(frozen=True)
class LanguageCapability:
    stt: bool
    tts: bool
    tier: Tier


CAPABILITIES: dict[str, LanguageCapability] = {
    "Hindi": LanguageCapability(True, True, Tier.FULL),
    "English": LanguageCapability(True, True, Tier.FULL),
    "Tamil": LanguageCapability(True, True, Tier.DEGRADED),
    "Telugu": LanguageCapability(True, True, Tier.DEGRADED),
    "Gujarati": LanguageCapability(True, True, Tier.DEGRADED),
    "Marathi": LanguageCapability(True, True, Tier.DEGRADED),
    "Kannada": LanguageCapability(True, True, Tier.DEGRADED),
    "Malayalam": LanguageCapability(True, True, Tier.DEGRADED),
    "Bengali": LanguageCapability(True, True, Tier.DEGRADED),
    "Odia": LanguageCapability(True, True, Tier.DEGRADED),  # unverified
    "Assamese": LanguageCapability(True, False, Tier.NONE),  # TTS coverage doubtful
}


@dataclass(frozen=True)
class LanguageDecision:
    requested: str
    effective: str
    tier: Tier
    confirm_key_numbers: bool
    ask_consent: bool
    offer_callback: bool


def decide(language: str) -> LanguageDecision:
    cap = CAPABILITIES.get(language.strip().title())
    tier = cap.tier if cap else Tier.NONE
    if tier is Tier.FULL:
        return LanguageDecision(language, language, tier, False, False, False)
    if tier is Tier.DEGRADED:
        return LanguageDecision(language, language, tier, True, False, False)
    return LanguageDecision(language, "Hindi", tier, True, True, True)
