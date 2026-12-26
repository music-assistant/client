"""Music Assistant Client: Manage a Music Assistant server remotely."""

from .auth_helpers import (
    create_long_lived_token,
    exchange_code,
    generate_pkce_pair,
    get_authorization_url,
    get_server_info,
    get_sign_in_methods,
    login,
    login_with_token,
)
from .client import MusicAssistantClient

__all__ = [
    "MusicAssistantClient",
    "create_long_lived_token",
    "exchange_code",
    "generate_pkce_pair",
    "get_authorization_url",
    "get_server_info",
    "get_sign_in_methods",
    "login",
    "login_with_token",
]
