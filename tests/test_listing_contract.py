"""Tests for typed listing API payloads."""

from collections.abc import Awaitable, Callable
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from aiohttp import ClientSession
from music_assistant_models.api import ServerInfoMessage
from music_assistant_models.config_entries import ConfigActionResult, ConfigEntry
from music_assistant_models.enums import (
    AlbumType,
    ConfigEntryType,
    ListingType,
    MediaType,
    SortDirection,
    SortField,
)
from music_assistant_models.media_items import (
    Audiobook,
    BrowseFolder,
    ItemMapping,
    MediaCollection,
    MediaItemTranscriptCue,
    PodcastEpisode,
    Track,
)
from music_assistant_models.setup_flow import FlowStepType, SetupFlowStep

from music_assistant_client.client import MusicAssistantClient
from music_assistant_client.config import Config
from music_assistant_client.exceptions import InvalidServerVersion
from music_assistant_client.helpers import LinkedUser, acting_user
from music_assistant_client.music import Music, PodcastEpisodeTranscript, _listing_require_schema
from music_assistant_client.player_queues import PlayerQueues

SOFT_USER = LinkedUser(provider="homeassistant", user_id="ha_user_1", required=False)


@pytest.fixture
def send_command() -> AsyncMock:
    """Capture API payloads without sending commands."""
    return AsyncMock(return_value=[])


@pytest.fixture
def music(send_command: AsyncMock) -> Music:
    """Provide music wrappers backed by the captured command transport."""
    client = SimpleNamespace(
        send_command=send_command, server_info=SimpleNamespace(schema_version=98)
    )
    return Music(client)  # type: ignore[arg-type]


@pytest.fixture
def queues(send_command: AsyncMock) -> PlayerQueues:
    """Provide queue wrappers backed by the captured command transport."""
    client = SimpleNamespace(
        send_command=send_command,
        subscribe=lambda *_args: None,
        server_info=SimpleNamespace(schema_version=98),
    )
    return PlayerQueues(client)  # type: ignore[arg-type]


@pytest.fixture
def older_server_client(monkeypatch: pytest.MonkeyPatch) -> tuple[MusicAssistantClient, AsyncMock]:
    """Use the real version guard with an older server and a mocked connection."""
    client = MusicAssistantClient("http://localhost:8095", MagicMock(spec=ClientSession))
    monkeypatch.setattr(
        client, "_server_info", MagicMock(spec=ServerInfoMessage, schema_version=86)
    )
    monkeypatch.setattr(client.connection, "_ws_client", MagicMock(closed=False))
    send_message = AsyncMock()
    monkeypatch.setattr(client.connection, "send_message", send_message)
    return client, send_message


async def test_sort_discovery_gates_each_listing_type(
    send_command: AsyncMock, music: Music
) -> None:
    """Sort discovery gates each listing type."""
    requirements = {
        ListingType.LIBRARY_ARTISTS: 86,
        ListingType.LIBRARY_ALBUMS: 86,
        ListingType.LIBRARY_TRACKS: 86,
        ListingType.LIBRARY_PLAYLISTS: 86,
        ListingType.LIBRARY_RADIOS: 86,
        ListingType.LIBRARY_AUDIOBOOKS: 86,
        ListingType.LIBRARY_PODCASTS: 86,
        ListingType.LIBRARY_GENRES: 86,
        ListingType.ALBUM_TRACKS: 89,
        ListingType.ARTIST_ALBUMS: 89,
        ListingType.ARTIST_TRACKS: 89,
        ListingType.ARTIST_APPEARS_ON: 89,
        ListingType.ARTIST_DISCOGRAPHY: 89,
        ListingType.ARTIST_TOP_TRACKS: 89,
        ListingType.ARTIST_TOP_ALBUMS: 89,
        ListingType.ARTIST_AUDIOBOOKS: 89,
        ListingType.SIMILAR_ARTISTS: 89,
        ListingType.SIMILAR_TRACKS: 89,
        ListingType.TRACK_ALBUMS: 89,
        ListingType.VERSIONS: 89,
        ListingType.PLAYLIST_TRACKS: 89,
        ListingType.PODCAST_EPISODES: 89,
        ListingType.GENRE_TRACKS: 89,
        ListingType.GENRE_ALBUMS: 89,
        ListingType.BROWSE: 89,
    }
    assert set(requirements) == set(ListingType)
    for listing, schema_version in requirements.items():
        await music.get_sort_options(listing)
        assert send_command.await_args.kwargs["require_schema"] == schema_version


