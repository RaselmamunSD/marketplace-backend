from typing import Any

from fastapi import Request
from fastapi.responses import JSONResponse


def get_request_id(request: Request | None) -> str:
    if request is None:
        return ""
    return getattr(request.state, "request_id", "")


def success_response(
    data: Any,
    *,
    request: Request | None = None,
    meta: dict[str, Any] | None = None,
    status_code: int = 200,
) -> JSONResponse:
    response_meta: dict[str, Any] = {"request_id": get_request_id(request)}
    if meta:
        response_meta.update(meta)
    return JSONResponse(
        status_code=status_code,
        content={"success": True, "data": data, "meta": response_meta},
    )


def envelope(
    data: Any,
    *,
    request: Request | None = None,
    meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    response_meta: dict[str, Any] = {"request_id": get_request_id(request)}
    if meta:
        response_meta.update(meta)
    return {"success": True, "data": data, "meta": response_meta}
