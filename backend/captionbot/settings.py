"""Settings schema, defaults and on-disk storage.

Every part of the pipeline reads its options from a single validated Settings
object, so the UI can change behaviour live through one partial JSON update.
"""

from __future__ import annotations

import json
import logging
import os
import threading
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

log = logging.getLogger(__name__)


class CaptureSettings(BaseModel):
    """Windows WASAPI loopback capture of the system audio output."""

    device: str | None = Field(
        default=None,
        description="Loopback device name. None follows the default speaker.",
    )
    sample_rate: int = Field(default=16000, ge=8000, le=48000)
    chunk_ms: int = Field(default=100, ge=20, le=1000)


class ASRSettings(BaseModel):
    """Speech recognition options."""

    engine: str = Field(default="faster-whisper", description="faster-whisper | mock")
    # Measured on a 6-core CPU: base takes 1.6 s and small 4.7 s for 1.5 s of
    # audio, so base keeps subtitles close to real time.
    model: str = "base"
    device: str = Field(default="auto", description="auto | cpu | cuda")
    compute_type: str = Field(default="int8", description="int8 | float16 | int8_float16 | float32")
    language: str | None = Field(default=None, description="Spoken language. None auto-detects.")
    beam_size: int = Field(default=1, ge=1, le=5)
    cpu_threads: int = Field(
        default=0,
        ge=0,
        le=64,
        description="CPU threads for speech recognition. 0 = auto.",
    )
    vad_threshold_db: float = Field(default=-45.0, ge=-90.0, le=0.0)
    min_speech_ms: int = Field(default=300, ge=100, le=3000)
    silence_ms: int = Field(default=500, ge=100, le=5000)
    max_segment_s: float = Field(default=12.0, ge=1.0, le=60.0)
    partial_interval_ms: int = Field(default=700, ge=200, le=5000)
    initial_prompt: str | None = None


class TranslationSettings(BaseModel):
    """One or two target languages for every finalized sentence."""

    engine: str = Field(default="nllb", description="nllb | passthrough")
    model: str = "facebook/nllb-200-distilled-600M"
    device: str = Field(default="auto", description="auto | cpu | cuda")
    primary_language: str = "es"
    secondary_enabled: bool = False
    secondary_language: str = "de"
    translate_partials: bool = Field(
        default=False,
        description="Translate partial lines too. Off keeps latency low.",
    )
    max_length: int = Field(default=256, ge=32, le=1024)
    cache_size: int = Field(default=2048, ge=0, le=100000)


class OverlaySettings(BaseModel):
    """Appearance of the subtitle overlay window."""

    visible: bool = True
    click_through: bool = True
    font_family: str = "Segoe UI"
    font_size: int = Field(default=28, ge=8, le=200)
    primary_color: str = "#ffffff"
    secondary_color: str = "#9ad8ff"
    source_color: str = "#d0d0d0"
    background: str = "rgba(0, 0, 0, 0.55)"
    opacity: float = Field(default=1.0, ge=0.1, le=1.0)
    width: int = Field(default=1100, ge=200, le=4000)
    bottom_offset: int = Field(default=96, ge=0, le=2000)
    max_lines: int = Field(default=2, ge=1, le=6)
    show_source: bool = True


class Settings(BaseModel):
    version: int = 1
    capture: CaptureSettings = Field(default_factory=CaptureSettings)
    asr: ASRSettings = Field(default_factory=ASRSettings)
    translation: TranslationSettings = Field(default_factory=TranslationSettings)
    overlay: OverlaySettings = Field(default_factory=OverlaySettings)

    def merged(self, patch: dict[str, Any]) -> "Settings":
        """Return a validated copy with ``patch`` merged over the current values."""
        if not isinstance(patch, dict):
            raise ValueError("settings patch must be a JSON object")
        return Settings.model_validate(_deep_merge(self.model_dump(), patch))


def _deep_merge(base: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any]:
    result = dict(base)
    for key, value in patch.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = value
    return result


def default_settings_path() -> Path:
    home = os.environ.get("CAPTIONBOT_HOME")
    if home:
        return Path(home) / "settings.json"
    appdata = os.environ.get("APPDATA")
    if os.name == "nt" and appdata:
        return Path(appdata) / "CaptionBot" / "settings.json"
    return Path.home() / ".config" / "captionbot" / "settings.json"


class SettingsStore:
    """Small JSON store. Bad files fall back to defaults instead of crashing."""

    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path) if path else default_settings_path()
        self._lock = threading.Lock()

    def load(self) -> Settings:
        with self._lock:
            if not self.path.is_file():
                return Settings()
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8"))
                return Settings.model_validate(raw)
            except Exception as exc:
                log.warning("could not read settings from %s: %s", self.path, exc)
                return Settings()

    def save(self, settings: Settings) -> None:
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".json.tmp")
            tmp.write_text(
                json.dumps(settings.model_dump(), indent=2, ensure_ascii=False),
                encoding="utf-8",
            )
            tmp.replace(self.path)
