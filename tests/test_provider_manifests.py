"""Tests for the provider manifests cache."""

# ruff: noqa: SLF001

import asyncio
import contextlib
from unittest.mock import AsyncMock, MagicMock

import pytest
from aiohttp import ClientSession
from music_assistant_models.enums import EventType, ProviderType
from music_assistant_models.errors import MusicAssistantError
from music_assistant_models.event import MassEvent
from music_assistant_models.provider import ProviderInstance, ProviderManifest

from music_assistant_client.client import MusicAssistantClient


def _manifest(domain: str) -> ProviderManifest:
    return ProviderManifest(
        type=ProviderType.MUSIC, domain=domain, name=domain, description="", codeowners=[]
    )


def _providers_updated(*domains: str) -> MassEvent:
    return MassEvent(
        event=EventType.PROVIDERS_UPDATED,
        data=[
            ProviderInstance(
                type=ProviderType.MUSIC,
                domain=domain,
                name=domain,
                instance_id=f"{domain}_1",
                supported_features=set(),
                available=True,
            ).to_dict()
            for domain in domains
        ],
    )


def _client(send_command: AsyncMock) -> MusicAssistantClient:
    """Return a client with manifests cached for 'known' and 'removed'."""
    client = MusicAssistantClient("http://localhost:8095", MagicMock(spec=ClientSession))
    client._loop = asyncio.get_running_loop()
    client._provider_manifests = {"known": _manifest("known"), "removed": _manifest("removed")}
    client.send_command = send_command  # type: ignore[method-assign]
    return client


async def test_unknown_domain_refreshes_the_manifests() -> None:
    """A provider with an unknown domain replaces the cache with the server's manifests."""
    send_command = AsyncMock(
        return_value=[_manifest("known").to_dict(), _manifest("new").to_dict()]
    )
    client = _client(send_command)

    client._handle_event(_providers_updated("known", "new"))
    assert client._manifests_refresh is not None
    await asyncio.wrap_future(client._manifests_refresh)

    send_command.assert_awaited_once_with("providers/manifests")
    assert client.get_provider_manifest("new") == _manifest("new")
    assert sorted(x.domain for x in client.provider_manifests) == ["known", "new"]


async def test_known_domains_do_not_refresh_the_manifests() -> None:
    """Providers with cached manifests trigger no refresh."""
    send_command = AsyncMock()
    client = _client(send_command)

    client._handle_event(_providers_updated("known"))
    await asyncio.sleep(0)

    assert client._manifests_refresh is None
    send_command.assert_not_awaited()


async def test_a_running_refresh_is_not_started_again() -> None:
    """Events arriving while a refresh runs start no second one."""
    release = asyncio.Event()

    async def send_command(_command: str) -> list[dict[str, object]]:
        await release.wait()
        return [_manifest("new").to_dict()]

    mock = AsyncMock(side_effect=send_command)
    client = _client(mock)

    client._handle_event(_providers_updated("new"))
    refresh = client._manifests_refresh
    await asyncio.sleep(0)
    client._handle_event(_providers_updated("new"))
    assert client._manifests_refresh is refresh
    release.set()
    assert refresh is not None
    await asyncio.wrap_future(refresh)

    mock.assert_awaited_once()


async def test_a_failed_refresh_is_logged(caplog: pytest.LogCaptureFixture) -> None:
    """An error while refreshing the manifests is logged."""
    client = _client(AsyncMock(side_effect=MusicAssistantError("boom")))

    client._handle_event(_providers_updated("new"))
    assert client._manifests_refresh is not None
    with contextlib.suppress(MusicAssistantError):
        await asyncio.wrap_future(client._manifests_refresh)

    assert "Error refreshing provider manifests" in caplog.text


async def test_disconnect_cancels_a_running_refresh(caplog: pytest.LogCaptureFixture) -> None:
    """A refresh still running on disconnect is cancelled without logging an error."""
    never_set = asyncio.Event()

    async def send_command(_command: str) -> None:
        await never_set.wait()

    client = _client(AsyncMock(side_effect=send_command))

    client._handle_event(_providers_updated("new"))
    refresh = client._manifests_refresh
    await asyncio.sleep(0)
    await client.disconnect()

    assert refresh is not None
    assert refresh.cancelled()
    assert "Error refreshing provider manifests" not in caplog.text
