"""Code-level guardrails. The prompt asks the LLM to behave; these checks enforce it."""
from __future__ import annotations

import re

_NUM = r"\d+(?:,\d{3})*(?:\.\d+)?"
_NUM_RE = re.compile(_NUM)
_CURRENCY = r"(?:₹|rs\.?|rupees?|rupaye|rupay|रुपये|रुपए)"
_PRICE_RES = [re.compile(rf"{_CURRENCY}\s*({_NUM})", re.I), re.compile(rf"({_NUM})\s*{_CURRENCY}", re.I)]

_YES = {
    "haan", "han", "ha", "haa", "ji", "yes", "yeah", "yep", "yup", "sahi", "confirm", "confirmed",
    "हाँ", "हां", "जी", "सही", "aama", "ama", "avunu", "avnu", "haudu", "houdu", "athe", "hya", "ho", "hoy", "ஆமா", "ஆம்",
}
_BLOCKERS = {
    "lekin", "magar", "par", "but", "however", "nahi", "nahin", "no", "not", "dont", "don't", "pata", "wait", "minute",
    "hmm", "hm", "ruko", "ruk", "wapas", "change", "badal", "नहीं", "नही", "लेकिन", "मगर", "रुको",
}

_DISCOUNT_RE = re.compile(r"discount|cashback|extra off|% off|\bscheme\b|\bfree\b|chhoot|chhut|छूट", re.I)
_NEGATION_RE = re.compile(r"\bnahi\b|\bnahin\b|\bno\b|\bnot\b|\bcannot\b|can't|cant|unable|नहीं|नही", re.I)
_PROMISE_RE = re.compile(
    r"\breserv|guarantee|will be delivered|deliver(?:y|ed)?\s+(?:by|tomorrow|kal|today|aaj)"
    r"|deliver\s+ho|\b(?:kal|aaj)\s+tak\b|pahunch|pohoch|पहुँच|पहुंच|डिलीवर|गारंटी", re.I)


def numbers_in(text: str) -> set[float]:
    return {float(m.replace(",", "")) for m in _NUM_RE.findall(text)}


def is_explicit_yes(text: str) -> bool:
    """Conservative: an affirmative word with no hedge, negation, contrast or number."""
    if not text or re.search(r"\d", text):
        return False
    toks = [t for t in re.split(r"[\s,.!?;:।]+", text.lower()) if t]
    if not toks or any(t in _BLOCKERS for t in toks):
        return False
    return any(t in _YES for t in toks)


_MONEY_WORD_RE = re.compile(r"₹|\brs\b\.?|rupees?|rupaye|rupay|रुपये|रुपए|रुपया", re.I)


_ISO_RE = re.compile(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}")


def check_reply(text: str, grounded: set[float]) -> list[str]:
    """Return rule violations for a reply the agent is about to speak."""
    out: list[str] = []
    if _ISO_RE.search(text):
        out.append("a machine timestamp was spoken; say it naturally (for example 'aaj shaam' or 'kal subah') or do not give a time")
    if _MONEY_WORD_RE.search(text) and not re.search(r"\d", text):
        out.append("an amount of money was spoken without digits, so it cannot be verified; write prices and totals as digits")
    for rx in _PRICE_RES:
        for m in rx.findall(text):
            if float(m.replace(",", "")) not in grounded:
                out.append(f"price {m} was not returned by a tool")
    if _DISCOUNT_RE.search(text) and not _NEGATION_RE.search(text):
        out.append("discount/scheme promised; only billing price may be quoted and no discount can be offered")
    if _PROMISE_RE.search(text):
        out.append("do not claim stock is reserved or promise delivery; say the order is captured")
    return out
