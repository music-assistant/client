"""Tests for the commands that run on behalf of a given user."""

from collections.abc import Awaitable, Callable
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from music_assistant_models.enums import MediaType, SleepTimerMode
from music_assistant_models.media_items import Track

from music_assistant_client.helpers import LinkedUser
from music_assistant_client.music import Music
from music_assistant_client.players import Players

SOFT_USER = LinkedUser(provider="homeassistant", user_id="ha_user_1", required=False)
TRACK = Track(item_id="track_1", provider="library", name="Track 1", provider_mappings=set())

type Call = Callable[[SimpleNamespace], Awaitable[object]]

CALLS = [
    pytest.param(
        lambda c: c.players.set_sleep_timer("player_1", 60, user=SOFT_USER),
        "players/sleep_timer/set",
        {"player_id": "player_1", "seconds": 60},
        None,
        117,
        id="set_sleep_timer",
    ),
    pytest.param(
        lambda c: c.players.set_sleep_timer(
            "player_1", mode=SleepTimerMode.END_OF_ITEM, user=SOFT_USER
        ),
        "players/sleep_timer/set",
        {"player_id": "player_1", "seconds": None, "mode": SleepTimerMode.END_OF_ITEM},
        105,
        117,
        id="set_sleep_timer_end_of_item",
    ),
    pytest.param(
        lambda c: c.players.get_sleep_timer("player_1", user=SOFT_USER),
        "players/sleep_timer/get",
        {"player_id": "player_1"},
        None,
        117,
        id="get_sleep_timer",
    ),
    pytest.param(
        lambda c: c.players.clear_sleep_timer("player_1", user=SOFT_USER),
        "players/sleep_timer/clear",
        {"player_id": "player_1"},
        None,
        117,
        id="clear_sleep_timer",
    ),
    pytest.param(
        lambda c: c.music.get_bookmarks(MediaType.AUDIOBOOK, "book_1", "library", user=SOFT_USER),
        "music/bookmarks",
        {
            "media_type": MediaType.AUDIOBOOK,
            "item_id": "book_1",
            "provider_instance_id_or_domain": "library",
        },
        102,
        117,
        id="get_bookmarks",
    ),
    pytest.param(
        lambda c: c.music.set_bookmark(
            MediaType.AUDIOBOOK, "abs_1", "book_1", 90.0, "Chapter 2", user=SOFT_USER
        ),
        "music/set_bookmark",
        {
            "media_type": MediaType.AUDIOBOOK,
            "provider_instance_id": "abs_1",
            "provider_item_id": "book_1",
            "start": 90.0,
            "name": "Chapter 2",
        },
        102,
        117,
        id="set_bookmark",
    ),
    pytest.param(
        lambda c: c.music.remove_bookmark(
            MediaType.AUDIOBOOK, "abs_1", "book_1", 90.0, user=SOFT_USER
        ),
        "music/remove_bookmark",
        {
            "media_type": MediaType.AUDIOBOOK,
            "provider_instance_id": "abs_1",
            "provider_item_id": "book_1",
            "start": 90.0,
        },
        102,
        117,
        id="remove_bookmark",
    ),
    pytest.param(
        lambda c: c.music.set_item_favorite(
            "library://track/track_1", favorite=True, user=SOFT_USER
        ),
        "music/favorites/set_item",
        {"item": "library://track/track_1", "favorite": True},
        101,
        136,
        id="set_item_favorite",
    ),
    pytest.param(
        lambda c: c.music.add_item_to_favorites("library://track/track_1", user=SOFT_USER),
        "music/favorites/add_item",
        {"item": "library://track/track_1"},
        None,
        136,
        id="add_item_to_favorites",
    ),
    pytest.param(
        lambda c: c.music.remove_item_from_favorites(MediaType.TRACK, "track_1", user=SOFT_USER),
        "music/favorites/remove_item",
        {"media_type": MediaType.TRACK, "library_item_id": "track_1"},
        None,
        136,
        id="remove_item_from_favorites",
    ),
    pytest.param(
        lambda c: c.music.refresh_item(TRACK, user=SOFT_USER),
        "music/refresh_item",
        {"media_item": TRACK},
        None,
        136,
        id="refresh_item",
    ),
]


def _client(schema_version: int) -> SimpleNamespace:
    client = SimpleNamespace(
        send_command=AsyncMock(
            side_effect=lambda command, **_: [] if command == "music/bookmarks" else None
        ),
        subscribe=lambda *_args: None,
        server_info=SimpleNamespace(schema_version=schema_version),
    )
    client.players = Players(client)  # type: ignore[arg-type]
    client.music = Music(client)  # type: ignore[arg-type]
    return client


@pytest.mark.parametrize(("call", "command", "payload", "gate", "since"), CALLS)
async def test_a_soft_user_is_dropped_on_an_older_server(
    call: Call, command: str, payload: dict[str, Any], gate: int | None, since: int
) -> None:
    """A server older than the command's user support runs it as the connected account."""
    client = _client(since - 1)
    await call(client)
    client.send_command.assert_awaited_once_with(command, **payload, require_schema=gate)


@pytest.mark.parametrize(("call", "command", "payload", "gate", "since"), CALLS)
async def test_the_user_is_sent_from_the_commands_schema(
    call: Call, command: str, payload: dict[str, Any], gate: int | None, since: int
) -> None:
    """From the schema that accepts a user, the command runs as the given user."""
    del gate
    client = _client(since)
    await call(client)
    client.send_command.assert_awaited_once_with(
        command, **payload, require_schema=since, user=SOFT_USER
    )
