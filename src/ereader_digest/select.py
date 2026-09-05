from __future__ import annotations

from datetime import datetime, timedelta

from .models import Item


def select_items(items: tuple[Item, ...], now: datetime, hours: int, limit: int) -> tuple[Item, ...]:
    cutoff = now - timedelta(hours=hours)
    in_window = [
        item
        for item in items
        if cutoff <= (item.published_at or item.first_seen_at) <= now
    ]
    selected: dict[str, Item] = {}
    for item in sorted(in_window, key=_sort_key):
        selected.setdefault(item.key, item)
    return tuple(sorted(selected.values(), key=_sort_key)[:limit])


def _sort_key(item: Item) -> tuple:
    timestamp = (item.published_at or item.first_seen_at).timestamp()
    return (
        -item.source_priority,
        -timestamp,
        item.source_name.casefold(),
        item.title.casefold(),
        item.canonical_url or "",
        item.key,
    )
