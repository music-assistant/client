"""Tests for the user account commands."""

from collections.abc import Awaitable, Callable
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from music_assistant_models.auth import AuthProviderType, User, UserIdentity

from music_assistant_client.auth import Auth

USER = User(user_id="user_1", username="john", role="user", email="john@example.com")
IDENTITY = UserIdentity(
    identity_id="identity_1",
    user_id="user_1",
    provider_type=AuthProviderType.OIDC,
    provider_id="oidc_1",
    provider_name="Example",
    issuer="https://id.example.com",
)

RESULTS: dict[str, Any] = {
    "auth/user/create": USER.to_dict(),
    "auth/user/update": USER.to_dict(),
    "auth/user/identities": [IDENTITY.to_dict()],
}

type Call = Callable[[Auth], Awaitable[object]]


def _auth() -> tuple[Auth, AsyncMock]:
    send_command = AsyncMock(side_effect=lambda command, **_: RESULTS.get(command))
    return Auth(SimpleNamespace(send_command=send_command)), send_command  # type: ignore[arg-type]


@pytest.mark.parametrize("user_id", [None, "user_1"])
async def test_get_identities(user_id: str | None) -> None:
    """The identities of the current or the given user come back as models."""
    auth, send_command = _auth()
    assert await auth.get_identities(user_id) == [IDENTITY]
    send_command.assert_awaited_once_with(
        "auth/user/identities", user_id=user_id, require_schema=143
    )


@pytest.mark.parametrize("user_id", [None, "user_1"])
async def test_unlink_identity(user_id: str | None) -> None:
    """An identity is unlinked from the current or the given user."""
    auth, send_command = _auth()
    await auth.unlink_identity("identity_1", user_id)
    send_command.assert_awaited_once_with(
        "auth/user/identity/unlink", identity_id="identity_1", user_id=user_id, require_schema=143
    )


@pytest.mark.parametrize(
    ("call", "command", "sent", "gate"),
    [
        pytest.param(
            lambda a: a.create_user("john", "secret123", "admin", "John", "http://avatar", ["p1"]),
            "auth/user/create",
            {
                "username": "john",
                "password": "secret123",
                "role": "admin",
                "display_name": "John",
                "avatar_url": "http://avatar",
                "player_filter": ["p1"],
                "email": None,
            },
            None,
            id="create_positional",
        ),
        pytest.param(
            lambda a: a.create_user("john", email="john@example.com"),
            "auth/user/create",
            {"username": "john", "password": None, "email": "john@example.com"},
            144,
            id="create_without_password",
        ),
        pytest.param(
            lambda a: a.create_user("john", "secret123", email="john@example.com"),
            "auth/user/create",
            {"password": "secret123", "email": "john@example.com"},
            144,
            id="create_with_password_and_email",
        ),
        pytest.param(
            # an older server changes the password without the current one
            lambda a: a.update_user(password="new-secret", current_password="old-secret"),  # noqa: S106
            "auth/user/update",
            {"password": "new-secret", "current_password": "old-secret", "email": None},
            None,
            id="update_own_password",
        ),
        pytest.param(
            lambda a: a.update_user("user_1", email=""),
            "auth/user/update",
            {"user_id": "user_1", "email": "", "current_password": None},
            144,
            id="update_clears_email",
        ),
    ],
)
async def test_user_account_arguments(
    call: Call, command: str, sent: dict[str, Any], gate: int | None
) -> None:
    """The arguments are sent, and only an email or no password needs a newer server."""
    auth, send_command = _auth()
    assert await call(auth) == USER
    send_command.assert_awaited_once()
    assert send_command.await_args is not None
    assert send_command.await_args.args == (command,)
    kwargs = send_command.await_args.kwargs
    assert {key: kwargs[key] for key in sent} == sent
    assert kwargs["require_schema"] == gate
