"""The caption pipeline: audio -> speech recognition -> translation -> events.

Threads
-------
* capture thread (AudioCapture): grabs audio and feeds ``_on_chunk``.
* worker thread: recognizes utterances and translates them. It never blocks
  the audio thread, and stale partial results are dropped.

Ordering and duplicates
-----------------------
Every utterance gets a number. Partials and the final result of one utterance
share a subtitle id, and each update increments ``revision``, so the overlay can
replace a line in place. Repeated final text is not re-emitted.
"""

from __future__ import annotations

import logging
import re
import threading
import time
from collections import deque
from dataclasses import dataclass
from typing import Any, Callable

import numpy as np

from .asr import create_asr_engine
from .asr.base import ASREngine, EngineError, Transcription
from .audio.capture import AudioCapture
from .audio.segmenter import Segment, Segmenter
from .settings import Settings
from .translate import create_translator
from .translate.base import Translator, TranslatorError
from .translate.cache import TranslationCache

log = logging.getLogger(__name__)

_WS = re.compile(r"\s+")

# Oldest partial that is still worth showing, in seconds.
_MAX_PARTIAL_AGE_S = 2.0


def _clean(text: str) -> str:
    return _WS.sub(" ", (text or "").strip())


def _normal(text: str) -> str:
    return re.sub(r"[^\w\s]", "", _clean(text).casefold())


def _words(text: str) -> int:
    return len(_clean(text).split())


@dataclass
class _Work:
    segment: Segment
    received_at: float


class _WorkQueue:
    """Small hand-made queue: newest partials win, finals are never dropped."""

    def __init__(self, max_partials: int = 2) -> None:
        self._max_partials = max(1, int(max_partials))
        self._cond = threading.Condition()
        self._items: deque[_Work] = deque()
        self._closed = False

    def push(self, work: _Work) -> None:
        with self._cond:
            if work.segment.kind == "partial":
                partials = [item for item in self._items if item.segment.kind == "partial"]
                if len(partials) >= self._max_partials:
                    for index, item in enumerate(self._items):
                        if item.segment.kind == "partial":
                            del self._items[index]
                            break
            self._items.append(work)
            self._cond.notify()

    def pop(self, timeout: float) -> _Work | None:
        with self._cond:
            if not self._items and not self._closed:
                self._cond.wait(timeout)
            if self._items:
                return self._items.popleft()
            return None

    def clear(self) -> None:
        """Drop the queued work, so nothing more is processed."""
        with self._cond:
            self._items.clear()

    def close(self) -> None:
        with self._cond:
            self._closed = True
            self._cond.notify_all()

    def empty(self) -> bool:
        with self._cond:
            return not self._items


