"""Tests for the Metadata commands."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

from music_assistant_models.media_items import Track

from music_assistant_client.metadata import Metadata


async def test_update_metadata_returns_the_item() -> None:
    """The updated library item is returned."""
    track = Track(item_id="1", provider="library", name="Song", provider_mappings=set())
    send_command = AsyncMock(return_value=track.to_dict())
    metadata = Metadata(SimpleNamespace(send_command=send_command))  # type: ignore[arg-type]

    assert await metadata.update_metadata("library://track/1") == track
    send_command.assert_awaited_once_with(
        "metadata/update_metadata", item="library://track/1", force_refresh=None
    )


async def test_update_metadata_returns_none_for_a_removed_item() -> None:
    """An item that is no longer in the library returns None."""
    metadata = Metadata(
        SimpleNamespace(send_command=AsyncMock(return_value=None))  # type: ignore[arg-type]
    )

    assert await metadata.update_metadata("library://track/1") is None
