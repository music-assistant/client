"""Tests for the DSP presets and player DSP configs cache."""

from collections.abc import Callable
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
DEFAULT = DSPConfig(enabled=False)


def _config(
    schema_version: int, send_command: AsyncMock
) -> tuple[Config, Callable[[MassEvent], None]]:
    listeners: list[tuple[Callable[[MassEvent], None], tuple[EventType, ...]]] = []

    def dispatch(event: MassEvent) -> None:
        for cb_func, event_filter in listeners:
            if event.event in event_filter:
                cb_func(event)

    client = SimpleNamespace(
        send_command=send_command,
        subscribe=lambda cb, events: listeners.append((cb, events)),
        server_info=SimpleNamespace(schema_version=schema_version),
    )
    return Config(client), dispatch  # type: ignore[arg-type]


def _results(command: str, **_: Any) -> Any:
    return {
        "config/dsp_presets/get": [NIGHT.to_dict()],
        "config/players/dsp/all": {"player_1": NIGHT_ON_PLAYER.to_dict()},
    }[command]


async def test_dsp_state_follows_the_server() -> None:
    """The DSP state is loaded at connect and follows the server's events."""
    config, dispatch = _config(135, AsyncMock(side_effect=_results))
    await config.fetch_state()

    assert config.dsp_presets == [NIGHT]
    assert config.player_dsp_config("player_1") == NIGHT_ON_PLAYER
    assert config.player_dsp_config("player_2") == DEFAULT

    dispatch(
        MassEvent(event=EventType.DSP_PRESETS_UPDATED, data=[NIGHT.to_dict(), PARTY.to_dict()])
    )
    dispatch(
        MassEvent(
            event=EventType.PLAYER_DSP_CONFIG_UPDATED,
            object_id="player_2",
            data=DSPConfig(enabled=True, preset_id="party").to_dict(),
        )
    )
    dispatch(MassEvent(event=EventType.PLAYER_REMOVED, object_id="player_1"))

    assert config.dsp_presets == [NIGHT, PARTY]
    assert config.player_dsp_config("player_2") == DSPConfig(enabled=True, preset_id="party")
    assert config.player_dsp_config("player_1") == DEFAULT


@pytest.mark.parametrize(
    ("schema_version", "send_command"),
    [
        pytest.param(134, AsyncMock(side_effect=_results), id="older_server"),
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
    dispatch(
        MassEvent(
            event=EventType.PLAYER_DSP_CONFIG_UPDATED,
            object_id="player_1",
            data=NIGHT_ON_PLAYER.to_dict(),
        )
    )

    assert config.dsp_presets is None
    assert config.player_dsp_config("player_1") is None
