"""Continuous system-audio capture as mono float32 chunks.

The capture thread only grabs audio, downmixes it and measures the level.
Everything else (segmentation, recognition, translation) runs downstream, so a
slow model never blocks the audio device.
"""

from __future__ import annotations

import logging
import math
import sys
import threading
import time
from typing import Any, Callable

import numpy as np

from .devices import resolve_loopback

log = logging.getLogger(__name__)

# Tries to open the loopback endpoint before giving up. The Windows audio
# driver needs a moment to release the device after capture stops.
_OPEN_ATTEMPTS = 4

def _init_com() -> bool:
    """Give this thread a COM apartment.

    SoundCard uses Media Foundation, which needs COM on the calling thread. A
    new capture thread, made after Stop then Start, has none, and device
    discovery then fails with 0x800401f0 (CO_E_NOTINITIALIZED).
    """
    if sys.platform != "win32":
        return False
    try:
        import ctypes

        # S_OK means this call created the apartment and we must release it.
        return int(ctypes.windll.ole32.CoInitializeEx(None, 0x2)) == 0
    except Exception:
        return False


def _uninit_com(initialized: bool) -> None:
    if not initialized:
        return
    try:
        import ctypes

        ctypes.windll.ole32.CoUninitialize()
    except Exception:
        pass


ChunkCallback = Callable[[np.ndarray], None]
LevelCallback = Callable[[float, float], None]
ErrorCallback = Callable[[str], None]


class AudioCapture:
    """Captures the Windows output device with WASAPI loopback.

    ``on_chunk`` receives mono float32 samples at ``sample_rate``.
    ``on_level`` receives (dBFS, linear RMS) roughly ten times per second.
    """

    def __init__(
        self,
        on_chunk: ChunkCallback,
        on_level: LevelCallback,
        on_error: ErrorCallback,
        *,
        sample_rate: int = 16000,
        chunk_ms: int = 100,
        device: str | None = None,
    ) -> None:
        self._on_chunk = on_chunk
        self._on_level = on_level
        self._on_error = on_error
        self._sample_rate = int(sample_rate)
        self._chunk_ms = int(chunk_ms)
        self._device = device
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.running = False
        self.device_name: str | None = None

    def start(self, device: str | None = None) -> None:
        if self.running:
            return
        self._device = device if device is not None else self._device
        self._stop.clear()
        self.running = True
        self._thread = threading.Thread(target=self._run, name="audio-capture", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            # Wait for the endpoint to be released. Otherwise the next start can
            # find the WASAPI device still busy and fail to open it.
            thread.join(timeout=6.0)
        self.running = False

    def _run(self) -> None:
        frames = max(1, int(self._sample_rate * self._chunk_ms / 1000))
        com_ready = _init_com()
        try:
            _speaker, mic = resolve_loopback(self._device)
            self.device_name = mic.name
            channels = max(1, min(int(getattr(mic, "channels", 2) or 2), 2))
            delay = 0.5
            for attempt in range(1, _OPEN_ATTEMPTS + 1):
                try:
                    log.info("capturing %s at %d Hz", mic.name, self._sample_rate)
                    with mic.recorder(
                        samplerate=self._sample_rate,
                        channels=channels,
                        blocksize=frames,
                    ) as recorder:
                        self._read(recorder, frames)
                    return
                except Exception as exc:
                    if self._stop.is_set() or attempt == _OPEN_ATTEMPTS:
                        raise
                    log.warning(
                        "could not open %s (%s); retrying in %.1f s", mic.name, exc, delay
                    )
                    if self._stop.wait(delay):
                        return
                    delay = min(delay * 2, 2.0)
        except Exception as exc:
            log.exception("audio capture stopped")
            self._on_error(f"Audio capture failed: {exc}")
        finally:
            self.running = False
            _uninit_com(com_ready)

    def _read(self, recorder: Any, frames: int) -> None:
        last_level = 0.0
        while not self._stop.is_set():
            data = recorder.record(numframes=frames)
            if data is None or len(data) == 0:
                continue
            audio = np.asarray(data, dtype=np.float32)
            mono = audio if audio.ndim == 1 else np.mean(audio, axis=1)
            mono = np.nan_to_num(mono, nan=0.0, posinf=0.0, neginf=0.0)
            self._on_chunk(mono)

            now = time.monotonic()
            if now - last_level >= 0.1:
                last_level = now
                rms = float(np.sqrt(np.mean(np.square(mono)))) if mono.size else 0.0
                self._on_level(20.0 * math.log10(max(rms, 1e-8)), rms)