async def test_nonlibrary_discovery_rejects_older_servers_before_sending(
    older_server_client: tuple[MusicAssistantClient, AsyncMock],
) -> None:
    """Reject nonlibrary discovery before sending to an older server."""
    client, send_message = older_server_client
    with pytest.raises(InvalidServerVersion):
        await client.music.get_sort_options(ListingType.ALBUM_TRACKS)
    send_message.assert_not_awaited()


@pytest.mark.parametrize(
    ("call", "command", "payload"),
    [
        pytest.param(
            lambda q, user: q.get_queue_items("player_1", limit=5, user=user),
            "player_queues/items",
            {"queue_id": "player_1", "limit": 5, "offset": 0, "require_schema": None},
            id="get_queue_items",
        ),
        pytest.param(
            lambda q, user: q.transfer("player_1", "player_2", user=user),
            "player_queues/transfer",
            {
                "source_queue_id": "player_1",
                "target_queue_id": "player_2",
                "auto_play": None,
                "require_schema": 25,
            },
            id="transfer",
        ),
    ],
)
async def test_soft_user_is_dropped_on_older_servers(
    send_command: AsyncMock,
    queues: PlayerQueues,
    call: Callable[[PlayerQueues, LinkedUser], Awaitable[object]],
    command: str,
    payload: dict[str, Any],
) -> None:
    """A soft linked user runs the command as the connected account on an older server."""
    soft_user = LinkedUser(provider="homeassistant", user_id="ha_user_1", required=False)
    await call(queues, soft_user)
    send_command.assert_awaited_once_with(command, **payload)


@pytest.mark.parametrize(
    ("schema_version", "required", "kept"),
    [
        pytest.param(105, False, False, id="soft_user_dropped_below_since"),
        pytest.param(105, True, True, id="required_user_kept_below_since"),
        pytest.param(117, False, True, id="soft_user_kept_from_since"),
    ],
)
def test_acting_user_follows_the_commands_schema(
    schema_version: int, required: bool, kept: bool
) -> None:
    """A soft user is dropped below the schema the command accepts a user from."""
    user = LinkedUser(provider="homeassistant", user_id="ha_user_1", required=required)
    server_info = SimpleNamespace(schema_version=schema_version)
    result = acting_user(server_info, user, since=117)  # type: ignore[arg-type]
    assert result == (user if kept else None)


async def test_username_is_rejected_on_older_servers(
    older_server_client: tuple[MusicAssistantClient, AsyncMock],
) -> None:
    """An explicit username still fails before sending to an older server."""
    client, send_message = older_server_client
    with pytest.raises(InvalidServerVersion):
        await client.player_queues.get_queue_items("player_1", limit=5, user="john")
    send_message.assert_not_awaited()


async def test_get_sort_options_parses_server_models(send_command: AsyncMock, music: Music) -> None:
    """Get sort options parses server models."""
    send_command.return_value = [
        {
            "field": "sort_name",
            "supports_direction": True,
            "default_direction": "asc",
            "label_key": "sort_name",
        },
        {
            "field": "random",
            "supports_direction": False,
            "default_direction": None,
            "label_key": "random",
        },
    ]
    options = await music.get_sort_options(ListingType.LIBRARY_TRACKS)
    send_command.assert_awaited_once_with(
        "music/sort_options", listing=ListingType.LIBRARY_TRACKS, require_schema=86
    )
    assert options[0].field == SortField.SORT_NAME
    assert options[0].default_direction == SortDirection.ASC
    assert options[1].field == SortField.RANDOM
    assert not options[1].supports_direction


