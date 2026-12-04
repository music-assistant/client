"""Handle player related endpoints for Music Assistant."""

from __future__ import annotations

from contextlib import suppress
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from music_assistant_models.enums import EventType, MediaType, RepeatMode, SleepTimerMode
from music_assistant_models.errors import (
    MusicAssistantError,
    PlayerCommandFailed,
    PlayerUnavailableError,
)
from music_assistant_models.media_items import Track
from music_assistant_models.player import Player, PlayerMedia, PlayerOptionValueType
from music_assistant_models.player_control import PlayerControl

from .constants import TRACK_LOOKUP_SCHEMA_VERSION
from .helpers import LinkedUser, acting_user, impersonation_arg

if TYPE_CHECKING:
    from collections.abc import Iterator

    from music_assistant_models.event import MassEvent

    from .client import MusicAssistantClient


class Players:
    """Player related endpoints/data for Music Assistant."""

    def __init__(self, client: MusicAssistantClient) -> None:
        """Handle Initialization."""
        self.client = client
        # subscribe to player events
        client.subscribe(
            self._handle_event,
            (
                EventType.PLAYER_ADDED,
                EventType.PLAYER_REMOVED,
                EventType.PLAYER_UPDATED,
            ),
        )
        # the initial items are retrieved after connect
        self._players: dict[str, Player] = {}

    @property
    def players(self) -> list[Player]:
        """Return all players."""
        return list(self._players.values())

    def __iter__(self) -> Iterator[Player]:
        """Iterate over (available) players."""
        return iter(self._players.values())

    def get(self, player_id: str) -> Player | None:
        """Return Player by ID (or None if not found)."""
        return self._players.get(player_id)

    def __getitem__(self, player_id: str) -> Player:
        """Return Player by ID."""
        return self._players[player_id]

    #  Player related endpoints/commands

    async def stop(self, player_id: str) -> None:
        """Send STOP command to given player (directly)."""
        await self.client.send_command("players/cmd/stop", player_id=player_id)

    async def play(self, player_id: str) -> None:
        """Send PLAY command to given player (directly)."""
        await self.client.send_command("players/cmd/play", player_id=player_id)

    async def pause(self, player_id: str) -> None:
        """Send PAUSE command to given player (directly)."""
        await self.client.send_command("players/cmd/pause", player_id=player_id)

    async def play_pause(self, player_id: str) -> None:
        """Send PLAY_PAUSE (toggle) command to given player (directly)."""
        await self.client.send_command("players/cmd/play_pause", player_id=player_id)

    async def power(self, player_id: str, powered: bool) -> None:
        """Send POWER command to given player."""
        await self.client.send_command("players/cmd/power", player_id=player_id, powered=powered)

    async def volume_set(self, player_id: str, volume_level: int) -> None:
        """Send VOLUME SET command to given player."""
        await self.client.send_command(
            "players/cmd/volume_set", player_id=player_id, volume_level=volume_level
        )

    async def volume_up(self, player_id: str) -> None:
        """Send VOLUME UP command to given player."""
        await self.client.send_command("players/cmd/volume_up", player_id=player_id)

    async def volume_down(self, player_id: str) -> None:
        """Send VOLUME DOWN command to given player."""
        await self.client.send_command("players/cmd/volume_down", player_id=player_id)

    async def volume_mute(self, player_id: str, muted: bool) -> None:
        """Send VOLUME MUTE command to given player."""
        await self.client.send_command("players/cmd/volume_mute", player_id=player_id, muted=muted)

    async def seek(self, player_id: str, position: int) -> None:
        """Handle SEEK command for given player (directly).

        - player_id: player_id of the player to handle the command.
        - position: position in seconds to seek to in the current playing item.
        """
        await self.client.send_command("players/cmd/seek", player_id=player_id, position=position)

    async def skip(self, player_id: str, seconds: int) -> None:
        """
        Handle SKIP command for given player.

        Moves the playback position within the item that plays, whatever plays on the player.
        A forward skip stops short of the end of an item with a known duration.

        :param player_id: player_id of the player to handle the command.
        :param seconds: number of seconds to skip in the current item, negative to skip back.
        """
        await self.client.send_command(
            "players/cmd/skip", player_id=player_id, seconds=seconds, require_schema=127
        )

    async def next_track(self, player_id: str) -> None:
        """Handle NEXT TRACK command for given player."""
        await self.client.send_command("players/cmd/next", player_id=player_id)

    async def previous_track(self, player_id: str) -> None:
        """Handle PREVIOUS TRACK command for given player."""
        await self.client.send_command("players/cmd/previous", player_id=player_id)

    async def shuffle(
        self, player_id: str, shuffle_enabled: bool, source_id: str | None = None
    ) -> None:
        """
        Handle SHUFFLE command for whatever the given player is playing.

        :param player_id: player_id of the player to handle the command.
        :param shuffle_enabled: Whether to play the current content shuffled.
        :param source_id: Optional source (id) the command is aimed at, as listed in the
            player's source_list. The command is refused when that source is no longer playing.
        """
        await self.client.send_command(
            "players/cmd/shuffle",
            player_id=player_id,
            shuffle_enabled=shuffle_enabled,
            source_id=source_id,
            require_schema=101,
        )

    async def repeat(
        self, player_id: str, repeat_mode: RepeatMode, source_id: str | None = None
    ) -> None:
        """
        Handle REPEAT command for whatever the given player is playing.

        :param player_id: player_id of the player to handle the command.
        :param repeat_mode: The repeat mode to apply.
        :param source_id: Optional source (id) the command is aimed at, as listed in the
            player's source_list. The command is refused when that source is no longer playing.
        """
        await self.client.send_command(
            "players/cmd/repeat",
            player_id=player_id,
            repeat_mode=repeat_mode,
            source_id=source_id,
            require_schema=101,
        )

    async def select_source(self, player_id: str, source: str) -> None:
        """
        Handle SELECT SOURCE command on given player.

        - player_id: player_id of the player to handle the command.
        - source: The ID of the source that needs to be activated/selected.
        """
        await self.client.send_command(
            "players/cmd/select_source", player_id=player_id, source=source
        )

    async def select_sound_mode(self, player_id: str, sound_mode: str) -> None:
        """
        Handle SELECT SOUND MODE command on given player.

        - player_id: player_id of the player to handle the command
        - sound_mode: The ID of the sound mode that needs to be activated/selected.
        """
        await self.client.send_command(
            "players/cmd/select_sound_mode", player_id=player_id, sound_mode=sound_mode
        )

    async def set_option(
        self, player_id: str, option_key: str, option_value: PlayerOptionValueType
    ) -> None:
        """
        Handle SET_OPTION command on given player.

        - player_id: player_id of the player to handle the command
        - option_key: The ID of the player option that needs to be activated/selected.
        - option_value: The new value of the player option
        """
        await self.client.send_command(
            "players/cmd/set_option",
            player_id=player_id,
            option_key=option_key,
            option_value=option_value,
        )

    async def group(self, player_id: str, target_player: str) -> None:
        """Handle GROUP command for given player.

        Join/add the given player(id) to the given (leader) player/sync group.
        If the target player itself is already synced to another player, this may fail.
        If the player can not be synced with the given target player, this may fail.

            - player_id: player_id of the player to handle the command.
            - target_player: player_id of the syncgroup leader or group player.
        """
        await self.client.send_command(
            "players/cmd/group", player_id=player_id, target_player=target_player
        )

    async def ungroup(self, player_id: str) -> None:
        """Handle UNGROUP command for given player.

        Remove the given player from any (sync)groups it currently is synced to.
        If the player is not currently grouped to any other player,
        this will silently be ignored.

            - player_id: player_id of the player to handle the command.
        """
        await self.client.send_command("players/cmd/ungroup", player_id=player_id)

    async def group_many(self, target_player: str, child_player_ids: list[str]) -> None:
        """Join given player(s) to target player."""
        await self.client.send_command(
            "players/cmd/group_many", target_player=target_player, child_player_ids=child_player_ids
        )

    async def ungroup_many(self, player_ids: list[str]) -> None:
        """Handle UNGROUP command for all the given players."""
        await self.client.send_command("players/cmd/ungroup_many", player_ids=player_ids)

    async def play_announcement(
        self,
        player_id: str,
        url: str | None = None,
        pre_announce: bool | None = None,
        volume_level: int | None = None,
        pre_announce_url: str | None = None,
        message: str | None = None,
        tts_engine: str | None = None,
        language: str | None = None,
    ) -> None:
        """
        Handle playback of an announcement on given player.

        Provide either a url to play or a message to speak, not both. Speaking a message
        requires a server with api schema 46 or higher, a language schema 47 or higher.

        :param language: Optional language code to speak the message in (e.g. 'nl-NL'),
            omit to let the engine speak in the language it is configured for.
        """
        await self.client.send_command(
            "players/cmd/play_announcement",
            # speaking a message is only understood by a newer server; a url-only
            # announcement must keep working against every supported server
            require_schema=47 if language else 46 if message or tts_engine else None,
            player_id=player_id,
            url=url,
            pre_announce=pre_announce,
            volume_level=volume_level,
            pre_announce_url=pre_announce_url,
            message=message,
            tts_engine=tts_engine,
            language=language,
        )

    async def tts_engines(self) -> list[dict[str, str]]:
        """Return the TTS engines that can speak an announcement."""
        result: list[dict[str, str]] = await self.client.send_command(
            "players/tts_engines", require_schema=101
        )
        return result

    #  PlayerGroup related endpoints/commands

    async def group_volume(self, player_id: str, volume_level: int) -> None:
        """
        Send VOLUME_SET command to given playergroup.

        Will send the new (average) volume level to group child's.
        - player_id: player_id of the playergroup to handle the command.
        - volume_level: volume level (0..100) to set on the player.
        """
        await self.client.send_command(
            "players/cmd/group_volume", player_id=player_id, volume_level=volume_level
        )

    async def group_volume_up(self, player_id: str) -> None:
        """Send VOLUME_UP command to given playergroup."""
        await self.client.send_command("players/cmd/group_volume_up", player_id=player_id)

    async def group_volume_down(self, player_id: str) -> None:
        """Send VOLUME_DOWN command to given playergroup."""
        await self.client.send_command("players/cmd/group_volume_down", player_id=player_id)

    async def group_volume_mute(self, player_id: str, muted: bool) -> None:
        """Send VOLUME_MUTE command to given playergroup (or synced players) as a whole."""
        await self.client.send_command(
            "players/cmd/group_volume_mute",
            player_id=player_id,
            muted=muted,
            require_schema=101,
        )

    async def add_currently_playing_to_favorites(self, player_id: str) -> None:
        """
        Add the currently playing item/track on given player to the favorites.

        This tries to resolve the currently playing media to an actual media item
        and add that to the favorites in the library.

        Will raise an error if the player is not currently playing anything
        or if the currently playing media can not be resolved to a media item.
        """
        assert self.client.server_info  # for type checking
        if self.client.server_info.schema_version >= 27:
            # if the server supports the new favorites endpoint, use that
            await self.client.send_command(
                "players/add_currently_playing_to_favorites", player_id=player_id
            )
            return
        # Fallback implementation for older server versions.
        # TODO: remove this after a while, once all/most servers are updated

        # guard for unknown player - which should not happen, but just in case
        if not (player := self._players.get(player_id)):
            raise PlayerUnavailableError(f"Player {player_id} not found")
        # handle mass player queue active
        if mass_queue := await self.client.player_queues.get_active_queue(player_id):
            if not (current_item := mass_queue.current_item) or not current_item.media_item:
                raise PlayerCommandFailed("No current item to add to favorites")
            # if we're playing a radio station, try to resolve the currently playing track
            if current_item.media_item.media_type == MediaType.RADIO:
                if not (
                    (streamdetails := mass_queue.current_item.streamdetails)
                    and (stream_title := streamdetails.stream_title)
                    and " - " in stream_title
                ):
                    # no stream title available, so we can't resolve the track
                    # this can happen if the radio station does not provide metadata
                    # or there's a commercial break
                    # Possible future improvement could be to actually detect the song with a
                    # shazam-like approach.
                    raise PlayerCommandFailed("No current item to add to favorites")
                # send the streamtitle into a global search query
                search_artist, search_title_title = stream_title.split(" - ", 1)
                if track := await self.client.music.get_track_by_name(
                    search_title_title, search_artist
                ):
                    # we found a track, so add it to the favorites
                    await self.client.music.add_item_to_favorites(track)
                    return
                # we could not resolve the track, so raise an error
                raise PlayerCommandFailed("No current item to add to favorites")

            # else: any other media item, just add it to the favorites directly
            await self.client.music.add_item_to_favorites(current_item.media_item)
            return

        # guard for player with no active source
        if not player.active_source:
            raise PlayerCommandFailed("Player has no active source")

        # handle other source active using the current_media with uri
        if current_media := player.current_media:
            # prefer the uri of the current media item
            if current_media.uri:
                with suppress(MusicAssistantError):
                    await self.client.music.add_item_to_favorites(current_media.uri)
                    return
            # fallback to search based on artist and title (and album if available)
            if current_media.artist and current_media.title:  # noqa: SIM102
                if track := await self.client.music.get_track_by_name(
                    current_media.title,
                    current_media.artist,
                    current_media.album,
                ):
                    # we found a track, so add it to the favorites
                    await self.client.music.add_item_to_favorites(track)
                    return
        # if we reach here, we could not resolve the currently playing item
        raise PlayerCommandFailed("No current item to add to favorites")

    async def get_currently_playing_track(
        self, player_id: str, library_only: bool = False
    ) -> Track | None:
        """
        Return the track that currently plays on the given player.

        For a radio station, or a source that only reports artist and title, the track is
        looked up by name. Returns None when nothing plays or it can not be told which
        track plays.

        :param player_id: The player to get the currently playing track for.
        :param library_only: Look up the track in the library only, without asking any music
            provider. Use this for a lookup on every song change (such as to show whether the
            song is a favorite) and leave the provider search to an action of the user.
        """
        result = await self.client.send_command(
            "players/currently_playing_track",
            player_id=player_id,
            library_only=library_only,
            require_schema=TRACK_LOOKUP_SCHEMA_VERSION,
        )
        return Track.from_dict(result) if result else None

    async def resume(
        self,
        player_id: str,
        source: str | None = None,
        media: PlayerMedia | None = None,
    ) -> None:
        """Send RESUME command to given player. Resume (or restart) playback on the player."""
        await self.client.send_command(
            "players/cmd/resume",
            player_id=player_id,
            source=source,
            media=media,
        )

    async def set_members(
        self,
        target_player: str,
        player_ids_to_add: list[str] | None = None,
        player_ids_to_remove: list[str] | None = None,
    ) -> None:
        """Join/unjoin given player(s) to/from target player."""
        await self.client.send_command(
            "players/cmd/set_members",
            target_player=target_player,
            player_ids_to_add=player_ids_to_add,
            player_ids_to_remove=player_ids_to_remove,
        )

    async def create_group_player(
        self,
        provider: str,
        name: str,
        members: list[str],
        dynamic: bool | None = None,
    ) -> Player:
        """Create a new (permanent) Group Player."""
        return Player.from_dict(
            await self.client.send_command(
                "players/create_group_player",
                provider=provider,
                name=name,
                members=members,
                dynamic=dynamic,
            )
        )

    async def get_by_name(self, name: str) -> Player:
        """Return PlayerState by name."""
        return Player.from_dict(
            await self.client.send_command(
                "players/get_by_name",
                name=name,
            )
        )

    async def player_control(self, control_id: str) -> PlayerControl:
        """Return PlayerControl by control_id."""
        return PlayerControl.from_dict(
            await self.client.send_command(
                "players/player_control",
                control_id=control_id,
            )
        )

    async def player_controls(self) -> list[PlayerControl]:
        """Return all registered playercontrols."""
        return [
            PlayerControl.from_dict(item)
            for item in await self.client.send_command(
                "players/player_controls",
            )
        ]

    async def remove(self, player_id: str) -> None:
        """Remove a player from a provider."""
        await self.client.send_command(
            "players/remove",
            player_id=player_id,
        )

    async def remove_group_player(self, player_id: str) -> None:
        """Remove a group player."""
        await self.client.send_command(
            "players/remove_group_player",
            player_id=player_id,
        )

    async def set_sleep_timer(
        self,
        player_id: str,
        seconds: int | None = None,
        mode: SleepTimerMode = SleepTimerMode.DURATION,
        *,
        user: str | LinkedUser | None = None,
    ) -> datetime | None:
        """
        Set a sleep timer for the player.

        Returns the (estimated) expiry, or None while an end of item or chapter timer waits for
        paused playback.

        :param seconds: Delay in seconds before playback is stopped, for the DURATION mode.
        :param mode: The point at which playback is stopped.
        :param user: Run the command on behalf of this user: a user_id or username, or a
            LinkedUser reference by auth provider. Requires the users.impersonate scope when
            it is another user.
        """
        user = acting_user(self.client.server_info, user, since=117)
        expiry = await self.client.send_command(
            "players/sleep_timer/set",
            player_id=player_id,
            seconds=seconds,
            require_schema=(
                117 if user is not None else 105 if mode != SleepTimerMode.DURATION else None
            ),
            **({"mode": mode} if mode != SleepTimerMode.DURATION else {}),
            **impersonation_arg(self.client.server_info, user),
        )
        if expiry is None:
            return None
        return datetime.fromtimestamp(expiry, tz=UTC)

    async def get_sleep_timer(
        self, player_id: str, *, user: str | LinkedUser | None = None
    ) -> datetime | None:
        """
        Return the active sleep timer expiry for the player.

        :param user: Run the command on behalf of this user: a user_id or username, or a
            LinkedUser reference by auth provider. Requires the users.impersonate scope when
            it is another user.
        """
        user = acting_user(self.client.server_info, user, since=117)
        expiry = await self.client.send_command(
            "players/sleep_timer/get",
            player_id=player_id,
            require_schema=117 if user is not None else None,
            **impersonation_arg(self.client.server_info, user),
        )
        if expiry is None:
            return None
        return datetime.fromtimestamp(expiry, tz=UTC)

    async def clear_sleep_timer(
        self, player_id: str, *, user: str | LinkedUser | None = None
    ) -> None:
        """
        Clear the active sleep timer for the player.

        :param user: Run the command on behalf of this user: a user_id or username, or a
            LinkedUser reference by auth provider. Requires the users.impersonate scope when
            it is another user.
        """
        user = acting_user(self.client.server_info, user, since=117)
        await self.client.send_command(
            "players/sleep_timer/clear",
            player_id=player_id,
            require_schema=117 if user is not None else None,
            **impersonation_arg(self.client.server_info, user),
        )

    async def _get_players(self) -> list[Player]:
        """Fetch all Players from the server."""
        return [Player.from_dict(item) for item in await self.client.send_command("players/all")]

    async def fetch_state(self) -> None:
        """Fetch initial state once the server is connected."""
        for player in await self._get_players():
            self._players[player.player_id] = player

    def _handle_event(self, event: MassEvent) -> None:
        """Handle incoming player event."""
        if event.event in (EventType.PLAYER_ADDED, EventType.PLAYER_UPDATED):
            # Player events always have an object id
            assert event.object_id
            self._players[event.object_id] = Player.from_dict(event.data)
            return
        if event.event == EventType.PLAYER_REMOVED:
            # Player events always have an object id
            assert event.object_id
            self._players.pop(event.object_id, None)

    # Backward compatibility aliases (deprecated)
    player_command_stop = stop
    player_command_play = play
    player_command_pause = pause
    player_command_play_pause = play_pause
    player_command_power = power
    player_command_volume_set = volume_set
    player_command_volume_up = volume_up
    player_command_volume_down = volume_down
    player_command_volume_mute = volume_mute
    player_command_seek = seek
    player_command_next_track = next_track
    player_command_previous_track = previous_track
    player_command_select_source = select_source
    player_command_group = group
    player_command_ungroup = ungroup
    player_command_group_many = group_many
    player_command_ungroup_many = ungroup_many
    set_player_group_volume = group_volume
    player_command_group_volume_up = group_volume_up
    player_command_group_volume_down = group_volume_down
