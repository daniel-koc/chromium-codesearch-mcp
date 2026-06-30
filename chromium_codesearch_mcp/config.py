"""Environment-driven configuration and shared constants."""

from __future__ import annotations

import os

# Public Grimoire API key used by source.chromium.org (overridable via env).
DEFAULT_API_KEY = "AIzaSyCqPSptx9mClE5NU4cpfzr6cgdO_phV1lM"
BASE_API_URL = "https://grimoireoss-pa.clients6.google.com"
# Prefix for human-friendly source.chromium.org links (main branch).
SOURCE_URL = "https://source.chromium.org/chromium/chromium/src/+/main:"

# Generated build output (out/) is indexed but is almost never what you want when
# searching source, so we drop it by default. NOTE: third_party/ is deliberately
# NOT excluded — it holds core code (third_party/blink is the renderer).
GENERATED_EXCLUDES = "-file:out/"


def api_key() -> str:
    return os.environ.get("CR_SEARCH_API_KEY", DEFAULT_API_KEY)


def http_timeout() -> float:
    try:
        return float(os.environ.get("CR_HTTP_TIMEOUT", "15"))
    except ValueError:
        return 15.0
