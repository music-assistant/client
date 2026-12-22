"""Music Assistant Client: Manage a Music Assistant server remotely."""

from __future__ import annotations

import asyncio
import base64
import binascii
import inspect
import logging
import urllib.parse
import uuid
from collections.abc import Callable, Coroutine
from typing import TYPE_CHECKING, Any, Self

if TYPE_CHECKING:
    from ssl import SSLContext

from music_assistant_models.api import (
    CommandMessage,
    ErrorResultMessage,
    EventMessage,
    ResultMessageBase,
    ServerInfoMessage,
    SuccessResultMessage,
    parse_message,
)
from music_assistant_models.enums import EventType, ImageType, ProviderIconVariant
from music_assistant_models.errors import (
    ERROR_MAP,
    AuthenticationFailed,
    AuthenticationRequired,
    MusicAssistantError,
)
from music_assistant_models.event import MassEvent
from music_assistant_models.provider import ProviderInstance, ProviderManifest

from .auth import Auth
from .config import Config
from .connection import WebsocketsConnection
from .constants import API_SCHEMA_VERSION
from .dashboard import Dashboard
from .exceptions import ConnectionClosed, InvalidServerVersion, InvalidState
from .metadata import Metadata
from .music import Music
from .player_queues import PlayerQueues
from .players import Players
from .statistics import Statistics

if TYPE_CHECKING:
    from concurrent.futures import Future
    from types import TracebackType

    from aiohttp import ClientSession
    from music_assistant_models.media_items import ItemMapping, MediaItemImage, MediaItemType
    from music_assistant_models.queue_item import QueueItem

EventCallBackType = Callable[[MassEvent], Coroutine[Any, Any, None] | None]
EventSubscriptionType = tuple[
    EventCallBackType, tuple[EventType, ...] | None, tuple[str, ...] | None
]


