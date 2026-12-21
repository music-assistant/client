"""Tests for the server schema that commands and their optional arguments require."""

from collections.abc import Awaitable, Callable
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from aiohttp import ClientSession
from music_assistant_models.api import ServerInfoMessage
from music_assistant_models.background_task import BackgroundTask
from music_assistant_models.config_entries import ProviderConfig
from music_assistant_models.enums import ProviderSharing, ProviderType, SharedPlayback, SortField
from music_assistant_models.media_items import Track
from music_assistant_models.player import PlayerSource

from music_assistant_client.client import MusicAssistantClient
from music_assistant_client.config import Config
from music_assistant_client.exceptions import InvalidServerVersion
from music_assistant_client.music import Music
from music_assistant_client.player_queues import PlayerQueues
from music_assistant_client.players import Players

TRACK = Track(item_id="track_1", provider="library", name="Track 1", provider_mappings=set())
TASK = BackgroundTask(name="Add to playlist")
SOURCE = PlayerSource(id="plugin_source://turntable", name="Turntable")
PROVIDER_CONFIG = ProviderConfig(
    values={}, type=ProviderType.MUSIC, domain="spotify", instance_id="spotify_1"
)

RESULTS: dict[str, Any] = {
    "player_queues/add_to_playlist": TASK.to_dict(),
    "config/providers/get": PROVIDER_CONFIG.to_dict(),
    "config/providers/set_access": PROVIDER_CONFIG.to_dict(),
    "config/players/dsp/all": {},
}

type Call = Callable[[SimpleNamespace], Awaitable[object]]

NEW_COMMANDS = [
    pytest.param(
        lambda c: c.players.skip("player_1", -10),
        "players/cmd/skip",
        {"player_id": "player_1", "seconds": -10},
        127,
        id="skip",
    ),
    pytest.param(
        lambda c: c.players.get_currently_playing_track("player_1"),
        "players/currently_playing_track",
        {"player_id": "player_1", "library_only": False},
        116,
        id="currently_playing_track",
    ),
    pytest.param(
        lambda c: c.players.get_currently_playing_track("player_1", library_only=True),
        "players/currently_playing_track",
        {"player_id": "player_1", "library_only": True},
        116,
        id="currently_playing_track_library_only",
    ),
    pytest.param(
        lambda c: c.player_queues.add_to_playlist("queue_1", 5),
        "player_queues/add_to_playlist",
        {"queue_id": "queue_1", "db_playlist_id": 5},
        106,
        id="add_to_playlist",
    ),
    pytest.param(
        lambda c: c.player_queues.add_to_playlist("queue_1", "5", user="user_1"),
        "player_queues/add_to_playlist",
        {"queue_id": "queue_1", "db_playlist_id": "5", "user": "user_1"},
        106,
        id="add_to_playlist_as_user",
    ),
    pytest.param(
        lambda c: c.music.get_live_sources(),
        "music/live_sources",
        {"player_id": None},
        125,
        id="live_sources",
    ),
    pytest.param(
        lambda c: c.music.get_live_sources("player_1"),
        "music/live_sources",
        {"player_id": "player_1"},
        125,
        id="live_sources_of_player",
    ),
    pytest.param(
        lambda c: c.config.get_player_dsp_configs(),
        "config/players/dsp/all",
        {},
        135,
        id="player_dsp_configs",
    ),
]