def test_schema_requirements_are_combined_without_ordering_assumptions() -> None:
    """Schema requirements are combined without ordering assumptions."""
    assert _listing_require_schema() is None
    assert _listing_require_schema((110, None), (98, None, None)) is None
    assert _listing_require_schema((110, "x"), (98, 1), (96, True)) == 110
    assert _listing_require_schema((96, "x"), (110, None), (98, 0)) == 98
    assert _listing_require_schema((31, None, False), (35, "user")) == 35


async def test_artist_listings_do_not_forward_deprecated_library_filter(
    send_command: AsyncMock, music: Music
) -> None:
    """Artist listings do not forward deprecated library filter."""
    for get_listing in (music.get_artist_tracks, music.get_artist_albums):
        for in_library_only in (False, True):
            await get_listing("artist-id", "provider-id", in_library_only)
            assert "in_library_only" not in send_command.await_args.kwargs
            assert send_command.await_args.kwargs["require_schema"] is None


async def test_library_sorting_preserves_legacy_schema_requirements(
    send_command: AsyncMock, music: Music
) -> None:
    """Library sorting preserves legacy schema requirements."""
    for get_listing in (
        music.get_library_tracks,
        music.get_library_albums,
        music.get_library_artists,
        music.get_library_playlists,
        music.get_library_audiobooks,
        music.get_library_podcasts,
        music.get_library_radios,
    ):
        await get_listing(order_by="name", limit=10)
        assert send_command.await_args.kwargs["require_schema"] is None
        await get_listing(user="user-id")
        assert send_command.await_args.kwargs["require_schema"] == 35
        await get_listing(sort_field=SortField.NAME, user="user-id")
        assert send_command.await_args.kwargs["require_schema"] == 86
        await get_listing(sort_field=SortField.RANDOM, random_seed=0)
        assert send_command.await_args.kwargs["require_schema"] == 98


@pytest.mark.parametrize(
    ("schema_version", "expected"),
    [
        pytest.param(43, {"require_schema": None}, id="dropped_on_older_server"),
        pytest.param(44, {"require_schema": 35, "user": SOFT_USER}, id="sent"),
    ],
)
async def test_library_listings_run_as_a_soft_user(
    send_command: AsyncMock, schema_version: int, expected: dict[str, Any]
) -> None:
    """Library listings run as the linked user, or as the account on an older server."""
    music = Music(
        SimpleNamespace(  # type: ignore[arg-type]
            send_command=send_command, server_info=SimpleNamespace(schema_version=schema_version)
        )
    )
    for get_listing in (
        music.get_library_tracks,
        music.get_library_albums,
        music.get_library_artists,
        music.get_library_playlists,
        music.get_library_audiobooks,
        music.get_library_podcasts,
        music.get_library_radios,
    ):
        await get_listing(user=SOFT_USER)
        sent = send_command.await_args.kwargs
        assert {key: sent[key] for key in ("require_schema", "user") if key in sent} == expected


async def test_container_listings_require_their_introduction_schema(
    send_command: AsyncMock, music: Music
) -> None:
    """Container listings require their introduction schema."""
    for get_listing, schema_version in (
        (music.get_album_tracks, 89),
        (music.get_track_albums, 92),
        (music.get_artist_tracks, 92),
        (music.get_artist_albums, 92),
        (music.get_playlist_tracks, 93),
        (music.get_podcast_episodes, 93),
        (music.get_track_versions, 94),
        (music.get_album_versions, 94),
        (music.get_radio_versions, 94),
        (music.audiobook_versions, 94),
        (music.podcast_versions, 94),
    ):
        await get_listing("item-id", "provider-id")
        assert send_command.await_args.kwargs["require_schema"] is None
        await get_listing("item-id", "provider-id", sort_field=SortField.NAME)
        assert send_command.await_args.kwargs["require_schema"] == schema_version
        await get_listing("item-id", "provider-id", limit=10, offset=0)
        assert send_command.await_args.kwargs["require_schema"] == schema_version
        await get_listing("item-id", "provider-id", search="live")
        assert send_command.await_args.kwargs["require_schema"] == schema_version
        await get_listing("item-id", "provider-id", random_seed=0)
        assert send_command.await_args.kwargs["require_schema"] == 98


