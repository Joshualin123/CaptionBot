"""Engine selection from settings."""

from __future__ import annotations

from ..settings import ASRSettings
from .base import ASREngine
from .faster_whisper import FasterWhisperEngine
from .mock import MockASREngine


def create_asr_engine(settings: ASRSettings) -> ASREngine:
    engine = (settings.engine or "faster-whisper").lower()
    if engine in ("mock", "test"):
        return MockASREngine()
    if engine in ("faster-whisper", "faster_whisper", "whisper"):
        return FasterWhisperEngine(
            model=settings.model,
            device=settings.device,
            compute_type=settings.compute_type,
            beam_size=settings.beam_size,
            language=settings.language,
            cpu_threads=settings.cpu_threads,
        )
    raise ValueError(f"unknown speech engine: {settings.engine}")