class MusicAssistantClient:
    """Manage a Music Assistant server remotely."""

    def __init__(
        self,
        server_url: str,
        aiohttp_session: ClientSession | None,
        token: str | None = None,
        ssl_context: SSLContext | None = None,
        locale: str | None = None,
    ) -> None:
        """
        Initialize the Music Assistant client.

        Args:
            server_url: The URL of the Music Assistant server
            aiohttp_session: Optional aiohttp session to use
            token: Optional authentication token (required for schema >= 28)
            ssl_context: Optional SSL context for HTTPS connections. Use this for
                custom CA certificates or self-signed certificates.
            locale: Optional UI locale (e.g. "nl" or "de_DE") to declare to the server
                (requires schema >= 33). Used to localize server-provided strings.
        """
        self.server_url = server_url
        self.connection = WebsocketsConnection(server_url, aiohttp_session, token, ssl_context)
        self.logger = logging.getLogger(__package__)
        self._locale = locale
        self._result_futures: dict[str | int, asyncio.Future[Any]] = {}
        # buffer for chunked/streamed (partial) command results, keyed by message_id
        self._partial_results: dict[str | int, list[Any]] = {}
        self._subscribers: list[EventSubscriptionType] = []
        self._stop_called: bool = False
        self._loop: asyncio.AbstractEventLoop | None = None
        self._listening: bool = False
        self._manifests_refresh: Future[None] | None = None
        self._auth = Auth(self)
        self._config = Config(self)
        self._players = Players(self)
        self._player_queues = PlayerQueues(self)
        self._music = Music(self)
        self._metadata = Metadata(self)
        self._dashboard = Dashboard(self)
        self._statistics = Statistics(self)
        # below items are retrieved after connect
        self._server_info: ServerInfoMessage | None = None
        self._provider_manifests: dict[str, ProviderManifest] = {}
        self._providers: dict[str, ProviderInstance] = {}

    @property
    def server_info(self) -> ServerInfoMessage | None:
        """Return info of the server we're currently connected to."""
        return self._server_info

    @property
    def providers(self) -> list[ProviderInstance]:
        """Return all loaded/running Providers (instances)."""
        return list(self._providers.values())

    @property
    def provider_manifests(self) -> list[ProviderManifest]:
        """Return all Provider manifests."""
        return list(self._provider_manifests.values())

    @property
    def auth(self) -> Auth:
        """Return Auth handler."""
        return self._auth

    @property
    def config(self) -> Config:
        """Return Config handler."""
        return self._config

    @property
    def players(self) -> Players:
        """Return Players handler."""
        return self._players

    @property
    def player_queues(self) -> PlayerQueues:
        """Return PlayerQueues handler."""
        return self._player_queues

    @property
    def music(self) -> Music:
        """Return Music handler."""
        return self._music

    @property
    def metadata(self) -> Metadata:
        """Return Metadata handler."""
        return self._metadata

    @property
    def dashboard(self) -> Dashboard:
        """Return Dashboard handler."""
        return self._dashboard

    @property
    def statistics(self) -> Statistics:
        """Return Statistics handler."""
        return self._statistics

    def get_provider_manifest(self, domain: str) -> ProviderManifest:
        """Return Provider manifests of single provider(domain)."""
        return self._provider_manifests[domain]

    def get_provider(
        self, provider_instance_or_domain: str, return_unavailable: bool = False
    ) -> ProviderInstance | None:
        """Return provider by instance id or domain."""
        # lookup by instance_id first
        if prov := self._providers.get(provider_instance_or_domain):
            if return_unavailable or prov.available:
                return prov
            if not prov.is_streaming_provider:
                # no need to lookup other instances because this provider has unique data
                return None
            provider_instance_or_domain = prov.domain
        # fallback to match on domain
        # note that this can be tricky if the provider has multiple instances
        # and has unique data (e.g. filesystem)
        for prov in self._providers.values():
            if prov.domain != provider_instance_or_domain:
                continue
            if return_unavailable or prov.available:
                return prov
        self.logger.debug("Provider %s is not available", provider_instance_or_domain)
        return None

    def get_image_url(self, image: MediaItemImage, size: int = 0) -> str:
        """Get (proxied) URL for MediaItemImage."""
        assert self.server_info
        if image.remotely_accessible and not size:
            return image.path
        if image.remotely_accessible and size:
            # get url to resized image(thumb) from weserv service
            return (
                f"https://images.weserv.nl/?url={urllib.parse.quote(image.path)}"
                f"&w=${size}&h=${size}&fit=cover&a=attention"
            )
        # return imageproxy url for images that need to be resolved
        if self.server_info.schema_version >= 31 and image.proxy_id:
            return f"{self.server_info.base_url}/imageproxy/{image.proxy_id}?size={size}"
        # legacy form: the original path is double encoded
        encoded_url = urllib.parse.quote(urllib.parse.quote(image.path))
        return (
            f"{self.server_info.base_url}/imageproxy?path={encoded_url}"
            f"&provider={image.provider}&size={size}"
        )

    def get_media_item_image_url(
        self,
        item: MediaItemType | ItemMapping | QueueItem,
        type: ImageType = ImageType.THUMB,  # noqa: A002
        size: int = 0,
    ) -> str | None:
        """Get image URL for MediaItem, QueueItem or ItemMapping."""
        # handle queueitem with media_item attribute
        if (media_item := getattr(item, "media_item", None)) and (
            img := self.music.get_media_item_image(media_item, type)
        ):
            return self.get_image_url(img, size)
        if img := self.music.get_media_item_image(item, type):
            return self.get_image_url(img, size)
        return None

    async def get_provider_icon(
        self, provider: str, variant: ProviderIconVariant = ProviderIconVariant.DEFAULT
    ) -> tuple[bytes, str] | None:
        """
        Return a provider's icon as (image data, content type), or None if it has no icon.

        :param provider: A provider domain or instance id.
        :param variant: Which icon variant to return.
        """
        data_uri: str | None = await self.send_command(
            "providers/icon",
            provider=provider,
            variant=variant,
            # added mid 2.10 dev cycle; 39 is the first schema that guarantees the command
            require_schema=39,
        )
        if data_uri is None:
            return None
        if (icon := _decode_data_uri(data_uri)) is None:
            self.logger.debug("Ignoring malformed icon data for provider %s", provider)
        return icon

    def subscribe(
        self,
        cb_func: EventCallBackType,
        event_filter: EventType | tuple[EventType, ...] | None = None,
        id_filter: str | tuple[str, ...] | None = None,
    ) -> Callable[[], None]:
        """Add callback to event listeners.

        Returns function to remove the listener.
            :param cb_func: callback function or coroutine
            :param event_filter: Optionally only listen for these events
            :param id_filter: Optionally only listen for these id's (player_id, queue_id, uri)
        """
        if isinstance(event_filter, EventType):
            event_filter = (event_filter,)
        if isinstance(id_filter, str):
            id_filter = (id_filter,)
        listener = (cb_func, event_filter, id_filter)
        self._subscribers.append(listener)

        def remove_listener() -> None:
            self._subscribers.remove(listener)

        return remove_listener

    async def connect(self) -> None:
        """Connect to the remote Music Assistant Server."""
        self._loop = asyncio.get_running_loop()
        if self.connection.connected:
            # already connected
            return
        # NOTE: connect will raise when connecting failed
        result = await self.connection.connect()
        info = ServerInfoMessage.from_dict(result)

        # basic check for server schema version compatibility
        if info.min_supported_schema_version > API_SCHEMA_VERSION:
            # our schema version is too low and can't be handled by the server anymore.
            await self.connection.disconnect()
            msg = (
                f"Schema version is incompatible: {info.schema_version}, "
                f"the server requires at least {info.min_supported_schema_version} "
                " - update the Music Assistant client to a more "
                "recent version or downgrade the server."
            )
            raise InvalidServerVersion(msg)

        self._server_info = info

        # Handle authentication for schema >= 28
        if info.schema_version >= 28:
            if not self.connection.auth_token:
                await self.connection.disconnect()
                msg = (
                    "Authentication token is required for Music Assistant Server "
                    f"schema version {info.schema_version}. "
                    "Please provide a token when initializing the client."
                )
                raise AuthenticationRequired(msg)

            # Send authentication command using send_command
            # (works without start_listening since send_command handles responses directly)
            try:
                auth_args: dict[str, Any] = {"token": self.connection.auth_token}
                # the UI locale can be declared with the auth command (schema >= 33)
                if info.schema_version >= 33 and self._locale:
                    auth_args["locale"] = self._locale
                result = await self.send_command("auth", **auth_args)
            except Exception as err:
                await self.connection.disconnect()
                if isinstance(err, AuthenticationFailed):
                    raise
                msg = f"Authentication failed: {err}"
                raise AuthenticationFailed(msg) from err
            if not result:
                await self.connection.disconnect()
                msg = "Authentication failed - invalid or expired token"
                raise AuthenticationFailed(msg)

        self.logger.info(
            "Connected to Music Assistant Server %s, Version %s, Schema Version %s",
            info.server_id,
            info.server_version,
            info.schema_version,
        )

    async def send_command(
        self,
        command: str,
        require_schema: int | None = None,
        **kwargs: Any,
    ) -> Any:
        """Send a command and get a response."""
        if not self.connection.connected:
            msg = "Not connected"
            raise InvalidState(msg)

        if (
            require_schema is not None
            and self.server_info is not None
            and require_schema > self.server_info.schema_version
        ):
            msg = (
                "Command not available due to incompatible server version. Update the Music "
                f"Assistant Server to a version that supports at least api schema {require_schema}."
            )
            raise InvalidServerVersion(msg)

        command_message = CommandMessage(
            message_id=uuid.uuid4().hex,
            command=command,
            args=kwargs,
        )

        # If start_listening is not running, we need to read the response directly
        if not self._listening:
            await self.connection.send_message(command_message.to_dict())
            # Read messages until we get the response for our command
            partial_result: list[Any] | None = None
            while True:
                raw = await self.connection.receive_message()
                response = parse_message(raw)
                if not isinstance(response, ResultMessageBase):
                    # Ignore other messages (e.g., events) when not listening
                    continue
                if response.message_id != command_message.message_id:
                    continue
                if isinstance(response, SuccessResultMessage):
                    if response.partial:
                        # chunked/streamed result: accumulate and wait for the final message
                        if partial_result is None:
                            partial_result = []
                        partial_result.extend(response.result)
                        continue
                    if partial_result is not None:
                        partial_result.extend(response.result)
                        return partial_result
                    return response.result
                if isinstance(response, ErrorResultMessage):
                    # unknown codes (newer server) degrade to the generic error
                    exc = ERROR_MAP.get(response.error_code, MusicAssistantError)
                    raise exc(response.details)

        # Normal path when start_listening is running
        if not self._loop:
            msg = "Not connected"
            raise InvalidState(msg)
        future: asyncio.Future[Any] = self._loop.create_future()
        self._result_futures[command_message.message_id] = future
        await self.connection.send_message(command_message.to_dict())
        try:
            return await future
        finally:
            self._result_futures.pop(command_message.message_id)

    async def send_command_no_wait(
        self,
        command: str,
        require_schema: int | None = None,
        **kwargs: Any,
    ) -> None:
        """Send a command without waiting for the response."""
        if not self.server_info:
            msg = "Not connected"
            raise InvalidState(msg)

        if require_schema is not None and require_schema > self.server_info.schema_version:
            msg = (
                "Command not available due to incompatible server version. Update the Music "
                f"Assistant Server to a version that supports at least api schema {require_schema}."
            )
            raise InvalidServerVersion(msg)
        command_message = CommandMessage(
            message_id=uuid.uuid4().hex,
            command=command,
            args=kwargs,
        )
        await self.connection.send_message(command_message.to_dict())

    async def get_locales(self) -> list[str]:
        """Return the list of available UI locales (sorted)."""
        result: list[str] = await self.send_command(
            "translations/locales",
            require_schema=33,
        )
        return result

    async def set_locale(self, locale: str) -> None:
        """
        Set the UI locale for this connection (e.g. "nl" or "de_DE").

        Used to localize server-provided strings (config entries, provider manifests
        and localizable media item names) for subsequent commands on this connection.
        """
        await self.send_command(
            "translations/set_locale",
            locale=locale,
            require_schema=33,
        )
        # remember the locale so it is re-applied automatically on reconnect
        self._locale = locale

    async def start_listening(self, init_ready: asyncio.Event | None = None) -> None:
        """Connect (if needed) and start listening to incoming messages from the server."""
        await self.connect()
        self._listening = True

        # fetch initial state
        # we do this in a separate task to not block reading messages
        async def fetch_initial_state() -> None:
            self._providers = {
                x["instance_id"]: ProviderInstance.from_dict(x)
                for x in await self.send_command("providers")
            }
            await self._fetch_provider_manifests()
            await self._player_queues.fetch_state()
            await self._players.fetch_state()
            await self._dashboard.fetch_state()
            await self._config.fetch_state()

            if init_ready is not None:
                init_ready.set()

        fetch_state_task = asyncio.create_task(fetch_initial_state())

        try:
            # keep reading incoming messages
            while not self._stop_called:
                msg = await self.connection.receive_message()
                self._handle_incoming_message(msg)
        except ConnectionClosed:
            pass
        finally:
            fetch_state_task.cancel()
            await self.disconnect()

    async def disconnect(self) -> None:
        """Disconnect the client and cleanup."""
        self._stop_called = True
        self._listening = False
        # cancel all command-tasks awaiting a result
        for future in self._result_futures.values():
            future.cancel()
        if self._manifests_refresh is not None:
            self._manifests_refresh.cancel()
        self._partial_results.clear()
        await self.connection.disconnect()

    def _handle_incoming_message(self, raw: dict[str, Any]) -> None:
        """
        Handle incoming message.

        Run all async tasks in a wrapper to log appropriately.
        """
        msg = parse_message(raw)
        # handle result message
        if isinstance(msg, ResultMessageBase):
            future = self._result_futures.get(msg.message_id)

            if future is None:
                # no listener for this result, discard any buffered partial result
                self._partial_results.pop(msg.message_id, None)
                return
            if isinstance(msg, SuccessResultMessage):
                if msg.partial:
                    # chunked/streamed result: accumulate and wait for the final message
                    self._partial_results.setdefault(msg.message_id, []).extend(msg.result)
                    return
                if (partial := self._partial_results.pop(msg.message_id, None)) is not None:
                    partial.extend(msg.result)
                    future.set_result(partial)
                else:
                    future.set_result(msg.result)
                return
            if isinstance(msg, ErrorResultMessage):
                self._partial_results.pop(msg.message_id, None)
                # unknown codes (newer server) degrade to the generic error
                exc = ERROR_MAP.get(msg.error_code, MusicAssistantError)
                future.set_exception(exc(msg.details))
                return

        # handle EventMessage
        if isinstance(msg, EventMessage):
            self.logger.debug("Received event: %s", msg)
            self._handle_event(msg)
            return

        # Log anything we can't handle here
        self.logger.debug(
            "Received message with unknown type '%s': %s",
            type(msg),
            msg,
        )

    def _handle_event(self, event: MassEvent) -> None:
        """Forward event to subscribers."""
        if self._stop_called:
            return

        assert self._loop

        if event.event == EventType.PROVIDERS_UPDATED:
            self._providers = {x["instance_id"]: ProviderInstance.from_dict(x) for x in event.data}
            # providers can be installed at runtime, bringing a domain without a cached manifest
            if (self._manifests_refresh is None or self._manifests_refresh.done()) and any(
                x.domain not in self._provider_manifests for x in self._providers.values()
            ):
                self._manifests_refresh = asyncio.run_coroutine_threadsafe(
                    self._fetch_provider_manifests(), self._loop
                )
                self._manifests_refresh.add_done_callback(self._log_manifests_refresh_error)

        for cb_func, event_filter, id_filter in self._subscribers:
            if not (event_filter is None or event.event in event_filter):
                continue
            if not (id_filter is None or event.object_id in id_filter):
                continue
            if inspect.iscoroutinefunction(cb_func):
                task = asyncio.run_coroutine_threadsafe(cb_func(event), self._loop)
                task.add_done_callback(self._log_subscriber_error)
            else:
                self._loop.call_soon_threadsafe(cb_func, event)

    def _log_subscriber_error(self, future: Future[None]) -> None:
        """Log an exception raised by an async subscriber callback."""
        if future.cancelled():
            return
        if (err := future.exception()) is not None:
            self.logger.error("Error in event subscriber callback", exc_info=err)

    async def _fetch_provider_manifests(self) -> None:
        """Fetch all provider manifests from the server."""
        self._provider_manifests = {
            x["domain"]: ProviderManifest.from_dict(x)
            for x in await self.send_command("providers/manifests")
        }

    def _log_manifests_refresh_error(self, future: Future[None]) -> None:
        """Log an exception raised while refreshing the provider manifests."""
        if future.cancelled():
            return
        if (err := future.exception()) is not None:
            self.logger.error("Error refreshing provider manifests", exc_info=err)

    async def __aenter__(self) -> Self:
        """Initialize and connect the connection to the Music Assistant Server."""
        await self.connect()
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> bool | None:
        """Exit context manager."""
        await self.disconnect()
        return None

    def __repr__(self) -> str:
        """Return the representation."""
        conn_type = self.connection.__class__.__name__
        prefix = "" if self.connection.connected else "not "
        return f"{type(self).__name__}(connection={conn_type}, {prefix}connected)"


def _decode_data_uri(data_uri: str) -> tuple[bytes, str] | None:
    """Decode a base64 data URI into (data, content type), or None if it is malformed."""
    if not data_uri.startswith("data:"):
        return None
    header, separator, payload = data_uri.removeprefix("data:").partition(",")
    content_type = header.removesuffix(";base64")
    if not separator or content_type == header or not content_type:
        return None
    try:
        return base64.b64decode(payload, validate=True), content_type
    except binascii.Error:
        return None
