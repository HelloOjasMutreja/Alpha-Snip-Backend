import logging

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import InterfaceError, OperationalError
from starlette.exceptions import HTTPException as StarletteHTTPException

log = logging.getLogger("snip")


class AppError(Exception):
    """Raise for errors we expect: raise AppError(409, "WORKSPACE_EXISTS", "...")"""

    def __init__(self, status_code: int, code: str, message: str, fields: dict | None = None):
        self.status_code = status_code
        self.code = code
        self.message = message
        self.fields = fields  # optional per-field messages, same shape as validation errors


def error_response(status_code: int, code: str, message: str, fields: dict | None = None):
    body = {"code": code, "message": message}
    if fields:
        body["fields"] = fields
    return JSONResponse(status_code=status_code, content={"error": body})


def register_error_handlers(app: FastAPI) -> None:
    # 1. Errors we raise on purpose.
    @app.exception_handler(AppError)
    async def app_error(request: Request, exc: AppError):
        return error_response(exc.status_code, exc.code, exc.message, exc.fields)

    # 2. The body failed Pydantic validation.
    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError):
        fields = {}
        for err in exc.errors():
            path = [str(p) for p in err["loc"] if p != "body"]
            key = ".".join(path) or "form"  # model_validator errors have no field name
            fields.setdefault(key, err["msg"].removeprefix("Value error, "))
        return error_response(422, "VALIDATION_ERROR", "Some fields need fixing.", fields)

    # 3. Unknown URL (404), wrong method (405), and any HTTPException we raise.
    @app.exception_handler(StarletteHTTPException)
    async def http_error(request: Request, exc: StarletteHTTPException):
        codes = {404: "NOT_FOUND", 405: "METHOD_NOT_ALLOWED"}
        return error_response(exc.status_code, codes.get(exc.status_code, "HTTP_ERROR"), str(exc.detail))

    # 4. Postgres unreachable: down, refused, or the connection dropped.
    async def db_unavailable(request: Request, exc: Exception):
        log.error("Database unavailable: %r", exc)
        return error_response(503, "DB_UNAVAILABLE", "The service is temporarily unavailable. Try again shortly.")

    for exc_type in (OSError, OperationalError, InterfaceError):
        app.add_exception_handler(exc_type, db_unavailable)

    # 5. Anything else is a bug: log the full traceback, show the user nothing internal.
    @app.exception_handler(Exception)
    async def unexpected(request: Request, exc: Exception):
        log.exception("Unhandled error on %s %s", request.method, request.url.path)
        return error_response(500, "INTERNAL_ERROR", "Something went wrong on our side.")