async def test_new_filters_keep_schema_96_requirement(
    send_command: AsyncMock, music: Music
) -> None:
    """New filters keep schema 96 requirement."""
    for get_listing in (music.get_album_tracks, music.get_artist_tracks, music.get_artist_albums):
        await get_listing("item-id", "provider-id", favorite=False)
        assert send_command.await_args.kwargs["require_schema"] == 96
        await get_listing("item-id", "provider-id", favorite=False, random_seed=0)
        assert send_command.await_args.kwargs["require_schema"] == 98
    await music.get_artist_albums("item-id", "provider-id", album_types=[AlbumType.SINGLE])
    assert send_command.await_args.kwargs["require_schema"] == 96
    await music.get_podcast_episodes("item-id", "provider-id", exclude_item_id="episode-id")
    assert send_command.await_args.kwargs["require_schema"] == 96


async def test_original_listing_filters_do_not_require_schema_96(
    send_command: AsyncMock, music: Music
) -> None:
    """Original listing filters do not require schema 96."""
    for get_listing in (music.get_artist_tracks, music.get_artist_albums):
        await get_listing("item-id", "provider-id", provider_filter="provider-id")
        assert send_command.await_args.kwargs["require_schema"] == 32
        await get_listing("item-id", "provider-id", provider_filter="provider-id", limit=10)
        assert send_command.await_args.kwargs["require_schema"] == 92
        await get_listing("item-id", "provider-id", provider_filter="provider-id", favorite=False)
        assert send_command.await_args.kwargs["require_schema"] == 96
        await get_listing("item-id", "provider-id", provider_filter="provider-id", random_seed=0)
        assert send_command.await_args.kwargs["require_schema"] == 98
    await music.get_playlist_tracks("item-id", "provider-id", favorite=False)
    assert send_command.await_args.kwargs["require_schema"] == 93
    await music.get_podcast_episodes("item-id", "provider-id", fully_played=False)
    assert send_command.await_args.kwargs["require_schema"] == 93


async def test_genre_listing_does_not_send_unsupported_genre_filter(
    send_command: AsyncMock, music: Music
) -> None:
    """Genre listing does not send unsupported genre filter."""
    await music.get_library_genres(provider="provider-id", hide_empty=True)
    assert "genre" not in send_command.await_args.kwargs
    assert send_command.await_args.kwargs["provider"] == "provider-id"
    assert send_command.await_args.kwargs["hide_empty"]
    with pytest.raises(TypeError):
        await music.get_library_genres(genre=1)


async def test_genre_options_have_independent_schema_requirements(
    send_command: AsyncMock, music: Music
) -> None:
    """Genre options have independent schema requirements."""
    for get_listing in (music.get_genre_tracks, music.get_genre_albums):
        await get_listing("item-id", order_by="name", limit=10, offset=0)
        assert send_command.await_args.kwargs["require_schema"] is None
        await get_listing("item-id", sort_field=SortField.NAME, limit=10, offset=0)
        assert send_command.await_args.kwargs["require_schema"] == 86
        await get_listing("item-id", sort_direction=SortDirection.DESC)
        assert send_command.await_args.kwargs["require_schema"] == 86
        await get_listing("item-id", search="live", sort_field=SortField.NAME)
        assert send_command.await_args.kwargs["require_schema"] == 94
        await get_listing("item-id", search="")
        assert send_command.await_args.kwargs["require_schema"] == 94
        await get_listing("item-id", sort_field=SortField.RANDOM, random_seed=0)
        assert send_command.await_args.kwargs["require_schema"] == 98
    await music.get_library_genres(sort_field=SortField.NAME)
    assert send_command.await_args.kwargs["require_schema"] == 86
    await music.get_library_genres(random_seed=0)
    assert send_command.await_args.kwargs["require_schema"] == 98


