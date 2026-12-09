"""Mock speech engine for development, UI work and tests without a model."""

from __future__ import annotations

import numpy as np

from .base import Transcription


class MockASREngine:
    """Returns a fixed sentence that grows with each call.

    Each utterance is distinct, so ordering, dedupe and translation can be
    exercised without downloading a model.
    """

    name = "mock"

    def __init__(self, **_: object) -> None:
        self._count = 0

    @property
    def ready(self) -> bool:
        return True

    def transcribe(
        self,
        audio: np.ndarray,
        *,
        language: str | None = None,
        prompt: str | None = None,
    ) -> Transcription:
        self._count += 1
        seconds = float(len(audio)) / 16000.0
        if seconds < 0.5:
            return Transcription(text="", language=language or "en", language_probability=1.0, engine=self.name)
        return Transcription(
            text=f"this is mock subtitle number {self._count}",
            language=language or "en",
            language_probability=1.0,
            engine=self.name,
        )

    def close(self) -> None:
        return None
