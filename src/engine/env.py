"""Settings from .env: API keys and the LLM used to answer questions."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Optional

from src.engine import ROOT

DEFAULT_LLM_BASE_URL = "https://openrouter.ai/api/v1"
DEFAULT_LLM_MODEL = "google/gemini-3.1-flash-lite"


def load_env_file(env_path: Optional[Path] = None) -> None:
    """Load key=value pairs from ``.env`` without overriding existing env vars."""
    path = env_path or (ROOT / ".env")
    if not path.exists():
        return
    try:
        from dotenv import load_dotenv

        load_dotenv(path, override=False)
        return
    except ImportError:
        pass

    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, val = line.partition("=")
        key = key.strip()
        val = val.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = val


def get_llm_config() -> dict[str, str]:
    """Return resolved Gemini / OpenRouter / OpenAI-compatible LLM settings."""
    load_env_file()
    base_url = (
        os.environ.get("LLM_BASE_URL") or DEFAULT_LLM_BASE_URL
    ).strip().rstrip("/")
    if "generativelanguage.googleapis.com" in base_url:
        api_key = (
            os.environ.get("GEMINI_API_KEY")
            or os.environ.get("LLM_API_KEY")
            or os.environ.get("OPENROUTER_API_KEY")
            or ""
        ).strip()
    else:
        api_key = (
            os.environ.get("OPENROUTER_API_KEY")
            or os.environ.get("LLM_API_KEY")
            or os.environ.get("GEMINI_API_KEY")
            or ""
        ).strip()
    model = (os.environ.get("LLM_MODEL") or DEFAULT_LLM_MODEL).strip()
    return {
        "api_key": api_key,
        "base_url": base_url,
        "model": model,
    }