async def test_browse_requires_schema_94(send_command: AsyncMock, music: Music) -> None:
    """Browse requires schema 94."""
    await music.browse("provider://", sort_field=SortField.NAME, limit=10, offset=0)
    assert send_command.await_args.kwargs["require_schema"] == 94
    await music.browse("provider://", sort_field=SortField.RANDOM, random_seed=0)
    assert send_command.await_args.kwargs["require_schema"] == 98


async def test_playlist_dynamic_refresh_is_opt_in(send_command: AsyncMock, music: Music) -> None:
    """Playlist dynamic refresh is opt in."""
    await music.get_playlist_tracks("playlist-id", "provider-id", limit=25, offset=25)
    assert not send_command.await_args.kwargs["force_refresh"]
    assert not send_command.await_args.kwargs["allow_dynamic_tracks"]
    await music.get_playlist_tracks("playlist-id", "provider-id", allow_dynamic_tracks=True)
    assert send_command.await_args.kwargs["allow_dynamic_tracks"]


async def test_playlist_tracks_sends_paging_and_random_seed(
    send_command: AsyncMock, music: Music
) -> None:
    """Playlist tracks sends paging and random seed."""
    await music.get_playlist_tracks(
        "playlist-id",
        "provider-id",
        force_refresh=True,
        search="live",
        sort_field=SortField.NAME,
        limit=25,
        offset=50,
        random_seed=42,
    )
    send_command.assert_awaited_once_with(
        "music/playlists/playlist_tracks",
        item_id="playlist-id",
        provider_instance_id_or_domain="provider-id",
        force_refresh=True,
        allow_dynamic_tracks=False,
        strict_provider_instance=False,
        favorite=None,
        search="live",
        sort_field=SortField.NAME,
        sort_direction=None,
        limit=25,
        offset=50,
        random_seed=42,
        require_schema=98,
    )


async def test_playlist_tracks_keep_their_media_type(send_command: AsyncMock, music: Music) -> None:
    """A playlist mixing tracks and episodes returns each item as its own type."""
    items = [
        Track(item_id="track_1", provider="library", name="Track 1", provider_mappings=set()),
        PodcastEpisode(
            item_id="episode_1",
            provider="library",
            name="Episode 1",
            provider_mappings=set(),
            position=1,
            podcast=ItemMapping(
                item_id="podcast_1",
                provider="library",
                name="Podcast 1",
                media_type=MediaType.PODCAST,
            ),
        ),
    ]
    send_command.return_value = [item.to_dict() for item in items]
    result = await music.get_playlist_tracks("playlist_1", "library")
    assert [type(item) for item in result] == [Track, PodcastEpisode]


async def test_podcast_episodes_sends_filters_and_paging(
    send_command: AsyncMock, music: Music
) -> None:
    """Podcast episodes sends filters and paging."""
    await music.get_podcast_episodes(
        "podcast-id",
        "provider-id",
        fully_played=False,
        search="interview",
        sort_field=SortField.NAME,
        sort_direction=SortDirection.DESC,
        limit=10,
        offset=20,
        exclude_item_id="episode-id",
    )
    send_command.assert_awaited_once_with(
        "music/podcasts/podcast_episodes",
        item_id="podcast-id",
        provider_instance_id_or_domain="provider-id",
        fully_played=False,
        search="interview",
        sort_field=SortField.NAME,
        sort_direction=SortDirection.DESC,
        limit=10,
        offset=20,
        exclude_item_id="episode-id",
        random_seed=None,
        require_schema=96,
    )


