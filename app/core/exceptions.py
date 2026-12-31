import logging
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.responses import get_request_id

logger = logging.getLogger("aponbazar.errors")


class AppError(Exception):
    def __init__(
        self,
        code: str,
        message: str,
        *,
        status_code: int = 400,
        details: list[dict[str, Any]] | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.details = details or []
        self.headers = headers or {}


class UnauthorizedError(AppError):
    def __init__(self, code: str = "UNAUTHORIZED", message: str = "Authentication required.") -> None:
        super().__init__(code, message, status_code=401)


class ForbiddenError(AppError):
    def __init__(self, code: str = "PERMISSION_DENIED", message: str = "Access denied.") -> None:
        super().__init__(code, message, status_code=403)


class NotFoundError(AppError):
    def __init__(self, code: str = "NOT_FOUND", message: str = "Resource not found.") -> None:
        super().__init__(code, message, status_code=404)


class ConflictError(AppError):
    def __init__(self, code: str = "CONFLICT", message: str = "Resource conflict.") -> None:
        super().__init__(code, message, status_code=409)


class ValidationAppError(AppError):
    def __init__(
        self,
        code: str = "VALIDATION_ERROR",
        message: str = "Invalid request data.",
        details: list[dict[str, Any]] | None = None,
    ) -> None:
        super().__init__(code, message, status_code=422, details=details)


class RateLimitError(AppError):
    def __init__(self, retry_after: int = 60, message: str = "Too many requests.") -> None:
        super().__init__(
            "RATE_LIMITED",
            message,
            status_code=429,
            headers={"Retry-After": str(retry_after)},
        )


def register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def handle_app_error(request: Request, exc: AppError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            headers=exc.headers,
            content={
                "success": False,
                "error": {
                    "code": exc.code,
                    "message": exc.message,
                    "details": exc.details,
                },
                "meta": {"request_id": get_request_id(request)},
            },
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
        details = [
            {
                "field": ".".join(str(loc) for loc in err.get("loc", ())),
                "issue": err.get("msg", "Invalid value"),
            }
            for err in exc.errors()
        ]
        return JSONResponse(
            status_code=422,
            content={
                "success": False,
                "error": {
                    "code": "VALIDATION_ERROR",
                    "message": "Request validation failed.",
                    "details": details,
                },
                "meta": {"request_id": get_request_id(request)},
            },
        )

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_error(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = "NOT_FOUND" if exc.status_code == 404 else f"HTTP_{exc.status_code}"
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "success": False,
                "error": {
                    "code": code,
                    "message": str(exc.detail),
                    "details": [],
                },
                "meta": {"request_id": get_request_id(request)},
            },
        )

    @app.exception_handler(Exception)
    async def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
        logger.exception("Unhandled exception request_id=%s", get_request_id(request), exc_info=exc)
        return JSONResponse(
            status_code=500,
            content={
                "success": False,
                "error": {
                    "code": "INTERNAL_SERVER_ERROR",
                    "message": "An unexpected error occurred.",
                    "details": [],
                },
                "meta": {"request_id": get_request_id(request)},
            },
        )
