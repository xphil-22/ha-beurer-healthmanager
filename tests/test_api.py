"""History paging of the API client (no network: `_sync` is replaced by fake pages)."""
from __future__ import annotations

from typing import Any

import pytest

from custom_components.beurer_healthmanager.api import BeurerHealthManagerApi

T0 = 1_700_000_000


class FakeCloud:
    """Serves `weight` pages like the cloud: newest first, `endTime` is an exclusive cursor."""

    def __init__(self, page_sizes: list[int], stuck: bool = False) -> None:
        ids = list(range(T0, T0 - sum(page_sizes) * 60, -60))
        self.pages: list[list[int]] = []
        for size in page_sizes:
            self.pages.append(ids[:size])
            ids = ids[size:]
        self.stuck = stuck
        self.calls: list[int | None] = []

    async def sync(self, end_time: int | None = None) -> dict[str, Any]:
        self.calls.append(end_time)
        if self.stuck and end_time is not None:
            page = self.pages[0]  # broken cursor: always the same page
        else:
            page = next((p for p in self.pages if end_time is None or (p and p[0] < end_time)), [])
        return {"weight": {"data": [{"id": i, "weight": 70.0} for i in page], "deleted": []}}


def _api(cloud: FakeCloud) -> BeurerHealthManagerApi:
    api = BeurerHealthManagerApi(None, "a@b.c", "pw")  # type: ignore[arg-type]
    api._sync = cloud.sync  # type: ignore[method-assign]
    return api


async def test_history_continues_after_short_pages():
    """Issue #1: pages of 79, 76 and 66 records are followed by an empty page."""
    cloud = FakeCloud([79, 76, 66])
    result = await _api(cloud).get_records(history=True)
    assert len(result.records["weight"]) == 221
    assert len(cloud.calls) == 4  # three pages plus the empty one that ends paging


async def test_without_history_only_first_page():
    cloud = FakeCloud([79, 76, 66])
    result = await _api(cloud).get_records()
    assert len(result.records["weight"]) == 79
    assert cloud.calls == [None]


async def test_stops_when_cursor_does_not_move():
    cloud = FakeCloud([50, 50], stuck=True)
    result = await _api(cloud).get_records(history=True)
    assert len(result.records["weight"]) == 50
    assert len(cloud.calls) == 2


@pytest.mark.parametrize("max_pages", [1, 3])
async def test_max_pages_limit(max_pages):
    cloud = FakeCloud([10] * 10)
    result = await _api(cloud).get_records(history=True, max_pages=max_pages)
    assert len(result.records["weight"]) == 10 * max_pages
    assert len(cloud.calls) == max_pages
