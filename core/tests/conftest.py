# core/tests/conftest.py
from __future__ import annotations

from typing import Any, Tuple, Callable, cast

import pytest
from django.contrib.auth import get_user_model
from rest_framework.test import APIClient


@pytest.fixture
def api_client_factory() -> Callable[[bool], Tuple[APIClient, object]]:
    """
    Returns a function that creates an authenticated APIClient and user.

    Usage in tests:
        client, user = api_client_factory(is_admin=True)
    """
    def _make(is_admin: bool = False) -> Tuple[APIClient, object]:
        U = get_user_model()
        mgr = cast(Any, U.objects)
        if is_admin:
            user = mgr.create_superuser(  # type: ignore[attr-defined]
                username="admin_test", email="admin@test.io", password="pass"
            )
        else:
            user = mgr.create_user(       # type: ignore[attr-defined]
                username="user_test", email="user@test.io", password="pass"
            )
        client = APIClient()
        client.force_authenticate(user=user)
        return client, user
    return _make


# Optional convenience fixture that mirrors your older "api_client()" helper.
# If your tests call "api_client()" directly (not as a pytest fixture), keep
# your existing helper in core/tests/utils; otherwise you can use this.
@pytest.fixture
def api_client(api_client_factory):
    client, user = api_client_factory(is_admin=False)
    return client, user


@pytest.fixture
def admin_client(api_client_factory):
    client, user = api_client_factory(is_admin=True)
    return client, user
