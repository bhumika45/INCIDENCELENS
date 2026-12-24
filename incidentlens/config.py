"""Settings loaded from environment variables (and an optional .env file)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def load_dotenv(path: str | Path = ".env") -> None:
    """Minimal .env loader. Existing environment variables always win."""
    p = Path(path)
    if not p.is_file():
        return
    for raw in p.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def _env(name: str, default: str) -> str:
    return os.environ.get(name, default).strip()


@dataclass
class Settings:
    # LLM: "offline" uses the built-in rule-based analyzer, "openai" uses any
    # OpenAI-compatible endpoint (OpenAI, Groq, Gemini, OpenRouter, Ollama, ...).
    llm_provider: str = "offline"
    llm_base_url: str = "https://api.openai.com/v1"
    llm_api_key: str = ""
    llm_model: str = ""
    llm_timeout: float = 60.0

    # Slack incoming webhook. Empty = dry run (payload is printed, not sent).
    slack_webhook_url: str = ""
    dashboard_url: str = ""

    # Detection tuning
    window_minutes: int = 5
    baseline_windows: int = 12
    min_count: int = 5
    spike_factor: float = 4.0
    deploy_lookback_minutes: int = 30

    db_path: str = "incidentlens.db"

    @classmethod
    def from_env(cls, dotenv: bool = True) -> "Settings":
        if dotenv:
            load_dotenv()
        d = cls()
        return cls(
            llm_provider=_env("LLM_PROVIDER", d.llm_provider).lower(),
            llm_base_url=_env("LLM_BASE_URL", d.llm_base_url),
            llm_api_key=_env("LLM_API_KEY", d.llm_api_key),
            llm_model=_env("LLM_MODEL", d.llm_model),
            llm_timeout=float(_env("LLM_TIMEOUT", str(d.llm_timeout))),
            slack_webhook_url=_env("SLACK_WEBHOOK_URL", d.slack_webhook_url),
            dashboard_url=_env("DASHBOARD_URL", d.dashboard_url),
            window_minutes=int(_env("WINDOW_MINUTES", str(d.window_minutes))),
            baseline_windows=int(_env("BASELINE_WINDOWS", str(d.baseline_windows))),
            min_count=int(_env("MIN_COUNT", str(d.min_count))),
            spike_factor=float(_env("SPIKE_FACTOR", str(d.spike_factor))),
            deploy_lookback_minutes=int(
                _env("DEPLOY_LOOKBACK_MINUTES", str(d.deploy_lookback_minutes))
            ),
            db_path=_env("DB_PATH", d.db_path),
        )

    @property
    def llm_enabled(self) -> bool:
        return self.llm_provider not in ("", "offline") and bool(self.llm_model)
