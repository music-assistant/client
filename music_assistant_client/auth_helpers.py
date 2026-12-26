"""Authentication helpers for Music Assistant Client."""

from __future__ import annotations

import base64
import hashlib
import logging
import secrets
import uuid
from typing import TYPE_CHECKING, Any

import aiohttp
from music_assistant_models.api import ServerInfoMessage
from music_assistant_models.auth import User
from music_assistant_models.errors import ERROR_MAP, LoginFailed, MusicAssistantError

from .client import MusicAssistantClient
from .exceptions import CannotConnect, InvalidServerVersion

if TYPE_CHECKING:
    from ssl import SSLContext

    from aiohttp import ClientSession

LOGGER = logging.getLogger(__name__)


async def login(
    server_url: str,
    username: str,
    password: str,
    aiohttp_session: ClientSession | None = None,
    ssl_context: SSLContext | None = None,
) -> tuple[User, str]:
    """
    Log in to a Music Assistant server with username and password.

    This uses the HTTP REST endpoint /auth/login which is the only auth endpoint
    available without an existing token.

    Args:
        server_url: The base URL of the Music Assistant server
        username: The username to authenticate with
        password: The password to authenticate with
        aiohttp_session: Optional aiohttp session to use
        ssl_context: Optional SSL context for HTTPS connections

    Returns:
        A tuple of (User, access_token)

    Raises:
        LoginFailed: If authentication fails
        CannotConnect: If unable to connect to server
    """
    # Ensure we have a session
    session_provided = aiohttp_session is not None
    if aiohttp_session:
        session = aiohttp_session
    else:
        # Create session with SSL context if provided
        connector = aiohttp.TCPConnector(ssl=ssl_context) if ssl_context else None
        session = aiohttp.ClientSession(connector=connector)

    # Normalize server URL
    if not server_url.endswith("/"):
        server_url = f"{server_url}/"

    try:
        # Send login request.
        # Recent servers (~API 2.8.4+) read credentials from a nested
        # "credentials" object; older servers read the flat username/password
        # fields. Send both shapes so the client works across server versions.
        async with session.post(
            f"{server_url}auth/login",
            json={
                "username": username,
                "password": password,
                "credentials": {"username": username, "password": password},
            },
        ) as response:
            if response.status == 401:
                msg = "Invalid username or password"
                raise LoginFailed(msg)

            if response.status != 200:
                msg = f"Login failed with status {response.status}"
                raise CannotConnect(Exception(msg))

            data = await response.json()
            user = User.from_dict(data["user"])
            # Recent servers return the token under "token"; older servers used
            # "access_token". Accept either for backward compatibility.
            access_token = data.get("token", data.get("access_token"))
            if access_token is None:
                msg = "Login response did not contain an access token"
                raise LoginFailed(msg)

            LOGGER.info("Successfully logged in as %s", username)
            return user, access_token

    except aiohttp.ClientError as err:
        raise CannotConnect(err) from err
    finally:
        if not session_provided:
            await session.close()


async def login_with_token(
    server_url: str,
    username: str,
    password: str,
    token_name: str = "Music Assistant Client",  # noqa: S107
    aiohttp_session: ClientSession | None = None,
    ssl_context: SSLContext | None = None,
) -> tuple[User, str]:
    """
    Login and immediately create a long-lived token.

    This is a convenience method that:
    1. Logs in with username/password to get a session token
    2. Connects a MusicAssistantClient with that token
    3. Creates a long-lived token via the API
    4. Returns the user and long-lived token

    Args:
        server_url: The base URL of the Music Assistant server
        username: The username to authenticate with
        password: The password to authenticate with
        token_name: A friendly name for the token (default: "Music Assistant Client")
        aiohttp_session: Optional aiohttp session to use
        ssl_context: Optional SSL context for HTTPS connections

    Returns:
        A tuple of (User, long_lived_token)

    Raises:
        LoginFailed: If authentication fails
        CannotConnect: If unable to connect to server
    """
    # First, login to get access token
    user, access_token = await login(server_url, username, password, aiohttp_session, ssl_context)

    # Create a client with the session token and create a long-lived token
    long_lived_token = await create_long_lived_token(
        server_url, access_token, token_name, aiohttp_session, ssl_context
    )
    return user, long_lived_token


