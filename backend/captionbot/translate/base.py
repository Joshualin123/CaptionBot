"""Common translation interface."""

from __future__ import annotations

from typing import Protocol, runtime_checkable


class TranslatorError(RuntimeError):
    """The translation model is missing, failed to load, or failed to translate."""


@runtime_checkable
class Translator(Protocol):
    name: str

    @property
    def ready(self) -> bool: ...

    def translate(self, texts: list[str], *, source: str | None, target: str) -> list[str]:
        """Translate ``texts`` from ``source`` into ``target``.

        ``source`` may be None when the language is unknown; engines then rely
        on the multilingual model. Returned list has the same length as
        ``texts``, in the same order.
        """

    def close(self) -> None: ...
