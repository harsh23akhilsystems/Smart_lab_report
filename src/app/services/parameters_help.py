"""Catalog of every setting the app reads (.env / .env.local), with a short summary for the admin page.

Shown at /admin/parameters. Keys, passwords and connection strings are never shown: only "set" or "not set".
When a setting is added to src/app/core/config.py, add it here too.
"""

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import dotenv_values

from app.core.config import PROJECT_ROOT


@dataclass(frozen=True)
class Param:
    names: tuple[str, ...]  # documented name first, then accepted aliases
    summary: str
    default: str
    secret: bool = False  # keys, passwords and connection strings: show only set / not set


@dataclass(frozen=True)
class Row:
    name: str
    summary: str
    default: str
    current: str
    is_set: bool


GROUPS: tuple[tuple[str, str, tuple[Param, ...]], ...] = (
    (
        "General and sign-in",
        "How the app runs and who can get in.",
        (
            Param(
                ("APP_ENV",),
                "development, test or production. Production refuses unsafe settings.",
                "development",
            ),
            Param(
                ("APP_BASE_URL",),
                "Public address of the app. Must be https in production.",
                "http://localhost:8000",
            ),
            Param(
                ("SECRET_KEY",),
                "Signs sessions and tokens. Must be changed in production.",
                "dev placeholder",
                True,
            ),
            Param(
                ("AUTH_DISABLED",), "Skips sign-in and adds a View as role switch. Development only.", "false"
            ),
            Param(("DEMO_MODE",), "Pre-fills the demo patient and adds a one-click sample report.", "false"),
            Param(("SESSION_MAX_AGE_SECONDS",), "How long a sign-in lasts, in seconds.", "28800 (8 hours)"),
        ),
    ),
    (
        "AI provider",
        "Anthropic Claude reads the values and writes the advice. It is the only AI provider.",
        (
            Param(("AI_PROVIDER",), "The AI provider. Only anthropic is supported.", "anthropic"),
            Param(("AI_TIMEOUT_SECONDS",), "Time limit for reading lab values.", "30"),
            Param(
                ("ANTHROPIC_API_KEY",),
                "API key for Anthropic Claude (not a Claude subscription login).",
                "none",
                True,
            ),
            Param(("ANTHROPIC_MODEL",), "Claude model name.", "claude-opus-5-5"),
            Param(
                ("ANTHROPIC_EFFORT",),
                "How much Claude thinks when writing advice: low, medium or high.",
                "medium",
            ),
            Param(("ANTHROPIC_EXTRACT_EFFORT",), "How much Claude thinks when reading values.", "low"),
            Param(("ANTHROPIC_MAX_TOKENS",), "Upper limit on the length of one reply.", "16000"),
            Param(("ANTHROPIC_TIMEOUT_SECONDS",), "Time limit for Claude value reading.", "60"),
            Param(("ANTHROPIC_CONSULTATION_TIMEOUT_SECONDS",), "Time limit for Claude advice.", "180"),
        ),
    ),
    (
        "Database and tracing",
        "MongoDB is the app's only database.",
        (
            Param(
                ("MONGODB_URL", "MONGODB_URL_Storing"),
                "Connection string of the app's MongoDB (reports, users, uploads, traces).",
                "mongodb://localhost:27017/",
                True,
            ),
            Param(
                ("MONGODB_DB", "MONGODB_DB_Storing"),
                "Name of the database inside that server.",
                "smart_lab_report",
            ),
            Param(("LATENCY_TRACE",), "Writes request timings into report_trace. Off in tests.", "true"),
            Param(
                ("TENANT_ID", "TENANT_ID_Storing"),
                "Label on every trace: which organisation this deployment serves.",
                "default",
            ),
            Param(
                ("FACILITY_ID", "FACILITY_ID_Storing"),
                "Label on every trace: which lab or clinic this deployment serves.",
                "default",
            ),
        ),
    ),
    (
        "OCR, rules and limits",
        "How text is read, and how often actions are allowed. Uploads are read in memory and never stored.",
        (
            Param(("MAX_UPLOAD_MB",), "Largest allowed upload, in megabytes.", "15"),
            Param(
                ("TESSDATA_DIR",),
                "Folder with OCR language data, if not in the default place.",
                "system default",
            ),
            Param(
                ("BORDERLINE_PCT",),
                "How close to a limit a value must be to count as borderline (0.10 = 10%).",
                "0.10",
            ),
            Param(("RATE_LIMIT_UPLOAD",), "Maximum uploads allowed in a time window.", "10/minute"),
            Param(
                ("RATE_LIMIT_GENERATE",), "Maximum report generations allowed in a time window.", "5/minute"
            ),
            Param(("RATE_LIMIT_LOGIN",), "Maximum sign-in attempts allowed in a time window.", "5/minute"),
        ),
    ),
)

_ENV_FILES = (PROJECT_ROOT / ".env", PROJECT_ROOT / ".env.local")


def _environment() -> dict[str, str]:
    """Settings as the app sees them: process environment over .env.local over .env (keys upper-cased)."""
    merged: dict[str, str] = {}
    for path in _ENV_FILES:
        if Path(path).is_file():
            for key, value in dotenv_values(path).items():
                if value is not None:
                    merged[key.upper()] = value
    for key, value in os.environ.items():
        merged[key.upper()] = value
    return merged


def build_groups() -> list[tuple[str, str, list[Row]]]:
    env = _environment()
    out: list[tuple[str, str, list[Row]]] = []
    for title, intro, params in GROUPS:
        rows: list[Row] = []
        for p in params:
            value = next((env[n.upper()] for n in p.names if (env.get(n.upper()) or "").strip()), None)
            name = p.names[0]
            if value is None:
                rows.append(Row(name, p.summary, p.default, "not set", False))
            elif p.secret:
                rows.append(Row(name, p.summary, p.default, "set (hidden)", True))
            else:
                rows.append(Row(name, p.summary, p.default, value.strip(), True))
        out.append((title, intro, rows))
    return out