async def create_long_lived_token(
    server_url: str,
    access_token: str,
    token_name: str = "Music Assistant Client",  # noqa: S107
    aiohttp_session: ClientSession | None = None,
    ssl_context: SSLContext | None = None,
) -> str:
    """
    Create a long-lived token using an existing session token.

    Args:
        server_url: The base URL of the Music Assistant server
        access_token: An existing session token (from login)
        token_name: A friendly name for the token (default: "Music Assistant Client")
        aiohttp_session: Optional aiohttp session to use
        ssl_context: Optional SSL context for HTTPS connections

    Returns:
        The long-lived token string

    Raises:
        CannotConnect: If unable to connect to server
    """
    async with MusicAssistantClient(
        server_url, aiohttp_session, access_token, ssl_context
    ) as client:
        long_lived_token = await client.auth.create_token(token_name)
        LOGGER.info("Successfully created long-lived token: %s", token_name)
        return long_lived_token


async def get_server_info(
    server_url: str,
    aiohttp_session: ClientSession | None = None,
    ssl_context: SSLContext | None = None,
) -> ServerInfoMessage:
    """
    Get server information from the /info endpoint.

    This endpoint does not require authentication and can be used to check
    server availability and get basic server information like version and schema.

    Args:
        server_url: The base URL of the Music Assistant server
        aiohttp_session: Optional aiohttp session to use
        ssl_context: Optional SSL context for HTTPS connections

    Returns:
        ServerInfoMessage with server details

    Raises:
        CannotConnect: If unable to connect to server
    """
    # Ensure we have a session
    session_provided = aiohttp_session is not None
    if aiohttp_session:
        session = aiohttp_session
    else:
        # Create session with SSL context if provided
        connector = aiohttp.TCPConnector(ssl=ssl_context) if ssl_context else None
        session = aiohttp.ClientSession(connector=connector)

    # Normalize server URL
    if not server_url.endswith("/"):
        server_url = f"{server_url}/"

    try:
        async with session.get(f"{server_url}info") as response:
            if response.status != 200:
                msg = f"Failed to get server info with status {response.status}"
                raise CannotConnect(Exception(msg))

            data = await response.json()
            return ServerInfoMessage.from_dict(data)

    except aiohttp.ClientError as err:
        raise CannotConnect(err) from err
    finally:
        if not session_provided:
            await session.close()


def generate_pkce_pair() -> tuple[str, str]:
    """
    Generate the PKCE pair (RFC 7636) of one sign-in at an identity provider.

    Returns the code verifier, to keep secret until exchange_code, and its S256 code
    challenge for get_authorization_url.
    """
    # 96 random bytes encode to 128 characters, the longest verifier RFC 7636 allows
    code_verifier = secrets.token_urlsafe(96)
    digest = hashlib.sha256(code_verifier.encode()).digest()
    return code_verifier, base64.urlsafe_b64encode(digest).rstrip(b"=").decode()


async def get_sign_in_methods(
    server_url: str,
    aiohttp_session: ClientSession | None = None,
    ssl_context: SSLContext | None = None,
) -> list[dict[str, Any]]:
    """
    Get the ways to sign in to a Music Assistant server.

    Each method has a provider_id, provider_type, requires_redirect and supports_remote_app.
    A method of an identity provider also has the name and icon of its sign-in button. A method
    that requires a redirect is started with get_authorization_url.

    :param server_url: The base URL of the Music Assistant server.
    :param aiohttp_session: Optional aiohttp session to use.
    :param ssl_context: Optional SSL context for HTTPS connections.
    :raises CannotConnect: If unable to connect to the server.
    """
    result: list[dict[str, Any]] = await _send_command(
        server_url, "auth/providers", {}, aiohttp_session, ssl_context
    )
    return result


