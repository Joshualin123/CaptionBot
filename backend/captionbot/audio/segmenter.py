"""Energy-based speech segmentation.

Faster-Whisper is not a streaming model, so the audio is cut into utterances:
a short pre-roll, then speech until a pause (or the maximum length). While an
utterance grows, partial snapshots are produced for live subtitles.
"""

from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass

import numpy as np


@dataclass
class Segment:
    """One snapshot of an utterance.

    ``kind`` is ``"partial"`` or ``"final"``. ``utterance`` identifies the
    utterance, so partial updates and the final result share one subtitle id.
    Times are seconds on the audio timeline, which starts at capture start.
    """

    kind: str
    utterance: int
    audio: np.ndarray
    start: float
    end: float

    @property
    def duration(self) -> float:
        return self.end - self.start


class Segmenter:
    def __init__(
        self,
        *,
        sample_rate: int = 16000,
        threshold_db: float = -45.0,
        min_speech_ms: int = 300,
        silence_ms: int = 500,
        max_segment_s: float = 12.0,
        partial_interval_ms: int = 700,
        pre_roll_ms: int = 250,
    ) -> None:
        self.sample_rate = int(sample_rate)
        self.configure(
            threshold_db=threshold_db,
            min_speech_ms=min_speech_ms,
            silence_ms=silence_ms,
            max_segment_s=max_segment_s,
            partial_interval_ms=partial_interval_ms,
            pre_roll_ms=pre_roll_ms,
        )
        self.reset()

    def configure(
        self,
        *,
        threshold_db: float | None = None,
        min_speech_ms: int | None = None,
        silence_ms: int | None = None,
        max_segment_s: float | None = None,
        partial_interval_ms: int | None = None,
        pre_roll_ms: int | None = None,
    ) -> None:
        if threshold_db is not None:
            self.threshold_db = float(threshold_db)
        if min_speech_ms is not None:
            self.min_speech = max(0.05, min_speech_ms / 1000.0)
        if silence_ms is not None:
            self.silence = max(0.1, silence_ms / 1000.0)
        if max_segment_s is not None:
            self.max_segment = max(self.silence + 0.5, float(max_segment_s))
        if partial_interval_ms is not None:
            self.partial_interval = max(0.2, partial_interval_ms / 1000.0)
        if pre_roll_ms is not None:
            self.pre_roll_frames = int(self.sample_rate * max(0, pre_roll_ms) / 1000)

    def reset(self) -> None:
        self.t = 0.0
        self.active = False
        self._utterance = 0
        self._chunks: list[np.ndarray] = []
        self._start = 0.0
        self._voiced = 0.0
        self._silence = 0.0
        self._last_partial = 0.0
        self._pre: deque[np.ndarray] = deque()
        self._pre_frames = 0

    def push(self, chunk: np.ndarray) -> list[Segment]:
        """Feed one audio chunk and return the segments it produced (0, 1 or 2)."""
        chunk = np.asarray(chunk, dtype=np.float32).reshape(-1)
        if chunk.size == 0:
            return []
        duration = chunk.size / self.sample_rate
        self.t += duration

        rms = float(np.sqrt(np.mean(np.square(chunk)))) if chunk.size else 0.0
        voiced = 20.0 * math.log10(max(rms, 1e-8)) > self.threshold_db

        out: list[Segment] = []
        if not self.active:
            self._add_pre_roll(chunk)
            if voiced:
                self._voiced += duration
                if self._voiced >= self.min_speech:
                    self.active = True
                    self._chunks = list(self._pre)
                    self._pre.clear()
                    self._pre_frames = 0
                    self._start = self.t - self._audio_duration()
                    self._silence = 0.0
                    self._last_partial = self.t
                    out.append(self._snapshot("partial"))
            else:
                self._voiced = 0.0
            return out

        self._chunks.append(chunk)
        if voiced:
            self._silence = 0.0
        else:
            self._silence += duration

        total = self._audio_duration()
        if total >= self.max_segment or (self._silence >= self.silence and total >= self.min_speech):
            out.append(self._finish())
        elif self.t - self._last_partial >= self.partial_interval and total >= 0.5:
            self._last_partial = self.t
            out.append(self._snapshot("partial"))
        return out

    # -- internals ---------------------------------------------------------

    def _add_pre_roll(self, chunk: np.ndarray) -> None:
        if self.pre_roll_frames <= 0:
            return
        self._pre.append(chunk)
        self._pre_frames += chunk.size
        while self._pre and self._pre_frames > self.pre_roll_frames:
            dropped = self._pre.popleft()
            self._pre_frames -= dropped.size

    def _audio_duration(self) -> float:
        return sum(c.size for c in self._chunks) / self.sample_rate

    def _audio(self, trim_silence: bool) -> np.ndarray:
        if not self._chunks:
            return np.zeros(0, dtype=np.float32)
        audio = np.concatenate(self._chunks)
        if trim_silence and self._silence > 0:
            keep = int(max(self.min_speech, self._audio_duration() - self._silence) * self.sample_rate)
            keep = min(keep, audio.size)
            audio = audio[:keep]
        return np.ascontiguousarray(audio, dtype=np.float32)

    def _snapshot(self, kind: str, *, trim: bool = False) -> Segment:
        return Segment(
            kind=kind,
            utterance=self._utterance,
            audio=self._audio(trim),
            start=self._start,
            end=self.t,
        )

    def _finish(self) -> Segment:
        segment = self._snapshot("final", trim=True)
        self._utterance += 1
        self.active = False
        self._chunks = []
        self._voiced = 0.0
        self._silence = 0.0
        self._start = self.t
        return segment
