"""Catalogue search. Ambiguity is surfaced, never guessed (CS12)."""
from __future__ import annotations

import re

from app.core.data import Dataset, Product

_GENERIC = {"bottle", "pack", "packet", "small", "big", "chhota", "bada", "wala", "ka", "ke", "ki", "the", "a", "of", "please"}
_UNIT = re.compile(r"(\d+)\s*(ml|litres|litre|ltr|l|gm|g|kg)\b")
_UNIT_NAME = {"litres": "litre", "ltr": "litre", "l": "litre", "gm": "g"}


class UnknownProduct(Exception):
    pass


class AmbiguousProduct(Exception):
    def __init__(self, candidates: list[Product]):
        super().__init__(f"{len(candidates)} products match")
        self.candidates = candidates


def _tokens(text: str) -> list[str]:
    t = _UNIT.sub(lambda m: m.group(1) + _UNIT_NAME.get(m.group(2), m.group(2)), text.lower())
    return re.findall(r"[a-z0-9]+", t)


def search(ds: Dataset, query: str) -> list[Product]:
    q = [t for t in _tokens(query) if t not in _GENERIC]
    if not q:
        return []
    out = []
    for p in ds.products.values():
        if set(q) <= set(_tokens(f"{p.brand} {p.name} {p.pack_size}")):
            out.append(p)
    return out


def resolve(ds: Dataset, query: str) -> Product:
    found = search(ds, query)
    if not found:
        raise UnknownProduct(query)
    if len(found) > 1:
        raise AmbiguousProduct(found)
    return found[0]
