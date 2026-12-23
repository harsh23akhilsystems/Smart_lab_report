"""The current request's public id and the private words to mask in its logs.

Set by src/app/routers/api/middleware.py for every request; worker threads see the same values
(copied context). Outside a request (CLI, scheduler) there is no id.
"""

import secrets
from contextvars import ContextVar, Token

_request_id: ContextVar[str | None] = ContextVar("request_id", default=None)
_private: ContextVar[set[str] | None] = ContextVar("private_words", default=None)


def new_request_id() -> str:
    return f"req_{secrets.token_hex(8)}"


def request_id() -> str | None:
    return _request_id.get()


def begin(rid: str) -> tuple[Token[str | None], Token[set[str] | None]]:
    return _request_id.set(rid), _private.set(set())


def end(tokens: tuple[Token[str | None], Token[set[str] | None]]) -> None:
    _request_id.reset(tokens[0])
    _private.reset(tokens[1])


def keep_private(*words: str | None) -> None:
    """Patient names seen by this request: masked if any log line of the request contains them."""
    known = _private.get()
    if known is not None:
        known.update(w.strip() for w in words if w and len(w.strip()) >= 3)


def private_words() -> set[str]:
    return _private.get() or set()