async def test_browse_drops_a_soft_user_on_older_servers(
    send_command: AsyncMock, music: Music
) -> None:
    """An older server cannot browse as a user, so a soft user browses as the account."""
    soft_user = LinkedUser(provider="homeassistant", user_id="ha_user_1", required=False)
    await music.browse("provider://", user=soft_user)
    assert "user" not in send_command.await_args.kwargs
    assert send_command.await_args.kwargs["require_schema"] is None


async def test_browse_sends_the_user(send_command: AsyncMock) -> None:
    """Browse sends the user and requires the schema that accepts it."""
    client = SimpleNamespace(
        send_command=send_command, server_info=SimpleNamespace(schema_version=132)
    )
    user = LinkedUser(provider="homeassistant", user_id="ha_user_1", required=False)
    await Music(client).browse("provider://", user=user)  # type: ignore[arg-type]
    assert send_command.await_args.kwargs["user"] == user
    assert send_command.await_args.kwargs["require_schema"] == 132


async def test_browse_and_similar_tracks_use_server_parameter_names(
    send_command: AsyncMock, music: Music
) -> None:
    """Browse and similar tracks use server parameter names."""
    await music.browse("provider://", player_id="player-id", search="jazz", limit=10)
    send_command.assert_awaited_once_with(
        "music/browse",
        path="provider://",
        player_id="player-id",
        search="jazz",
        sort_field=None,
        sort_direction=None,
        limit=10,
        offset=None,
        random_seed=None,
        require_schema=94,
    )
    send_command.reset_mock()
    await music.similar_tracks(
        "track-id",
        "provider-id",
        preferred_provider_instances=["preferred-provider"],
        sort_field=SortField.NAME,
    )
    send_command.assert_awaited_once_with(
        "music/tracks/similar_tracks",
        item_id="track-id",
        provider_instance_id_or_domain="provider-id",
        limit=None,
        allow_lookup=None,
        preferred_provider_instances=["preferred-provider"],
        search=None,
        sort_field=SortField.NAME,
        sort_direction=None,
        offset=None,
        random_seed=None,
        require_schema=92,
    )
    send_command.reset_mock()
    await music.similar_tracks("track-id", "provider-id", limit=25)
    send_command.assert_awaited_once_with(
        "music/tracks/similar_tracks",
        item_id="track-id",
        provider_instance_id_or_domain="provider-id",
        limit=25,
        allow_lookup=None,
        preferred_provider_instances=None,
        search=None,
        sort_field=None,
        sort_direction=None,
        offset=None,
        random_seed=None,
        require_schema=None,
    )


async def test_similar_track_options_have_independent_schema_requirements(
    send_command: AsyncMock, music: Music
) -> None:
    """Similar track options have independent schema requirements."""
    await music.similar_tracks("track-id", "provider-id", search="live")
    assert send_command.await_args.kwargs["require_schema"] == 92
    await music.similar_tracks("track-id", "provider-id", offset=0)
    assert send_command.await_args.kwargs["require_schema"] == 92
    await music.similar_tracks("track-id", "provider-id", sort_direction=SortDirection.DESC)
    assert send_command.await_args.kwargs["require_schema"] == 92
    await music.similar_tracks("track-id", "provider-id", search="live", random_seed=0)
    assert send_command.await_args.kwargs["require_schema"] == 98


async def test_play_media_rejects_legacy_sort_with_direction_only(
    send_command: AsyncMock, queues: PlayerQueues
) -> None:
    """Play media rejects legacy sort with direction only."""
    for direction in (SortDirection.ASC, SortDirection.DESC):
        with pytest.raises(ValueError, match="sort_field"):
            await queues.play_media(
                "queue-id", "album://album-id", sort_by="name", sort_direction=direction
            )
    send_command.assert_not_awaited()


