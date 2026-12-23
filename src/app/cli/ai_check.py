"""Check that the AI key and model work.   make ai-check   (or: uv run python -m app.cli.ai_check)

Sends one tiny JSON request. Prints provider, model and OK / the error — never the key.
"""

import json
import sys
import time

from app.core.config import get_settings
from app.services.ai.providers.registry import provider


def main() -> None:
    s = get_settings()
    key_var = provider(s).key_env
    print(f"provider : {s.ai_provider}")
    print(f"model    : {s.ai_model}")
    if not s.ai_enabled:
        print(f"result   : NO KEY — add {key_var}=... to .env.local, then restart the app.")
        sys.exit(1)
    try:
        client = provider(s).build(s, "extract")  # the same client the value reader uses
        t0 = time.monotonic()
        raw = client.complete(
            [
                {"role": "system", "content": 'Reply with JSON only: {"ok": true}'},
                {"role": "user", "content": "ping"},
            ]
        )
        ok = json.loads(raw).get("ok") is True
        print(f"result   : {'OK' if ok else 'UNEXPECTED REPLY'} ({int((time.monotonic() - t0) * 1000)} ms)")
        sys.exit(0 if ok else 1)
    except Exception as e:  # show the provider's message (it never contains our key)
        print(f"result   : FAILED — {type(e).__name__}: {str(e)[:300]}")
        if "model" in str(e).lower():
            print(
                f"hint     : model '{s.ai_model}' may not exist for your account; "
                f"set {s.ai_provider.upper()}_MODEL in .env.local."
            )
        sys.exit(1)


if __name__ == "__main__":
    main()