NEW_ARGUMENTS = [
    pytest.param(
        lambda c: c.player_queues.play_media("queue_1", "track://1"),
        "player_queues/play_media",
        {"start_position": None},
        None,
        id="play_media",
    ),
    pytest.param(
        lambda c: c.player_queues.play_media("queue_1", "audiobook://1", start_position=90.5),
        "player_queues/play_media",
        {"start_position": 90.5},
        102,
        id="play_media_start_position",
    ),
    pytest.param(
        lambda c: c.player_queues.play_media("queue_1", "audiobook://1", start_position=0),
        "player_queues/play_media",
        {"start_position": 0},
        102,
        id="play_media_start_position_zero",
    ),
    pytest.param(
        lambda c: c.player_queues.play_media(
            "queue_1", "album://1", sort_field=SortField.NAME, start_position=0
        ),
        "player_queues/play_media",
        {"start_position": 0, "sort_field": SortField.NAME},
        102,
        id="play_media_start_position_and_sort",
    ),
    pytest.param(
        lambda c: c.music.remove_playlist_tracks(1, (1, 2)),
        "music/playlists/remove_playlist_tracks",
        {"uris": None},
        None,
        id="remove_playlist_tracks",
    ),
    pytest.param(
        lambda c: c.music.remove_playlist_tracks(1, (1, 2), ["lib://a", "lib://b"]),
        "music/playlists/remove_playlist_tracks",
        {"uris": ["lib://a", "lib://b"]},
        104,
        id="remove_playlist_tracks_uris",
    ),
    pytest.param(
        lambda c: c.music.remove_playlist_tracks(1, (1,), ["lib://a"], user="user_1"),
        "music/playlists/remove_playlist_tracks",
        {"uris": ["lib://a"], "user": "user_1"},
        104,
        id="remove_playlist_tracks_uris_as_user",
    ),
    pytest.param(
        lambda c: c.music.move_playlist_track(1, 2, 3),
        "music/playlists/move_playlist_track",
        {"uri": None},
        101,
        id="move_playlist_track",
    ),
    pytest.param(
        lambda c: c.music.move_playlist_track(1, 2, 3, "lib://a"),
        "music/playlists/move_playlist_track",
        {"uri": "lib://a"},
        104,
        id="move_playlist_track_uri",
    ),
    pytest.param(
        lambda c: c.music.move_playlist_tracks(1, [2, 3]),
        "music/playlists/move_playlist_tracks",
        {"uris": None},
        101,
        id="move_playlist_tracks",
    ),
    pytest.param(
        lambda c: c.music.move_playlist_tracks(1, [2, 3], 1, ["lib://a", "lib://b"]),
        "music/playlists/move_playlist_tracks",
        {"uris": ["lib://a", "lib://b"]},
        104,
        id="move_playlist_tracks_uris",
    ),
    pytest.param(
        lambda c: c.music.recommendation_items("library", "row_1"),
        "music/recommendations/items",
        {"hide_played": False},
        101,
        id="recommendation_items",
    ),
    pytest.param(
        lambda c: c.music.recommendation_items("library", "row_1", hide_played=True),
        "music/recommendations/items",
        {"hide_played": True},
        124,
        id="recommendation_items_hide_played",
    ),
    pytest.param(
        lambda c: c.music.get_track_by_name("Track 1"),
        "music/track_by_name",
        {"library_only": False},
        None,
        id="track_by_name",
    ),
    pytest.param(
        lambda c: c.music.get_track_by_name("Track 1", library_only=True),
        "music/track_by_name",
        {"library_only": True},
        116,
        id="track_by_name_library_only",
    ),
    pytest.param(
        lambda c: c.config.set_provider_access("spotify_1", ProviderSharing.MEMBERS),
        "config/providers/set_access",
        {"shared_playback": None},
        101,
        id="set_provider_access",
    ),
    pytest.param(
        lambda c: c.config.set_provider_access(
            "spotify_1", ProviderSharing.MEMBERS, shared_playback=SharedPlayback.WHEN_BUSY
        ),
        "config/providers/set_access",
        {"shared_playback": SharedPlayback.WHEN_BUSY},
        126,
        id="set_provider_access_shared_playback",
    ),
    pytest.param(
        lambda c: c.config.get_share_candidates(),
        "config/providers/share_candidates",
        {"include_guests": False},
        101,
        id="share_candidates",
    ),
    pytest.param(
        lambda c: c.config.get_share_candidates(include_guests=True),
        "config/providers/share_candidates",
        {"include_guests": True},
        125,
        id="share_candidates_include_guests",
    ),
    pytest.param(
        lambda c: c.config.get_provider_configs(),
        "config/providers",
        {"include_unavailable": False},
        None,
        id="provider_configs",
    ),
    pytest.param(
        lambda c: c.config.get_provider_configs(include_unavailable=True),
        "config/providers",
        {"include_unavailable": True},
        112,
        id="provider_configs_include_unavailable",
    ),
    pytest.param(
        lambda c: c.config.get_provider_config("spotify_1"),
        "config/providers/get",
        {"include_unavailable": False},
        None,
        id="provider_config",
    ),
    pytest.param(
        lambda c: c.config.get_provider_config("spotify_1", include_unavailable=True),
        "config/providers/get",
        {"include_unavailable": True},
        112,
        id="provider_config_include_unavailable",
    ),
]


