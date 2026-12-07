"""The reporter interface: reports are streamed in, nothing is collected unless capped."""

from __future__ import annotations

import heapq
from typing import Any, Protocol

from cleanroom.models import FileReport, ScanHeader, ScanSummary
from cleanroom.report.present import sort_key


class Reporter(Protocol):
    def start(self, header: ScanHeader) -> None: ...

    def add(self, report: FileReport) -> None: ...

    def finish(self, summary: ScanSummary, extra: dict[str, Any]) -> None: ...


class TopN:
    """The n worst reports seen so far, in bounded memory."""

    def __init__(self, n: int) -> None:
        self.n = n
        self._heap: list[tuple[tuple[int, int, str], int, FileReport]] = []
        self._count = 0
        self.total = 0

    def add(self, report: FileReport) -> None:
        self.total += 1
        key = sort_key(report)
        # heapq is a min-heap; keep the n smallest sort keys by storing negated order.
        inverted = (-key[0], -key[1], _invert(key[2]))
        item = (inverted, self._count, report)
        self._count += 1
        if len(self._heap) < self.n:
            heapq.heappush(self._heap, item)
        elif inverted > self._heap[0][0]:
            heapq.heapreplace(self._heap, item)

    def sorted(self) -> list[FileReport]:
        return sorted((r for _, _, r in self._heap), key=sort_key)

    def __len__(self) -> int:
        return len(self._heap)


class _Inverted(str):
    """A string that sorts in reverse, for keeping the alphabetically first paths."""

    def __lt__(self, other: object) -> bool:
        return str.__gt__(self, str(other))

    def __gt__(self, other: object) -> bool:
        return str.__lt__(self, str(other))


def _invert(s: str) -> str:
    return _Inverted(s)