async def test_play_media_preserves_legacy_sort_without_new_requirement(
    send_command: AsyncMock, queues: PlayerQueues
) -> None:
    """Play media preserves legacy sort without new requirement."""
    await queues.play_media("queue-id", "album://album-id", sort_by="name")
    assert send_command.await_args.kwargs["sort_by"] == "name"
    assert send_command.await_args.kwargs["require_schema"] is None


async def test_play_media_allows_direction_only_without_legacy_sort(
    send_command: AsyncMock, queues: PlayerQueues
) -> None:
    """Play media allows direction only without legacy sort."""
    await queues.play_media("queue-id", "album://album-id", sort_direction=SortDirection.DESC)
    assert send_command.await_args.kwargs["sort_by"] is None
    assert send_command.await_args.kwargs["sort_field"] is None
    assert send_command.await_args.kwargs["sort_direction"] == SortDirection.DESC
    assert send_command.await_args.kwargs["require_schema"] == 95


async def test_play_media_sends_typed_sort_and_schema_requirement(
    send_command: AsyncMock, queues: PlayerQueues
) -> None:
    """Play media sends typed sort and schema requirement."""
    await queues.play_media(
        "queue-id",
        "album://album-id",
        sort_by="name",
        sort_field=SortField.NAME,
        sort_direction=SortDirection.DESC,
    )
    send_command.assert_awaited_once_with(
        "player_queues/play_media",
        queue_id="queue-id",
        media="album://album-id",
        option=None,
        radio_mode=False,
        start_item=None,
        sort_by=None,
        sort_field=SortField.NAME,
        sort_direction=SortDirection.DESC,
        shuffle=None,
        start_from_beginning=False,
        start_position=None,
        require_schema=95,
    )


@pytest.mark.parametrize(
    "call",
    [
        lambda client: client.music.get_track("track_1", "spotify", user="user_1"),
        lambda client: client.music.get_item_by_uri("spotify://track/track_1", user="user_1"),
        lambda client: client.player_queues.play("queue_1", user="user_1"),
        lambda client: client.player_queues.get_active_queue("player_1", user="user_1"),
    ],
    ids=["get_track", "get_item_by_uri", "queue_play", "get_active_queue"],
)
async def test_user_is_refused_by_an_older_server_before_sending(
    older_server_client: tuple[MusicAssistantClient, AsyncMock], call: Any
) -> None:
    """An older server would run the command as the caller, so it is never sent."""
    client, send_message = older_server_client
    with pytest.raises(InvalidServerVersion):
        await call(client)
    send_message.assert_not_awaited()


async def test_user_is_only_sent_when_given(send_command: AsyncMock, queues: PlayerQueues) -> None:
    """Without a user no user argument goes out; with one, the server alone answers."""
    send_command.return_value = None
    await queues.play("queue_1")
    assert "user" not in send_command.await_args.kwargs
    assert "username" not in send_command.await_args.kwargs
    # the fixture's client has no player cache, so a fallback to it would raise
    assert await queues.get_active_queue("player_1", user="user_1") is None
    assert send_command.await_args.kwargs["user"] == "user_1"


@pytest.fixture
def config(send_command: AsyncMock) -> Config:
    """Provide config wrappers backed by the captured command transport."""
    return Config(SimpleNamespace(send_command=send_command, subscribe=lambda *_args: None))  # type: ignore[arg-type]


ENTRY = ConfigEntry(key="entry_1", type=ConfigEntryType.STRING, label="Entry 1")


async def test_provider_config_entries_need_the_instance_only_schema(
    send_command: AsyncMock, config: Config
) -> None:
    """Older servers still require the provider domain, so they are refused."""
    send_command.return_value = [ENTRY.to_dict()]
    assert await config.get_provider_config_entries("provider_1") == [ENTRY]
    assert send_command.await_args.kwargs["require_schema"] == 40