def _client(schema_version: int = 130) -> SimpleNamespace:
    client = SimpleNamespace(
        send_command=AsyncMock(side_effect=lambda command, **_: RESULTS.get(command, [])),
        subscribe=lambda *_args: None,
        server_info=SimpleNamespace(schema_version=schema_version),
    )
    client.players = Players(client)  # type: ignore[arg-type]
    client.player_queues = PlayerQueues(client)  # type: ignore[arg-type]
    client.music = Music(client)  # type: ignore[arg-type]
    client.config = Config(client)  # type: ignore[arg-type]
    return client


@pytest.fixture
def older_server_client(monkeypatch: pytest.MonkeyPatch) -> tuple[MusicAssistantClient, AsyncMock]:
    """Use the real version guard with a server that predates the track_by_name command."""
    client = MusicAssistantClient("http://localhost:8095", MagicMock(spec=ClientSession))
    monkeypatch.setattr(
        client, "_server_info", MagicMock(spec=ServerInfoMessage, schema_version=26)
    )
    monkeypatch.setattr(client.connection, "_ws_client", MagicMock(closed=False))
    send_message = AsyncMock()
    monkeypatch.setattr(client.connection, "send_message", send_message)
    return client, send_message


@pytest.mark.parametrize(("call", "command", "payload", "gate"), NEW_COMMANDS)
async def test_new_command_requires_its_schema(
    call: Call, command: str, payload: dict[str, Any], gate: int
) -> None:
    """A new command always requires the schema that introduced it."""
    client = _client()
    await call(client)
    client.send_command.assert_awaited_once_with(command, **payload, require_schema=gate)


@pytest.mark.parametrize(("call", "command", "sent", "gate"), NEW_ARGUMENTS)
async def test_new_argument_only_requires_its_schema_when_used(
    call: Call, command: str, sent: dict[str, Any], gate: int | None
) -> None:
    """A new optional argument raises the required schema only when the caller uses it."""
    client = _client()
    await call(client)
    client.send_command.assert_awaited_once()
    assert client.send_command.await_args.args == (command,)
    kwargs = client.send_command.await_args.kwargs
    assert {key: kwargs[key] for key in sent} == sent
    assert kwargs["require_schema"] == gate


@pytest.mark.parametrize(
    ("result", "expected"),
    [(TRACK.to_dict(), TRACK), (None, None)],
    ids=["track", "nothing_plays"],
)
async def test_currently_playing_track_is_parsed(result: Any, expected: Track | None) -> None:
    """The currently playing track comes back as a Track, None when it can not be told."""
    client = _client()
    client.send_command.side_effect = None
    client.send_command.return_value = result
    assert await client.players.get_currently_playing_track("player_1") == expected


@pytest.mark.parametrize(
    ("result", "expected"),
    [(TRACK.to_dict(), TRACK), (None, None)],
    ids=["match", "no_match"],
)
async def test_track_by_name_returns_the_servers_match(result: Any, expected: Track | None) -> None:
    """The track the server matches by name is returned, None without a match."""
    client = _client()
    client.send_command.side_effect = None
    client.send_command.return_value = result
    assert await client.music.get_track_by_name("Track 1", "Artist 1") == expected


async def test_add_to_playlist_returns_the_background_task() -> None:
    """Adding the queue items to a playlist returns the background task that does it."""
    assert await _client().player_queues.add_to_playlist("queue_1", 5) == TASK


async def test_live_sources_are_parsed() -> None:
    """Live sources and inputs come back as player sources."""
    client = _client()
    client.send_command.side_effect = None
    client.send_command.return_value = [SOURCE.to_dict()]
    assert await client.music.get_live_sources("player_1") == [SOURCE]


async def test_track_by_name_library_only_is_refused_by_an_older_server(
    older_server_client: tuple[MusicAssistantClient, AsyncMock],
) -> None:
    """An older server is never asked, nor searched outside the library, for library_only."""
    client, send_message = older_server_client
    with pytest.raises(InvalidServerVersion):
        await client.music.get_track_by_name("Track 1", library_only=True)
    send_message.assert_not_awaited()
