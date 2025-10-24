# core/utils/exceptions.py
from rest_framework.views import exception_handler
from rest_framework.exceptions import (
    ValidationError,
    NotAuthenticated,
    PermissionDenied,
    NotFound,
    Throttled,
    ParseError,
)
from core.utils.api import err


def api_exception_handler(exc, context):
    """
    Wrap DRF exceptions into our unified error shape:
    {
      "status": "error",
      "error": {"message": "...", "code": "..."},
      "data": {...}  # optional extras (e.g., field errors, retry_after)
    }
    """
    # Let DRF build the default response (status code, default payload)
    response = exception_handler(exc, context)

    # Non-DRF / unhandled → generic 500
    if response is None:
        return err("Internal server error", code="SERVER_ERROR", status=500)

    status_code = response.status_code
    data = response.data

    # Validation errors → include field-level info in data
    if isinstance(exc, ValidationError):
        return err("Validation error", code="VALIDATION_ERROR", status=status_code, data=data)

    # Auth/permission/not-found
    if isinstance(exc, NotAuthenticated):
        return err("Authentication credentials were not provided.", code="NOT_AUTHENTICATED", status=status_code)

    if isinstance(exc, PermissionDenied):
        return err("You do not have permission to perform this action.", code="PERMISSION_DENIED", status=status_code)

    if isinstance(exc, NotFound):
        return err("Not found.", code="NOT_FOUND", status=status_code)

    # Throttling → expose server hint for retry
    if isinstance(exc, Throttled):
        extra = {}
        wait_secs = getattr(exc, "wait", None)  # type: ignore[attr-defined]
        if wait_secs is not None:
            extra["retry_after"] = wait_secs
        return err("Request was throttled. Try again later.", code="THROTTLED", status=status_code, data=extra or None)

    # Parse errors
    if isinstance(exc, ParseError):
        return err("Malformed request.", code="PARSE_ERROR", status=status_code)

    # Fallback for other APIException types
    detail = None
    if isinstance(data, dict):
        detail = data.get("detail")
    message = str(detail or getattr(exc, "detail", None) or "Request error")
    default_code = getattr(exc, "default_code", None)
    code = str(default_code).upper() if default_code else "ERROR"

    return err(message, code=code, status=status_code)
