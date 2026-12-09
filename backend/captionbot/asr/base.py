"""Common speech-recognition interface.

Every engine takes mono float32 audio at 16 kHz and returns text plus the
detected language. Swapping models means adding one class, not touching the
pipeline.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, runtime_checkable

import numpy as np


class EngineError(RuntimeError):
    """The model is missing, failed to load, or failed during inference."""


@dataclass
class Transcription:
    text: str
    language: str | None = None
    language_probability: float | None = None
    engine: str = ""

    @property
    def empty(self) -> bool:
        return not self.text.strip()


@runtime_checkable
class ASREngine(Protocol):
    name: str

    @property
    def ready(self) -> bool:
        """True when the model is loaded and no error is pending."""

    def transcribe(
        self,
        audio: np.ndarray,
        *,
        language: str | None = None,
        prompt: str | None = None,
    ) -> Transcription: ...

    def close(self) -> None: ...