class CaptionPipeline:
    def __init__(
        self,
        settings: Settings,
        emit: Callable[[dict[str, Any]], None],
        *,
        capture_factory: Callable[..., Any] | None = None,
        asr_factory: Callable[[Any], ASREngine] = create_asr_engine,
        translator_factory: Callable[[Any], Translator] = create_translator,
    ) -> None:
        self._settings = settings
        self._emit_raw = emit
        self._capture_factory = capture_factory or AudioCapture
        self._asr_factory = asr_factory
        self._translator_factory = translator_factory

        self._lock = threading.RLock()
        self._cache = TranslationCache(settings.translation.cache_size)

        self._asr: ASREngine | None = None
        self._asr_key: tuple[Any, ...] | None = None
        self._translator: Translator | None = None
        self._translator_key: tuple[Any, ...] | None = None
        self._retired: list[Any] = []

        self._capture: Any = None
        self._queue = _WorkQueue()
        self._worker: threading.Thread | None = None
        self._ticker: threading.Thread | None = None
        self._ticker_stop: threading.Event | None = None
        self._segmenter: Segmenter | None = None

        self._running = False
        self._state = "idle"
        self._t = 0.0
        self._started_at: float | None = None
        self._language: str | None = None
        self._language_conf: float | None = None

        self._history: deque[str] = deque(maxlen=6)
        self._revisions: dict[str, int] = {}
        self._last_final: dict[str, Any] | None = None

        self._asr_error: str | None = None
        self._tr_error: str | None = None
        self._error_times: dict[tuple[str, str], float] = {}

    # -- public API --------------------------------------------------------

    @property
    def settings(self) -> Settings:
        return self._settings

    def start(self) -> dict[str, Any]:
        with self._lock:
            if self._running:
                return self.status()
            self._ensure_engines()
            self._t = 0.0
            self._segmenter = self._make_segmenter()
            self._queue = _WorkQueue()
            self._running = True
            self._state = "starting"
            self._started_at = time.monotonic()
            self._language = self._settings.asr.language
            self._language_conf = None
            self._worker = threading.Thread(target=self._worker_loop, name="caption-worker", daemon=True)
            self._worker.start()
            # Status carries uptime and model readiness, which change while the
            # capture runs, so refresh it for the windows every couple of
            # seconds instead of only on start and stop.
            self._ticker_stop = threading.Event()
            self._ticker = threading.Thread(
                target=self._ticker_loop,
                args=(self._ticker_stop,),
                name="caption-status",
                daemon=True,
            )
            self._ticker.start()
            self._capture = self._make_capture()

        self._capture.start(self._settings.capture.device)
        self._await_device(self._capture)
        with self._lock:
            if self._state == "starting":
                self._state = "listening"
        self._emit_status()
        return self.status()

    def stop(self) -> dict[str, Any]:
        with self._lock:
            was_running = self._running
            self._running = False
            capture = self._capture
            self._capture = None
            worker = self._worker
            self._worker = None
            ticker_stop = self._ticker_stop
            self._ticker = None
            self._ticker_stop = None
            self._queue.close()
            # Do not deliver captions for audio heard before Stop. They used to
            # arrive as one late block when the worker drained the backlog.
            self._queue.clear()
        if ticker_stop is not None:
            ticker_stop.set()
        if capture is not None:
            capture.stop()
        if worker is not None and worker is not threading.current_thread():
            worker.join(timeout=5.0)
        with self._lock:
            self._state = "idle"
        if was_running:
            self._emit_status()
        return self.status()

    def close(self) -> None:
        self.stop()
        with self._lock:
            engines = [self._asr, self._translator, *self._retired]
            self._asr = None
            self._translator = None
            self._retired = []
        for engine in engines:
            if engine is None:
                continue
            try:
                engine.close()
            except Exception:
                log.debug("engine close failed", exc_info=True)

    def clear(self) -> None:
        with self._lock:
            self._history.clear()
            self._revisions.clear()
            self._last_final = None
        self._emit({"type": "cleared"})

    def status(self) -> dict[str, Any]:
        with self._lock:
            uptime = round(time.monotonic() - self._started_at, 1) if self._running and self._started_at else 0.0
            asr = self._asr
            translator = self._translator
            return {
                "running": self._running,
                "state": self._state,
                "device": getattr(self._capture, "device_name", None),
                "uptime_s": uptime,
                "language": self._language,
                "language_confidence": self._language_conf,
                "asr": {
                    "engine": self._settings.asr.engine,
                    "model": self._settings.asr.model,
                    "ready": bool(asr is not None and asr.ready),
                    "error": self._asr_error,
                },
                "translation": {
                    "engine": self._settings.translation.engine,
                    "model": self._settings.translation.model,
                    "ready": bool(translator is not None and translator.ready),
                    "error": self._tr_error,
                    "targets": self._targets(),
                },
                "overlay": self._settings.overlay.model_dump(),
            }

    def update_settings(self, patch: dict[str, Any] | Settings) -> Settings:
        with self._lock:
            old = self._settings
            new = patch if isinstance(patch, Settings) else old.merged(patch)
            self._settings = new

            if new.translation.cache_size != old.translation.cache_size:
                self._cache = TranslationCache(new.translation.cache_size)

            self._ensure_engines()

            if self._segmenter is not None:
                self._apply_segmenter_settings(self._segmenter)

            capture_changed = (
                new.capture.device != old.capture.device
                or new.capture.chunk_ms != old.capture.chunk_ms
                or new.capture.sample_rate != old.capture.sample_rate
            )
            restart = capture_changed and self._running

        if restart:
            self._restart_capture()

        self._emit({"type": "settings", "settings": new.model_dump()})
        self._emit_status()
        return new

    # -- capture callbacks -------------------------------------------------

    def _on_chunk(self, chunk: np.ndarray) -> None:
        with self._lock:
            if not self._running or self._segmenter is None:
                return
            self._t += len(chunk) / float(self._settings.capture.sample_rate)
            segments = self._segmenter.push(chunk)
            now = time.monotonic()
            for segment in segments:
                self._queue.push(_Work(segment=segment, received_at=now))

    def _on_level(self, db: float, rms: float) -> None:
        with self._lock:
            segmenter = self._segmenter
            running = self._running
        self._emit(
            {
                "type": "level",
                "db": round(float(db), 1),
                "rms": round(float(rms), 5),
                "speaking": bool(segmenter.active) if segmenter is not None else False,
                "running": running,
            }
        )

    def _on_capture_error(self, message: str) -> None:
        with self._lock:
            self._state = "error"
            self._running = False
            self._queue.close()
        self._emit({"type": "error", "scope": "capture", "message": message, "fatal": False})
        self._emit_status()

    # -- worker ------------------------------------------------------------

    def _ticker_loop(self, stop_event: threading.Event) -> None:
        while not stop_event.wait(2.0):
            with self._lock:
                if not self._running:
                    return
            self._emit_status()

    def _worker_loop(self) -> None:
        while True:
            work = self._queue.pop(0.25)
            if work is None:
                with self._lock:
                    running = self._running
                if not running and self._queue.empty():
                    return
                continue
            try:
                # A partial that waited too long is useless: the final result
                # of the same utterance is already ahead of it.
                if (
                    work.segment.kind == "partial"
                    and time.monotonic() - work.received_at > _MAX_PARTIAL_AGE_S
                ):
                    continue
                if work.segment.kind == "final":
                    self._handle_final(work)
                else:
                    self._handle_partial(work)
            except EngineError:
                pass  # already reported through _error
            except Exception:
                log.exception("caption worker failed")
                self._error("pipeline", "Processing failed. See the backend log.")

    def _handle_partial(self, work: _Work) -> None:
        text, language = self._recognize(work.segment)
        if not text:
            return
        translations = self._translate(text, language) if self._settings.translation.translate_partials else {}
        subtitle = self._build_subtitle(work.segment, text, language, translations, final=False)
        subtitle["latency_ms"] = int((time.monotonic() - work.received_at) * 1000)
        self._emit({"type": "subtitle", "subtitle": subtitle})

    def _handle_final(self, work: _Work) -> None:
        text, language = self._recognize(work.segment)
        if not text:
            return
        latency = int((time.monotonic() - work.received_at) * 1000)

        with self._lock:
            previous = self._last_final

            # A very short tail ("yes", "okay") is merged into the previous
            # subtitle so the translation keeps its sentence context.
            if (
                previous is not None
                and previous.get("final")
                and _words(text) <= 3
                and 0.0 <= work.segment.start - float(previous.get("end", 0.0)) <= 2.0
            ):
                merged = _clean(f"{previous['source']} {text}")
                if _normal(merged) != _normal(previous["source"]):
                    translations = self._translate(merged, language)
                    subtitle = {
                        **previous,
                        "source": merged,
                        "language": language,
                        "translations": translations,
                        "end": round(work.segment.end, 2),
                        "revision": int(previous.get("revision", 1)) + 1,
                        "final": True,
                        "latency_ms": latency,
                    }
                    self._last_final = subtitle
                    self._history.append(merged)
                    self._emit({"type": "subtitle", "subtitle": subtitle})
                    return

            if previous is not None and _normal(previous["source"]) == _normal(text):
                previous["end"] = round(work.segment.end, 2)
                return

        translations = self._translate(text, language)
        subtitle = self._build_subtitle(work.segment, text, language, translations, final=True)
        subtitle["latency_ms"] = latency
        with self._lock:
            self._last_final = subtitle
            self._history.append(text)
        self._emit({"type": "subtitle", "subtitle": subtitle})

    # -- engine helpers ----------------------------------------------------

    def _make_capture(self) -> Any:
        return self._capture_factory(
            on_chunk=self._on_chunk,
            on_level=self._on_level,
            on_error=self._on_capture_error,
            sample_rate=self._settings.capture.sample_rate,
            chunk_ms=self._settings.capture.chunk_ms,
        )

    def _restart_capture(self) -> None:
        with self._lock:
            capture = self._capture
            self._capture = None
        if capture is not None:
            capture.stop()
        with self._lock:
            if not self._running:
                return
            self._capture = self._make_capture()
            device = self._settings.capture.device
        self._capture.start(device)
        self._await_device(self._capture)
        self._emit_status()

    @staticmethod
    def _await_device(capture: Any, timeout: float = 1.5) -> None:
        """Give the capture thread a moment to report its resolved device."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if getattr(capture, "device_name", None) or not getattr(capture, "running", False):
                return
            time.sleep(0.05)

    def _make_segmenter(self) -> Segmenter:
        asr = self._settings.asr
        segmenter = Segmenter(
            sample_rate=self._settings.capture.sample_rate,
            threshold_db=asr.vad_threshold_db,
            min_speech_ms=asr.min_speech_ms,
            silence_ms=asr.silence_ms,
            max_segment_s=asr.max_segment_s,
            partial_interval_ms=asr.partial_interval_ms,
        )
        segmenter.t = self._t
        return segmenter

    def _apply_segmenter_settings(self, segmenter: Segmenter) -> None:
        asr = self._settings.asr
        segmenter.configure(
            threshold_db=asr.vad_threshold_db,
            min_speech_ms=asr.min_speech_ms,
            silence_ms=asr.silence_ms,
            max_segment_s=asr.max_segment_s,
            partial_interval_ms=asr.partial_interval_ms,
        )

    def _ensure_engines(self) -> None:
        asr_settings = self._settings.asr
        asr_key = (
            asr_settings.engine,
            asr_settings.model,
            asr_settings.device,
            asr_settings.compute_type,
            asr_settings.beam_size,
            asr_settings.language,
        )
        if self._asr is None or self._asr_key != asr_key:
            if self._asr is not None:
                self._retired.append(self._asr)
            self._asr = self._asr_factory(asr_settings)
            self._asr_key = asr_key
            self._asr_error = None

        tr_settings = self._settings.translation
        tr_key = (tr_settings.engine, tr_settings.model, tr_settings.device, tr_settings.max_length)
        if self._translator is None or self._translator_key != tr_key:
            if self._translator is not None:
                self._retired.append(self._translator)
            self._translator = self._translator_factory(tr_settings)
            self._translator_key = tr_key
            self._tr_error = None

    def _recognize(self, segment: Segment) -> tuple[str, str | None]:
        with self._lock:
            self._ensure_engines()
            asr = self._asr
            prompt = self._prompt()
            language_setting = self._settings.asr.language
        if asr is None:
            return "", language_setting

        try:
            result: Transcription = asr.transcribe(segment.audio, language=language_setting, prompt=prompt)
        except EngineError as exc:
            with self._lock:
                self._asr_error = str(exc)
            self._error("asr", str(exc))
            return "", language_setting
        except Exception as exc:
            log.exception("speech recognition failed")
            with self._lock:
                self._asr_error = f"Speech recognition failed: {exc}"
            self._error("asr", f"Speech recognition failed: {exc}")
            return "", language_setting

        text = _clean(result.text)
        language = (result.language or language_setting or self._language or "en").lower()
        with self._lock:
            self._asr_error = None
            if language != self._language:
                self._language = language
                self._emit(
                    {
                        "type": "language",
                        "language": language,
                        "confidence": result.language_probability,
                    }
                )
            self._language_conf = result.language_probability
        return text, language

    def _prompt(self) -> str | None:
        parts: list[str] = []
        base = self._settings.asr.initial_prompt
        if base:
            parts.append(base)
        if self._history:
            parts.append(" ".join(self._history)[-240:])
        prompt = " ".join(parts).strip()
        return prompt or None

    def _targets(self) -> list[str]:
        translation = self._settings.translation
        targets = [translation.primary_language]
        if translation.secondary_enabled and translation.secondary_language:
            targets.append(translation.secondary_language)
        ordered: list[str] = []
        for code in targets:
            code = (code or "").strip().lower()
            if code and code not in ordered:
                ordered.append(code)
        return ordered

    def _translate(self, text: str, source: str | None) -> dict[str, str]:
        result: dict[str, str] = {}
        targets = self._targets()
        if not targets:
            return result
        for target in targets:
            if source and target == source.lower():
                result[target] = text
                continue
            cached = self._cache.get(target, text)
            if cached is not None:
                result[target] = cached
                continue
            with self._lock:
                self._ensure_engines()
                translator = self._translator
            if translator is None:
                result[target] = ""
                continue
            try:
                output = translator.translate([text], source=source, target=target)
                value = _clean(output[0]) if output else ""
            except TranslatorError as exc:
                with self._lock:
                    self._tr_error = str(exc)
                self._error("translation", str(exc))
                value = ""
            except Exception as exc:
                log.exception("translation failed")
                with self._lock:
                    self._tr_error = f"Translation failed: {exc}"
                self._error("translation", f"Translation failed: {exc}")
                value = ""
            if value:
                self._cache.put(target, text, value)
                with self._lock:
                    self._tr_error = None
            result[target] = value
        return result

    # -- events ------------------------------------------------------------

    def _build_subtitle(
        self,
        segment: Segment,
        text: str,
        language: str | None,
        translations: dict[str, str],
        *,
        final: bool,
    ) -> dict[str, Any]:
        sub_id = f"u{segment.utterance}"
        with self._lock:
            revision = self._revisions.get(sub_id, 0) + 1
            self._revisions[sub_id] = revision
            if len(self._revisions) > 64:
                self._revisions = dict(list(self._revisions.items())[-32:])
        return {
            "id": sub_id,
            "revision": revision,
            "final": final,
            "source": text,
            "language": language,
            "translations": translations,
            "start": round(segment.start, 2),
            "end": round(segment.end, 2),
        }

    def _emit(self, event: dict[str, Any]) -> None:
        try:
            self._emit_raw(event)
        except Exception:
            log.exception("event sink failed")

    def _emit_status(self) -> None:
        self._emit({"type": "status", "status": self.status()})

    def _error(self, scope: str, message: str) -> None:
        key = (scope, message[:120])
        now = time.monotonic()
        if now - self._error_times.get(key, 0.0) < 15.0:
            return
        self._error_times[key] = now
        if len(self._error_times) > 100:
            self._error_times.clear()
        log.warning("%s: %s", scope, message)
        self._emit({"type": "error", "scope": scope, "message": message, "fatal": False})
