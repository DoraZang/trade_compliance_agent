"""Settings loaded from the environment / .env file.

Usage:
    from trade_compliance_agent.config import get_settings
    settings = get_settings()
    settings.model  # e.g. "claude-opus-5-5"
"""

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

# src/trade_compliance_agent/config.py → parents[2] is the repo root.
REPO_ROOT = Path(__file__).resolve().parents[2]

REQUIRED_VARS = ("ANTHROPIC_API_KEY", "ANTHROPIC_MODEL")


class ConfigError(RuntimeError):
    """Raised when a required setting is missing."""


@dataclass(frozen=True)
class Settings:
    # repr=False so the key never shows up when Settings is printed or logged.
    api_key: str = field(repr=False)
    model: str


def get_settings() -> Settings:
    """Load .env from the repo root, then read and check the required variables.

    Variables already set in the real environment win over .env (override=False).
    """
    load_dotenv(REPO_ROOT / ".env", override=False)

    missing = [name for name in REQUIRED_VARS if not os.getenv(name, "").strip()]
    if missing:
        raise ConfigError(
            f"Missing required setting(s): {', '.join(missing)}. "
            f"Add them to {REPO_ROOT / '.env'} (see .env.example)."
        )

    return Settings(
        api_key=os.environ["ANTHROPIC_API_KEY"].strip(),
        model=os.environ["ANTHROPIC_MODEL"].strip(),
    )
