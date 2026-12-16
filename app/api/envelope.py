"""The one response format of every JSON endpoint.

Success: {requestId, status: "success", data, meta}. Error: {requestId, status: "error", error, meta}.
`data` is always a model from app/api/schemas.py: its fields are the allowlist. Nothing else can leave:
the response is built by copying those fields, never by passing an internal or provider object through.
"""

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Literal

from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel

from app.request_context import new_request_id, request_id

API_VERSION = "v1"
API_PREFIX = "/api/v1"


class CamelModel(BaseModel):
    """camelCase in JSON, snake_case in Python; unknown fields are an error in both directions."""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, extra="forbid")


class ErrorCode(StrEnum):
    VALIDATION_ERROR = "VALIDATION_ERROR"
    UNAUTHORIZED = "UNAUTHORIZED"
    FORBIDDEN = "FORBIDDEN"
    NOT_FOUND = "NOT_FOUND"
    CONFLICT = "CONFLICT"
    RATE_LIMITED = "RATE_LIMITED"
    PROCESSING_FAILED = "PROCESSING_FAILED"
    SERVICE_UNAVAILABLE = "SERVICE_UNAVAILABLE"
    INTERNAL_ERROR = "INTERNAL_ERROR"


HTTP_STATUS: dict[ErrorCode, int] = {
    ErrorCode.VALIDATION_ERROR: 400,
    ErrorCode.UNAUTHORIZED: 401,
    ErrorCode.FORBIDDEN: 403,
    ErrorCode.NOT_FOUND: 404,
    ErrorCode.CONFLICT: 409,
    ErrorCode.RATE_LIMITED: 429,
    ErrorCode.PROCESSING_FAILED: 422,
    ErrorCode.SERVICE_UNAVAILABLE: 503,
    ErrorCode.INTERNAL_ERROR: 500,
}
DEFAULT_MESSAGE: dict[ErrorCode, str] = {
    ErrorCode.VALIDATION_ERROR: "Some fields are invalid.",
    ErrorCode.UNAUTHORIZED: "Please sign in.",
    ErrorCode.FORBIDDEN: "You do not have access to this.",
    ErrorCode.NOT_FOUND: "Not found.",
    ErrorCode.CONFLICT: "This request conflicts with the current state.",
    ErrorCode.RATE_LIMITED: "Too many requests. Please wait a minute and try again.",
    ErrorCode.PROCESSING_FAILED: "We could not process this request.",
    ErrorCode.SERVICE_UNAVAILABLE: "The service is temporarily unavailable. Please try again.",
    ErrorCode.INTERNAL_ERROR: "Something went wrong. Please try again.",
}
# HTTP statuses raised elsewhere (framework, shared guards) → our closed list of codes.
_CODE_FOR_STATUS: dict[int, ErrorCode] = {
    **{status: code for code, status in HTTP_STATUS.items()},
    405: ErrorCode.NOT_FOUND,  # a wrong method must not confirm that the path exists
    410: ErrorCode.NOT_FOUND,
    413: ErrorCode.VALIDATION_ERROR,
    415: ErrorCode.VALIDATION_ERROR,
    502: ErrorCode.SERVICE_UNAVAILABLE,
    504: ErrorCode.SERVICE_UNAVAILABLE,
}


def code_for_status(status: int) -> ErrorCode:
    known = _CODE_FOR_STATUS.get(status)
    if known is not None:
        return known
    return ErrorCode.VALIDATION_ERROR if 400 <= status < 500 else ErrorCode.INTERNAL_ERROR


class Meta(CamelModel):
    api_version: Literal["v1"] = "v1"
    timestamp: str = Field(examples=["2026-12-16T11:20:00Z"])


class ErrorDetail(CamelModel):
    field: str = Field(examples=["labs[0].value"])
    issue: str = Field(examples=["must be a number"])


class ErrorBody(CamelModel):
    code: ErrorCode
    message: str
    details: list[ErrorDetail] = Field(default_factory=list)


class Success[T: CamelModel](CamelModel):
    request_id: str = Field(examples=["req_8f2c1a9e0b7d4c11"])
    status: Literal["success"] = "success"
    data: T
    meta: Meta


class Failure(CamelModel):
    request_id: str = Field(examples=["req_8f2c1a9e0b7d4c11"])
    status: Literal["error"] = "error"
    error: ErrorBody
    meta: Meta


class ApiError(Exception):
    """An expected failure. `message` and `details` are shown to the client: plain words only, never an
    exception text, a path or a service name."""

    def __init__(
        self, code: ErrorCode, message: str | None = None, details: list[ErrorDetail] | None = None
    ) -> None:
        super().__init__(code.value)
        self.code = code
        self.message = message or DEFAULT_MESSAGE[code]
        self.details = details or []


def _meta() -> Meta:
    return Meta(timestamp=datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"))


def ok[T: CamelModel](data: T) -> Success[T]:
    return Success(request_id=request_id() or new_request_id(), data=data, meta=_meta())


def error_body(code: ErrorCode, message: str | None, details: list[ErrorDetail] | None) -> dict[str, Any]:
    body = ErrorBody(code=code, message=message or DEFAULT_MESSAGE[code], details=details or [])
    failure = Failure(request_id=request_id() or new_request_id(), error=body, meta=_meta())
    return failure.model_dump(mode="json", by_alias=True)


def error_response(
    code: ErrorCode, message: str | None = None, details: list[ErrorDetail] | None = None
) -> JSONResponse:
    return JSONResponse(error_body(code, message, details), status_code=HTTP_STATUS[code])
