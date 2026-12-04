import os

from fastapi import Request
from fastapi.responses import JSONResponse


def unauthorized() -> JSONResponse:
    return JSONResponse({"error": "Unauthorized"}, status_code=401)


def is_authorized(request: Request) -> bool:
    expected = os.environ.get("INTERNAL_API_KEY")
    if not expected:
        return False
    return request.headers.get("x-internal-api-key") == expected
