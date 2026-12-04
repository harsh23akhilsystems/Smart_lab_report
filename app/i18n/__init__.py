"""Static patient-facing strings (English / Hindi). Numbers, units and codes stay in Latin script."""

import json
from collections.abc import Callable
from functools import lru_cache
from pathlib import Path
from typing import Any

LANGS = ("en", "hi")
_DIR = Path(__file__).resolve().parent


@lru_cache(maxsize=4)
def _load(lang: str) -> dict[str, str]:
    data: dict[str, str] = json.loads((_DIR / f"{lang}.json").read_text(encoding="utf-8"))
    return data


def translator(lang: str) -> Callable[..., str]:
    lang = lang if lang in LANGS else "en"
    primary, fallback = _load(lang), _load("en")

    def t(key: str, **kw: Any) -> str:
        if kw.get("n") == 1 and (f"{key}.one" in primary or f"{key}.one" in fallback):
            key = f"{key}.one"  # singular wording: "1 value to review"
        s = primary.get(key) or fallback.get(key) or key
        return s.format(**kw) if kw else s

    return t