@pytest.mark.parametrize(
    ("result", "expected"),
    [
        ([], []),
        ([ENTRY.to_dict()], [ENTRY]),
        ({"message": "Done"}, ConfigActionResult(message="Done")),
    ],
    ids=["nothing_to_report", "entries", "action_result"],
)
async def test_config_action_result_is_entries_or_result(
    send_command: AsyncMock, config: Config, result: Any, expected: Any
) -> None:
    """A config action answers with entries to re-render or with an action result."""
    send_command.return_value = result
    assert await config.invoke_provider_config_action("provider_1", "action_1") == expected


async def test_setup_flow_step_is_decoded(send_command: AsyncMock, config: Config) -> None:
    """A setup flow step comes back with its type and form entries."""
    step = SetupFlowStep(flow_id="flow_1", step_id="user", type=FlowStepType.FORM, entries=[ENTRY])
    send_command.return_value = step.to_dict()
    assert await config.setup_provider("spotify") == step
    assert await config.submit_setup_flow("flow_1", {"entry_1": "value_1"}) == step


@pytest.mark.parametrize(
    "call",
    [
        lambda client: client.config.setup_provider("spotify"),
        lambda client: client.config.submit_setup_flow("flow_1", {}),
        lambda client: client.config.invoke_provider_config_action("provider_1", "action_1"),
        lambda client: client.music.podcast_episode_transcript("episode_1", "library"),
    ],
    ids=["setup_provider", "submit_setup_flow", "invoke_action", "transcript"],
)
async def test_new_command_is_refused_by_an_older_server_before_sending(
    older_server_client: tuple[MusicAssistantClient, AsyncMock], call: Any
) -> None:
    """A command the server does not know yet is never sent."""
    client, send_message = older_server_client
    with pytest.raises(InvalidServerVersion):
        await call(client)
    send_message.assert_not_awaited()


@pytest.mark.parametrize(
    ("result", "expected"),
    [
        (
            ["Hello", [{"start": 0.0, "end": 1.5, "text": "Hello"}]],
            PodcastEpisodeTranscript(
                text="Hello", cues=[MediaItemTranscriptCue(start=0.0, end=1.5, text="Hello")]
            ),
        ),
        ([None, None], PodcastEpisodeTranscript(text=None, cues=None)),
    ],
    ids=["transcript", "no_transcript"],
)
async def test_podcast_episode_transcript_is_unpacked(
    send_command: AsyncMock, music: Music, result: Any, expected: PodcastEpisodeTranscript
) -> None:
    """The transcript's text and timed cues are unpacked, both None without a transcript."""
    send_command.return_value = result
    assert await music.podcast_episode_transcript("episode_1", "library") == expected


@pytest.mark.parametrize(
    ("folder_or_collection", "item", "call"),
    [
        (
            BrowseFolder(item_id="folder_1", provider="library", name="Folder 1"),
            Track(item_id="track_1", provider="library", name="Track 1", provider_mappings=set()),
            lambda music: music.recommendation_items("library", "row_1"),
        ),
        (
            BrowseFolder(
                item_id="new-releases",
                provider="spotify",
                path="spotify://new-releases",
                name="New Releases",
            ),
            Track(item_id="track_1", provider="spotify", name="Track 1", provider_mappings=set()),
            lambda music: music.browse("spotify://"),
        ),
        (
            MediaCollection[Audiobook](
                item_id="collection_1",
                provider="library",
                name="Collection 1",
                provider_mappings=set(),
            ),
            Audiobook(item_id="book_1", provider="library", name="Book 1", provider_mappings=set()),
            lambda music: music.artist_audiobooks("artist_1", "library"),
        ),
    ],
    ids=["recommendation_items", "browse", "artist_audiobooks"],
)
async def test_listing_splits_folders_or_collections_from_items(
    send_command: AsyncMock, music: Music, folder_or_collection: Any, item: Any, call: Any
) -> None:
    """A folder or collection keeps its own type next to the plain items."""
    send_command.return_value = [folder_or_collection.to_dict(), item.to_dict()]
    result = await call(music)
    assert [type(entry) for entry in result] == [type(folder_or_collection), type(item)]
