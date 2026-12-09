"""Pass-through translator: returns the source text unchanged.

Used for development and tests, and as a visible fallback when no translation
model is installed, so the subtitle path can still be verified.
"""

from __future__ import annotations


class PassthroughTranslator:
    name = "passthrough"

    @property
    def ready(self) -> bool:
        return True

    def translate(self, texts: list[str], *, source: str | None, target: str) -> list[str]:
        return list(texts)

    def close(self) -> None:
        return None
