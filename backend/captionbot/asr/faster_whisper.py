"""Faster-Whisper engine (CTranslate2, local inference).

The model loads on the first utterance, not at startup, so the server and the
window come up immediately even with no model on disk.
"""

from __future__ import annotations

import logging
import os
import re
import threading
from typing import Any

import numpy as np

from .base import EngineError, Transcription

log = logging.getLogger(__name__)

_WS = re.compile(r"\s+")

# Set once the GPU has failed. Later engine instances go straight to CPU
# instead of paying for another failed attempt on every utterance.
_CUDA_UNUSABLE = False

_INSTALL_HINT = (
    "faster-whisper is not installed for this Python interpreter. "
    "Run: pip install faster-whisper, or set asr.engine to 'mock' "
    "to test the pipeline."
)


def _block_cuda() -> None:
    global _CUDA_UNUSABLE
    _CUDA_UNUSABLE = True


class FasterWhisperEngine:
    name = "faster-whisper"

    def __init__(
        self,
        *,
        model: str = "small",
        device: str = "auto",
        compute_type: str = "int8",
        beam_size: int = 1,
        language: str | None = None,
        cache_dir: str | None = None,
        cpu_threads: int = 0,
    ) -> None:
        self.model = model
        self.device = device
        self.compute_type = compute_type
        self.beam_size = max(1, int(beam_size))
        self.language = language
        self.cache_dir = cache_dir
        self.cpu_threads = max(0, int(cpu_threads or 0))
        self._model: Any = None
        self._error: str | None = None
        self._lock = threading.Lock()

    @property
    def ready(self) -> bool:
        return self._model is not None and self._error is None

    @property
    def error(self) -> str | None:
        return self._error

    def _resolve_device(self) -> tuple[str, str]:
        device = (self.device or "auto").lower()
        compute = (self.compute_type or "int8").lower()
        if device == "auto" and _CUDA_UNUSABLE:
            device = "cpu"
        if device == "auto":
            try:
                import ctranslate2

                device = "cuda" if ctranslate2.get_cuda_device_count() > 0 else "cpu"
            except Exception:
                device = "cpu"
        if device == "cpu" and compute in ("float16", "int8_float16"):
            log.info("compute_type %s is not usable on CPU, falling back to int8", compute)
            compute = "int8"
        return device, compute

    def load(self) -> Any:
        if self._model is not None:
            return self._model
        with self._lock:
            if self._model is not None:
                return self._model
            try:
                from faster_whisper import WhisperModel
            except Exception as exc:  # ImportError or a broken dependency
                self._error = f"{_INSTALL_HINT} ({exc})"
                raise EngineError(self._error) from exc

            device, compute = self._resolve_device()

            # An NVIDIA driver makes ctranslate2 report a CUDA device even when
            # the CUDA runtime (cublas, cudnn) is not installed. The model can
            # build fine and then fail at the first inference, so try one short
            # clip and drop to CPU when the GPU is not usable.
            usable = True
            if device == "cuda":
                try:
                    model = self._build(WhisperModel, device, compute)
                except EngineError as exc:
                    log.warning(
                        "CUDA was selected but faster-whisper cannot start on it "
                        "(%s); falling back to CPU/int8.",
                        exc,
                    )
                    usable = False
                else:
                    usable = self._cuda_works(model)
                if not usable:
                    _block_cuda()
            if device != "cuda" or not usable:
                device, compute = "cpu", "int8"
                model = self._build(WhisperModel, device, compute)

            self._model = model
            self.device = device
            self.compute_type = compute
            self._error = None
            log.info("faster-whisper loaded: %s (%s/%s)", self.model, device, compute)
            return self._model

    def _build(self, whisper_model: Any, device: str, compute: str) -> Any:
        kwargs: dict[str, Any] = {}
        if device == "cpu":
            # CTranslate2 defaults to 4 threads, which leaves most CPUs idle.
            threads = self.cpu_threads or min(os.cpu_count() or 4, 8)
            kwargs["cpu_threads"] = max(1, threads)
        try:
            return whisper_model(
                self.model,
                device=device,
                compute_type=compute,
                download_root=self.cache_dir,
                **kwargs,
            )
        except Exception as exc:
            self._error = (
                f"Could not load faster-whisper model '{self.model}' "
                f"({device}/{compute}): {exc}"
            )
            raise EngineError(self._error) from exc

    def _cuda_works(self, model: Any) -> bool:
        global _CUDA_UNUSABLE
        if _CUDA_UNUSABLE:
            return False
        clip = np.zeros(1600, dtype=np.float32)
        try:
            segments, _info = model.transcribe(
                clip,
                language=self.language or "en",
                beam_size=1,
                vad_filter=False,
                without_timestamps=True,
            )
            list(segments)
            return True
        except Exception as exc:
            log.warning(
                "CUDA was selected but the GPU cannot run faster-whisper (%s); "
                "falling back to CPU/int8. Install the CUDA runtime or set "
                "asr.device to 'cpu' to skip this check.",
                exc,
            )
            _CUDA_UNUSABLE = True
            return False

    def transcribe(
        self,
        audio: np.ndarray,
        *,
        language: str | None = None,
        prompt: str | None = None,
    ) -> Transcription:
        model = self.load()
        audio = np.ascontiguousarray(audio, dtype=np.float32)
        try:
            segments, info = model.transcribe(
                audio,
                language=language or self.language,
                beam_size=self.beam_size,
                best_of=self.beam_size,
                temperature=0.0,
                vad_filter=False,
                condition_on_previous_text=False,
                initial_prompt=prompt or None,
                without_timestamps=True,
                word_timestamps=False,
            )
            text = " ".join(seg.text.strip() for seg in segments if seg.text)
        except Exception as exc:
            raise EngineError(f"faster-whisper inference failed: {exc}") from exc

        return Transcription(
            text=_WS.sub(" ", text).strip(),
            language=getattr(info, "language", None),
            language_probability=getattr(info, "language_probability", None),
            engine=self.name,
        )

    def close(self) -> None:
        self._model = None
