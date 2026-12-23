"""Make an API key for a machine client of /api/v1:  uv run python -m app.cli.api_key user@example.com

Prints the key once. Only its hash goes into API_KEYS; the client gets the role of that user.
"""

import hashlib
import secrets
import sys


def main() -> None:
    if len(sys.argv) != 2 or "@" not in sys.argv[1]:
        sys.exit("usage: make api-key EMAIL=user@example.com (an existing user of this app)")
    key = f"slr_{secrets.token_urlsafe(32)}"
    print(f"Key for the client (shown once, send as X-API-Key):\n  {key}\n")
    print("Add to API_KEYS in .env.local (comma separated if there are more):")
    print(f"  {sys.argv[1].lower()}={hashlib.sha256(key.encode()).hexdigest()}")


if __name__ == "__main__":
    main()
