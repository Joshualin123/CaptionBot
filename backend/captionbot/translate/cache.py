"""Small LRU cache so a repeated partial never pays for translation twice."""

from __future__ import annotations

import threading
from collections import OrderedDict


class TranslationCache:
    def __init__(self, max_size: int = 2048) -> None:
        self.max_size = max(0, int(max_size))
        self._data: OrderedDict[tuple[str, str], str] = OrderedDict()
        self._lock = threading.Lock()

    def get(self, target: str, text: str) -> str | None:
        if not self.max_size:
            return None
        key = (target, text)
        with self._lock:
            value = self._data.get(key)
            if value is not None:
                self._data.move_to_end(key)
            return value

    def put(self, target: str, text: str, value: str) -> None:
        if not self.max_size or not value:
            return
        key = (target, text)
        with self._lock:
            self._data[key] = value
            self._data.move_to_end(key)
            while len(self._data) > self.max_size:
                self._data.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._data.clear()

    def __len__(self) -> int:
        return len(self._data)