async def get_authorization_url(
    server_url: str,
    provider_id: str,
    return_url: str,
    code_challenge: str,
    aiohttp_session: ClientSession | None = None,
    ssl_context: SSLContext | None = None,
) -> dict[str, str | None]:
    """
    Start a sign-in at an identity provider and get the URL to open in the browser.

    Requires a server with API schema 142 or later. The answer has the authorization_url, the
    state of the sign-in (for exchange_code) and when it expires (expires_at, ISO 8601). If the
    sign-in can not be started, authorization_url is None and error tells why.

    :param server_url: The base URL of the Music Assistant server.
    :param provider_id: The provider_id of the method, as returned by get_sign_in_methods.
    :param return_url: The URL the browser returns to. Its query gets the state and either the
        code for exchange_code, or the error (a translation key) and error_description.
    :param code_challenge: The code challenge of generate_pkce_pair.
    :param aiohttp_session: Optional aiohttp session to use.
    :param ssl_context: Optional SSL context for HTTPS connections.
    :raises InvalidServerVersion: If the server is too old to complete the sign-in with a code.
    :raises RateLimited: If too many sign-ins are pending on the server.
    :raises CannotConnect: If unable to connect to the server.
    """
    result: dict[str, str | None] = await _send_command(
        server_url,
        "auth/authorization_url",
        {
            "provider_id": provider_id,
            "return_url": return_url,
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
        },
        aiohttp_session,
        ssl_context,
    )
    # a server that does not know code_challenge ignores it and would put the access token
    # itself in the return URL
    if result.get("authorization_url") and not result.get("state"):
        msg = "The Music Assistant Server is too old to complete a sign-in with a code."
        raise InvalidServerVersion(msg)
    return result


async def exchange_code(
    server_url: str,
    state: str,
    code: str,
    code_verifier: str,
    device_name: str | None = None,
    aiohttp_session: ClientSession | None = None,
    ssl_context: SSLContext | None = None,
) -> dict[str, Any]:
    """
    Complete a sign-in at an identity provider, for an access token.

    The answer has success True, the access_token and the user (user_id, username,
    display_name, role and has_password), or success False with the error and, for a known
    reason, its translation_key. A code works once: after a failure, start the sign-in again.

    :param server_url: The base URL of the Music Assistant server.
    :param state: The state of the sign-in, as returned by get_authorization_url.
    :param code: The code the browser returned with.
    :param code_verifier: The code verifier of generate_pkce_pair.
    :param device_name: Optional name for the token (e.g. "iPhone 15").
    :param aiohttp_session: Optional aiohttp session to use.
    :param ssl_context: Optional SSL context for HTTPS connections.
    :raises CannotConnect: If unable to connect to the server.
    """
    result: dict[str, Any] = await _send_command(
        server_url,
        "auth/exchange",
        {
            "state": state,
            "code": code,
            "code_verifier": code_verifier,
            "device_name": device_name,
        },
        aiohttp_session,
        ssl_context,
    )
    return result


async def _send_command(
    server_url: str,
    command: str,
    args: dict[str, Any],
    aiohttp_session: ClientSession | None,
    ssl_context: SSLContext | None,
) -> Any:
    """Send a command that needs no authentication over HTTP and return its result."""
    session_provided = aiohttp_session is not None
    if aiohttp_session:
        session = aiohttp_session
    else:
        connector = aiohttp.TCPConnector(ssl=ssl_context) if ssl_context else None
        session = aiohttp.ClientSession(connector=connector)

    try:
        async with session.post(
            f"{server_url.rstrip('/')}/api",
            json={"message_id": uuid.uuid4().hex, "command": command, "args": args},
        ) as response:
            result = await response.json()
            if response.status == 200:
                return result
            # unknown codes (newer server) degrade to the generic error
            exc = ERROR_MAP.get(result.get("error_code"), MusicAssistantError)
            raise exc(result.get("details"))
    except aiohttp.ClientError as err:
        raise CannotConnect(err) from err
    finally:
        if not session_provided:
            await session.close()
