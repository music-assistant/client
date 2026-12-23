"""Tests for the DSP presets and player DSP configs cache."""

import asyncio
import inspect
from collections.abc import Awaitable, Callable
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from music_assistant_models.dsp import DSPConfig, DSPConfigPreset
from music_assistant_models.enums import EventType
from music_assistant_models.errors import InsufficientPermissions
from music_assistant_models.event import MassEvent

from music_assistant_client.config import Config

NIGHT = DSPConfigPreset(name="Night", preset_id="night", config=DSPConfig())
PARTY = DSPConfigPreset(name="Party", preset_id="party", config=DSPConfig())
NIGHT_ON_PLAYER = DSPConfig(enabled=True, preset_id="night")
PARTY_ON_PLAYER = DSPConfig(enabled=True, preset_id="party")
DEFAULT = DSPConfig(enabled=False)
SAVED_CONFIGS = {"player_1": NIGHT_ON_PLAYER, "player_3": PARTY_ON_PLAYER}


def _config(
    schema_version: int, send_command: AsyncMock
) -> tuple[Config, Callable[[MassEvent], Awaitable[None]]]:
    listeners: list[tuple[Callable[[MassEvent], Any], tuple[EventType, ...]]] = []
    forwarded_events: list[MassEvent] = []

    async def dispatch(event: MassEvent) -> None:
        for cb_func, event_filter in listeners:
            if event.event in event_filter and inspect.isawaitable(result := cb_func(event)):
                await result

    client = SimpleNamespace(
        send_command=send_command,
        forwarded_events=forwarded_events,
        _handle_event=forwarded_events.append,
        subscribe=lambda cb, events: listeners.append((cb, events)),
        server_info=SimpleNamespace(schema_version=schema_version),
        players=SimpleNamespace(
            players=[SimpleNamespace(player_id="player_1"), SimpleNamespace(player_id="player_2")]
        ),
    )
    return Config(client), dispatch  # type: ignore[arg-type]


def _results(command: str, player_id: str | None = None, **_: Any) -> Any:
    if command == "config/players/dsp/get":
        assert player_id
        return SAVED_CONFIGS.get(player_id, DEFAULT).to_dict()
    return {
        "config/dsp_presets/get": [NIGHT.to_dict()],
        "config/players/dsp/all": {
            "player_1": NIGHT_ON_PLAYER.to_dict(),
            "player_2": DEFAULT.to_dict(),
        },
    }[command]


@pytest.mark.parametrize(
    "schema_version",
    [pytest.param(135, id="all_at_once"), pytest.param(134, id="one_player_at_a_time")],
)
async def test_dsp_state_follows_the_server(schema_version: int) -> None:
    """The DSP state is loaded at connect and follows the server's events."""
    config, dispatch = _config(schema_version, AsyncMock(side_effect=_results))
    await config.fetch_state()

    assert config.dsp_presets == [NIGHT]
    assert config.player_dsp_config("player_1") == NIGHT_ON_PLAYER
    assert config.player_dsp_config("player_2") == DEFAULT

    await dispatch(
        MassEvent(event=EventType.DSP_PRESETS_UPDATED, data=[NIGHT.to_dict(), PARTY.to_dict()])
    )
    await dispatch(
        MassEvent(
            event=EventType.PLAYER_DSP_CONFIG_UPDATED,
            object_id="player_2",
            data=PARTY_ON_PLAYER.to_dict(),
        )
    )
    await dispatch(MassEvent(event=EventType.PLAYER_REMOVED, object_id="player_1"))
    await dispatch(MassEvent(event=EventType.PLAYER_ADDED, object_id="player_3"))

    assert config.dsp_presets == [NIGHT, PARTY]
    assert config.player_dsp_config("player_2") == PARTY_ON_PLAYER
    assert config.player_dsp_config("player_1") is None
    assert config.player_dsp_config("player_3") == PARTY_ON_PLAYER
    # subscribers learn the config of the added player
    assert config.client.forwarded_events == [  # type: ignore[attr-defined]
        MassEvent(
            event=EventType.PLAYER_DSP_CONFIG_UPDATED,
            object_id="player_3",
            data=PARTY_ON_PLAYER.to_dict(),
        )
    ]


@pytest.mark.parametrize(
    ("schema_version", "update_during", "expected_player_1_config"),
    [
        # the response is sent after the update, so it wins
        pytest.param(135, "config/players/dsp/all", NIGHT_ON_PLAYER, id="all_at_once"),
        # the update for player_1 sent while player_2 loads is newer than player_1's response
        pytest.param(134, "config/players/dsp/get", PARTY_ON_PLAYER, id="one_player_at_a_time"),
    ],
)
async def test_dsp_updates_while_the_player_configs_load(
    schema_version: int, update_during: str, expected_player_1_config: DSPConfig
) -> None:
    """An update that arrives after a response is kept while the rest still loads."""

    async def results(command: str, **kwargs: Any) -> Any:
        if command == update_during:
            await dispatch(
                MassEvent(
                    event=EventType.DSP_PRESETS_UPDATED,
                    data=[NIGHT.to_dict(), PARTY.to_dict()],
                )
            )
            await dispatch(
                MassEvent(
                    event=EventType.PLAYER_DSP_CONFIG_UPDATED,
                    object_id="player_1",
                    data=PARTY_ON_PLAYER.to_dict(),
                )
            )
        return _results(command, **kwargs)

    config, dispatch = _config(schema_version, AsyncMock(side_effect=results))
    await config.fetch_state()

    assert config.dsp_presets == [NIGHT, PARTY]
    assert config.player_dsp_config("player_1") == expected_player_1_config


@pytest.mark.parametrize(
    ("schema_version", "send_command"),
    [
        pytest.param(26, AsyncMock(side_effect=_results), id="server_without_dsp_presets"),
        pytest.param(
            135,
            AsyncMock(side_effect=InsufficientPermissions("config.players.read")),
            id="no_scope",
        ),
    ],
)
async def test_dsp_state_not_sent(schema_version: int, send_command: AsyncMock) -> None:
    """Without the DSP state from the server, the cache reports nothing and ignores events."""
    config, dispatch = _config(schema_version, send_command)
    await config.fetch_state()
    await dispatch(
        MassEvent(
            event=EventType.PLAYER_DSP_CONFIG_UPDATED,
            object_id="player_1",
            data=NIGHT_ON_PLAYER.to_dict(),
        )
    )
    await dispatch(MassEvent(event=EventType.PLAYER_ADDED, object_id="player_3"))

    assert config.dsp_presets is None
    assert config.player_dsp_config("player_1") is None
    assert config.player_dsp_config("player_3") is None


async def test_player_dsp_configs_requested_together() -> None:
    """On an older server, a slow DSP config request does not wait for another one."""
    both_requested = asyncio.Barrier(2)

    async def results(command: str, **kwargs: Any) -> Any:
        if command == "config/players/dsp/get":
            # one request at a time never lets the first one through
            await both_requested.wait()
        return _results(command, **kwargs)

    config, _ = _config(134, AsyncMock(side_effect=results))
    async with asyncio.timeout(1):
        await config.fetch_state()

    assert config.player_dsp_config("player_1") == NIGHT_ON_PLAYER
    assert config.player_dsp_config("player_2") == DEFAULT
