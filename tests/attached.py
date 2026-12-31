"""`attach` draws no item (design §4.5 screen 12 *The Queue's own time*, TD-4703): a test that reads an item's row,
its `starts` or what its renderer was handed draws them first, as `queue_view`'s second step does."""

from __future__ import annotations

from shiftlead.ui import queue


def drawn(*args, **kwargs) -> dict:
    got = queue.attach(*args, **kwargs)
    for sections in got["cards"].values():
        for key, items in sections.items():
            if key != queue.HIDDEN:
                for item in items:
                    queue.draw_item(item)
    return got
