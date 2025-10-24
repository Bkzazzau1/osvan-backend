# core/utils/idempotent.py
from __future__ import annotations

import json
from functools import wraps
from typing import Callable, Iterable, Optional, Tuple, Union, TYPE_CHECKING

from django.apps import apps
from django.db import transaction
from django.http import HttpResponse, JsonResponse
from rest_framework.response import Response

if TYPE_CHECKING:
    from core.models import IdempotencyKey as IdempotencyKeyModel  # noqa: F401


def _get_idem_model():
    """Resolve the IdempotencyKey model at runtime without import cycles."""
    return apps.get_model("core", "IdempotencyKey")


def _extract_data_and_status(resp: Union[Response, HttpResponse, object]) -> Tuple[dict, int]:
    """
    Normalize different response types to (data_dict, status_code).
    """
    if isinstance(resp, Response):
        data = resp.data if getattr(resp, "data", None) is not None else {}
        return (data if isinstance(data, dict) else {"result": data}, resp.status_code or 200)

    if isinstance(resp, JsonResponse):
        try:
            data = json.loads((getattr(resp, "content", b"") or b"{}").decode() or "{}")
        except Exception:
            data = {"result": (getattr(resp, "content", b"") or b"").decode(errors="ignore")}
        return (data if isinstance(data, dict) else {"result": data}, resp.status_code or 200)

    if isinstance(resp, HttpResponse):
        try:
            data = json.loads((getattr(resp, "content", b"") or b"{}").decode() or "{}")
        except Exception:
            data = {"result": (getattr(resp, "content", b"") or b"").decode(errors="ignore")}
        return (data if isinstance(data, dict) else {"result": data}, resp.status_code or 200)

    return ({"result": str(resp)}, 200)


def _default_key_getter(request) -> Optional[str]:
    """Pull idempotency key from header, if present."""
    return request.headers.get("Idempotency-Key")


def idempotent(
    unsafe_methods: Iterable[str] = ("POST", "PUT", "PATCH", "DELETE"),
    *,
    key_getter: Callable = _default_key_getter,
):
    """
    Ensure replays with the same key return the original response.
    Works on both CBV methods and FBV.

    Usage (CBV):
        class TransferView(APIView):
            @idempotent()
            def post(self, request): ...

    Usage (FBV):
        @idempotent()
        def create_transfer(request): ...

    Notes:
    • If no key is provided by the client, the decorator pass-throughs (no caching).
    • Key is scoped to (user, key). Anonymous requests scope to key only.
    """
    unsafe_set = {m.upper() for m in unsafe_methods}
    IdempotencyKey = _get_idem_model()

    def deco(view_func: Callable):
        @wraps(view_func)
        def wrapper(*args, **kwargs):
            # Determine if CBV method or FBV:
            # - CBV: args[0] is self, args[1] is request
            # - FBV: args[0] is request
            if not args:
                return view_func(*args, **kwargs)

            if hasattr(args[0], "META"):
                # FBV: (request, *rest)
                request = args[0]
                self_obj = None
                rest = args[1:]
            else:
                # CBV: (self, request, *rest)
                self_obj = args[0]
                if len(args) < 2:
                    return view_func(*args, **kwargs)
                request = args[1]
                rest = args[2:]

            # Skip safe methods unless explicitly included
            if request.method.upper() not in unsafe_set:
                return view_func(*args, **kwargs)

            key_raw: Optional[str] = key_getter(request)
            if not key_raw:
                # No key provided → act normally
                return view_func(*args, **kwargs)

            key = str(key_raw)[:200]  # enforce db length
            user = getattr(request, "user", None)
            user_obj = user if getattr(user, "is_authenticated", False) else None

            with transaction.atomic():
                existing = (
                    IdempotencyKey.objects
                    .select_for_update()
                    .filter(user=user_obj, key=key)
                    .first()
                )
                if existing:
                    cached = Response(existing.response_body or {}, status=existing.status_code or 200)
                    try:
                        cached["Idempotency-Key"] = key
                    except Exception:
                        pass
                    return cached

                # Call underlying view
                if self_obj is not None:
                    resp = view_func(self_obj, request, *rest, **kwargs)
                else:
                    resp = view_func(request, *rest, **kwargs)

                # Normalize + persist
                data, status_code = _extract_data_and_status(resp)
                IdempotencyKey.objects.create(
                    user=user_obj,
                    key=key,
                    method=request.method,
                    path=request.path,
                    status_code=status_code,
                    response_body=data or {},
                )

                # Echo key for debugging/clients
                if isinstance(resp, (Response, HttpResponse, JsonResponse)):
                    try:
                        resp["Idempotency-Key"] = key
                    except Exception:
                        pass

                return resp

        return wrapper

    return deco
