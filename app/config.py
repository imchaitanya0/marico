"""Runtime settings. Secrets are never included in repr/str output."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    sarvam_api_key: str | None = field(default=None, repr=False)
    anthropic_api_key: str | None = field(default=None, repr=False)
    gemini_api_key: str | None = field(default=None, repr=False)
    inventory_max_age_days: int = 2
    gemini_max_rpm: int = 10  # client-side request cap; 10 suits the free tier, raise it for a paid key (GEMINI_MAX_RPM)
    admin_api_key: str | None = field(default=None, repr=False)  # protects stock/task write endpoints when set
    database_url: str | None = field(default=None, repr=False)  # postgresql://user:pass@host:5432/db (holds a password)

    @classmethod
    def from_env_file(cls, path: str | Path) -> "Settings":
        """Read KEY=VALUE lines. A missing file yields empty settings; empty values mean unset."""
        values: dict[str, str] = {}
        p = Path(path)
        if p.is_file():
            for raw in p.read_text().splitlines():
                line = raw.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, _, val = line.partition("=")
                values[key.strip()] = val.strip()
        return cls(
            sarvam_api_key=values.get("SARVAM_API_KEY") or None,
            anthropic_api_key=values.get("ANTHROPIC_API_KEY") or None,
            gemini_api_key=values.get("GEMINI_API_KEY") or None,
            database_url=values.get("DATABASE_URL") or None,
            admin_api_key=values.get("ADMIN_API_KEY") or None,
            gemini_max_rpm=int(values.get("GEMINI_MAX_RPM") or 10),
        )
