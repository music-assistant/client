"""Tests for the sign-in helpers that run before a client is connected."""

import base64
import hashlib
import re
from collections.abc import AsyncGenerator, Awaitable, Callable
from types import SimpleNamespace
from typing import Any

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer
from music_assistant_models.errors import MusicAssistantError, RateLimited

from music_assistant_client import (
    exchange_code,
    generate_pkce_pair,
    get_authorization_url,
    get_sign_in_methods,
)
from music_assistant_client.exceptions import CannotConnect, InvalidServerVersion

METHODS = [{"provider_id": "builtin", "provider_type": "builtin", "requires_redirect": False}]
STARTED = {
    "authorization_url": "https://id.example.com/authorize",
    "state": "state_1",
    "expires_at": "2026-12-26T12:00:00+00:00",
}
NOT_STARTED = {"authorization_url": None, "error": "Invalid return_url"}
SIGNED_IN = {"success": True, "access_token": "token_1", "user": {"user_id": "user_1"}}
EXPIRED = {"success": False, "error": "Expired", "translation_key": "sign_in_expired"}

type Call = Callable[[str], Awaitable[object]]


def _start(url: str) -> Awaitable[object]:
    return get_authorization_url(url, "oidc_1", "myapp://callback", "challenge_1")


@pytest.fixture
async def server() -> AsyncGenerator[SimpleNamespace]:
    """Run a server that records each API request and gives the answer that is set on it."""
    fake = SimpleNamespace(requests=[], answer=web.json_response(None))

    async def handle(request: web.Request) -> web.Response:
        fake.requests.append(await request.json())
        answer: web.Response = fake.answer
        return answer

    app = web.Application()
    app.router.add_post("/api", handle)
    async with TestServer(app) as test_server:
        fake.url = str(test_server.make_url("/"))
        yield fake


def test_generate_pkce_pair() -> None:
    """The challenge is the S256 of a new verifier that is valid for RFC 7636."""
    verifier, challenge = generate_pkce_pair()
    assert re.fullmatch(r"[A-Za-z0-9._~-]{43,128}", verifier)
    assert re.fullmatch(r"[A-Za-z0-9_-]{43}", challenge)
    assert base64.urlsafe_b64decode(f"{challenge}=") == hashlib.sha256(verifier.encode()).digest()
    assert generate_pkce_pair()[0] != verifier


@pytest.mark.parametrize("trailing_slash", [True, False])
@pytest.mark.parametrize(
    ("call", "command", "args", "answer"),
    [
        pytest.param(get_sign_in_methods, "auth/providers", {}, METHODS, id="methods"),
        pytest.param(
            _start,
            "auth/authorization_url",
            {
                "provider_id": "oidc_1",
                "return_url": "myapp://callback",
                "code_challenge": "challenge_1",
                "code_challenge_method": "S256",
            },
            STARTED,
            id="authorization_url",
        ),
        pytest.param(
            _start,
            "auth/authorization_url",
            {
                "provider_id": "oidc_1",
                "return_url": "myapp://callback",
                "code_challenge": "challenge_1",
                "code_challenge_method": "S256",
            },
            NOT_STARTED,
            id="authorization_url_refused",
        ),
        pytest.param(
            lambda url: exchange_code(url, "state_1", "code_1", "verifier_1", "My app"),
            "auth/exchange",
            {
                "state": "state_1",
                "code": "code_1",
                "code_verifier": "verifier_1",
                "device_name": "My app",
            },
            SIGNED_IN,
            id="exchange",
        ),
        pytest.param(
            lambda url: exchange_code(url, "state_1", "code_1", "verifier_1"),
            "auth/exchange",
            {
                "state": "state_1",
                "code": "code_1",
                "code_verifier": "verifier_1",
                "device_name": None,
            },
            EXPIRED,
            id="exchange_failed",
        ),
    ],
)
async def test_command_is_sent_and_its_answer_returned(
    server: SimpleNamespace,
    call: Call,
    command: str,
    args: dict[str, Any],
    answer: Any,
    trailing_slash: bool,
) -> None:
    """Each helper sends its command without a token and returns what the server answers."""
    server.answer = web.json_response(answer)
    url = server.url if trailing_slash else server.url.rstrip("/")
    assert await call(url) == answer
    (request,) = server.requests
    assert request["command"] == command
    assert request["args"] == args


async def test_a_server_that_ignores_the_challenge_is_refused(server: SimpleNamespace) -> None:
    """An older server would return the browser with the access token instead of a code."""
    server.answer = web.json_response({"authorization_url": "https://id.example.com/authorize"})
    with pytest.raises(InvalidServerVersion):
        await _start(server.url)


@pytest.mark.parametrize(
    ("answer", "error"),
    [
        pytest.param(
            {"error_code": RateLimited.error_code, "details": "Too many"}, RateLimited, id="known"
        ),
        pytest.param(
            {"error_code": 987654, "details": "Too many"}, MusicAssistantError, id="unknown"
        ),
    ],
)
async def test_an_error_of_the_server_is_raised(
    server: SimpleNamespace, answer: dict[str, Any], error: type[Exception]
) -> None:
    """An error the server answers with is raised as its own type."""
    server.answer = web.json_response(answer, status=429)
    with pytest.raises(error, match="Too many") as raised:
        await _start(server.url)
    assert raised.type is error


async def test_an_unusable_answer_is_a_connection_error(server: SimpleNamespace) -> None:
    """An answer that is not of the API is reported as a failure to connect."""
    server.answer = web.Response(status=503, text="Setup required")
    with pytest.raises(CannotConnect, match="503"):
        await get_sign_in_methods(server.url)
